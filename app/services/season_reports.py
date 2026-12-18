"""Private season reports. Only expose explicitly supported audit events and fields."""
import csv
import io
import json
from itertools import chain

from flask import Response, stream_with_context
from sqlalchemy import exists, func, or_

from app import db
from app.models import AuditLog, User
from app.services.winter import number, require
from app.utils.time import ensure_utc

ACTIONS = {
    "tree_repair": "Восстановление ёлки",
    "pilot_access": "Допуск в пилот",
    "season_created": "Создание сезона",
    "season_updated": "Изменение сезона",
    "season_closed": "Досрочное закрытие сезона",
    "season_controls": "Управление эфиром",
    "tree_catalog_edit": "Изменение витрины",
    "tree_hide": "Скрытие участника",
    "tree_restore": "Восстановление участника",
    "overlay_updated": "Настройка сцены OBS",
}
FIELDS = set("""
season_id before after enabled starts_at ends_at status goals threshold reward paused capacity
tree_count placements_enabled purchases_enabled version source design offer_id price reason
participant_id placement_id branch_id main_placement_id public_slot_id public_tree_number revision
repaired invite_only invited widgets alerts tree visible x y width height z
""".split())


def _safe(value):
    if isinstance(value, list):
        return [_safe(item) for item in value]
    if isinstance(value, dict):
        return {key: _safe(v) for key, v in value.items() if key in FIELDS}
    return value


def _for_season(key):
    details = AuditLog.details_json
    # A catalog batch may reference multiple seasons. Only inspect arrays here.
    if db.session.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import JSONB
        in_batch = db.cast(details["after"], JSONB).contains([{"season_id": key}])
    else:
        rows = func.json_each(db.case(
            (AuditLog.action == "tree_catalog_edit", details["after"]), else_="[]")).table_valued("value")
        match = func.json_extract(rows.c.value, "$.season_id") == key
        in_batch = exists().select_from(rows).where(match).correlate(AuditLog)
    return or_(details["season_id"].as_integer() == key,
               details["after"]["season_id"].as_integer() == key,
               db.and_(AuditLog.action == "tree_catalog_edit", in_batch))


def history_query(channel, season, action):
    query = (db.session.query(AuditLog, User.username)
             .outerjoin(User, AuditLog.actor_id == User.id)
             .filter(AuditLog.streamer_id == channel.id, AuditLog.action.in_(ACTIONS)))
    if action is not None:
        require(action in ACTIONS)
        query = query.filter(AuditLog.action == action)
    if season:
        query = query.filter(_for_season(season.id))
    return query.order_by(AuditLog.id.desc())


def history_rows(query, season):
    for log, username in query:
        details = _safe(log.details_json or {})
        if season and log.action == "tree_catalog_edit":
            for field in ("before", "after"):
                details[field] = [o for o in details.get(field, []) if o.get("season_id") == season.id]
        yield dict(id=log.id, created_at=ensure_utc(log.created_at).isoformat().replace("+00:00", "Z"),
                   action=log.action, title=ACTIONS[log.action], actor=username, details=details)


def page(query, season, args):
    def positive(key, default):
        if key not in args:
            return default
        value = args.get(key, type=int)
        require(len(args.getlist(key)) == 1 and number(value) and value > 0)
        return value

    limit = positive("limit", 25)
    require(limit <= 100)
    before = positive("before_id", None)
    if before:
        query = query.filter(AuditLog.id < before)
    rows = list(history_rows(query.limit(limit + 1), season))
    return dict(items=rows[:limit], next_before_id=rows[limit - 1]["id"] if len(rows) > limit else None)


def _cell(value):
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _metrics(data, path=""):
    if isinstance(data, dict):
        for key, item in data.items():
            yield from _metrics(item, f"{path}.{key}" if path else key)
    elif isinstance(data, list):
        for index, item in enumerate(data):
            yield from _metrics(item, f"{path}[{index}]")
    else:
        yield path, data


def _csv(rows):
    yield "\ufeff"
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer, delimiter=";", quoting=csv.QUOTE_ALL)
    for row in rows:
        writer.writerow([_cell(cell) for cell in row])
        yield buffer.getvalue()
        buffer.seek(0)
        buffer.truncate()


def _json_history(rows):
    yield '{"items":['
    for index, row in enumerate(rows):
        if index:
            yield ","
        yield json.dumps(row, ensure_ascii=False)
    yield "]}"


def download(report, fmt, season, data):
    if report == "history":
        rows = history_rows(data.yield_per(100), season)
        if fmt == "csv":
            def records():
                keys = ("id", "created_at", "action", "title", "actor", "details")
                yield keys
                for row in rows:
                    yield [row[k] for k in keys]
            content = _csv(records())
        else:
            content = _json_history(rows)
        content = stream_with_context(content)
    elif fmt == "csv":
        content = _csv(chain([("metric", "value")], _metrics(data)))
    else:
        content = json.dumps(data, ensure_ascii=False)
    scope = season.id if season else "channel"
    return Response(content, mimetype="text/csv" if fmt == "csv" else "application/json",
                    headers={"Content-Disposition": f'attachment; filename="season-{scope}-{report}.{fmt}"'})
