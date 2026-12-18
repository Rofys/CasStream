from datetime import datetime, timedelta

from flask import Blueprint, request

from app import db
from app.models import AuditLog, Season, Streamer
from app.services.auth_service import get_current_user
from app.services.tree_catalog import cabinet_catalog, edit_catalog
from app.services.winter_monitor import season_stats
from app.services.winter import WinterError, now, number, phase, require, resize, tree_count

season_cabinet_bp = Blueprint("season_cabinet", __name__)


@season_cabinet_bp.after_request
def private(response):
    response.headers["Cache-Control"] = "private, no-store"
    return response


def parse_time(value):
    require(isinstance(value, str) and "T" in value)
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        raise WinterError(422, "validation_error", "Укажите дату и время в UTC.") from None
    require(parsed.utcoffset() == timedelta(0))
    return parsed.replace(tzinfo=None)


def season_settings(season):
    return dict(season_id=season.id, enabled=season.enabled, status=phase(season),
                  starts_at=season.starts_at.isoformat() + "Z", ends_at=season.ends_at.isoformat() + "Z",
                  goals=season.goals)


def save_season(channel):
    data = request.get_json(silent=True)
    require(isinstance(data, dict) and set(data) == {"season_id", "starts_at", "ends_at", "enabled", "goals"})
    key, enabled, goals = data["season_id"], data["enabled"], data["goals"]
    require(key is None or (number(key) and key > 0))
    require(type(enabled) is bool and isinstance(goals, list))
    previous = 0
    for goal in goals:
        require(isinstance(goal, dict) and set(goal) == {"threshold", "reward"})
        require(number(goal["threshold"]) and goal["threshold"] > previous)
        require(goal["reward"] in ("lights", "star", "souvenir"))
        previous = goal["threshold"]
    start, end = parse_time(data["starts_at"]), parse_time(data["ends_at"])
    require(start < end)

    # Serialize the overlap check even when the channel has no seasons yet.
    channel.update({Streamer.is_active: Streamer.is_active}, synchronize_session=False)
    owner = channel.first()
    if not owner:
        raise WinterError(403, "forbidden", "Нужны права владельца канала.")
    seasons = Season.query.filter_by(streamer_id=owner.id)
    if key is None:
        season = Season(streamer_id=owner.id)
    else:
        target = seasons.filter_by(id=key)
        target.update({Season.version: Season.version + 1}, synchronize_session=False)
        season = target.populate_existing().first()
        if not season:
            raise WinterError(404, "not_found", "Сезон не найден.")
    before = season_settings(season) if key is not None else None
    stamp = now()
    if key is not None and season.starts_at <= stamp:
        if not season.enabled or season.ends_at <= stamp:
            raise WinterError(409, "season_closed", "Сезон уже закрыт.")
        require((start, end, goals) == (season.starts_at, season.ends_at, season.goals))
        if not enabled:
            end = max(stamp, start + timedelta(microseconds=1))
            season.ended_early = True
    else:
        require(end > stamp)
    if seasons.filter(Season.id != key, Season.starts_at < end, Season.ends_at > start).first():
        raise WinterError(409, "season_overlap", "Сроки сезонов пересекаются.")
    season.starts_at, season.ends_at = start, end
    season.enabled, season.goals = enabled, goals
    db.session.add(season)
    db.session.flush()
    action = "season_created" if key is None else "season_closed" if season.ended_early else "season_updated"
    db.session.add(AuditLog(streamer_id=owner.id, actor_id=owner.user_id, action=action,
                            details_json=dict(season_id=season.id, before=before, after=season_settings(season))))
    return season


@season_cabinet_bp.route("/api/cabinet/season", methods=["GET", "PUT"])
def manage_season():
    user = get_current_user()
    if not user or user.is_banned:
        raise WinterError(401, "login_required", "Войдите в аккаунт.")
    channel = Streamer.query.filter_by(user_id=user.id, is_active=True)
    if request.method == "PUT":
        season = save_season(channel)
    else:
        owner = channel.first()
        if not owner:
            raise WinterError(403, "forbidden", "Нужны права владельца канала.")
        seasons = Season.query.filter_by(streamer_id=owner.id)
        season = (seasons.filter(Season.ends_at > now()).order_by(Season.starts_at).first()
                  or seasons.order_by(Season.ends_at.desc()).first())
        if not season:
            return {"season": None}
    result = season_settings(season)
    if request.method == "PUT":
        db.session.commit()
    return {"season": result}


def owner_channel():
    user = get_current_user()
    if not user or user.is_banned:
        raise WinterError(401, "login_required", "Войдите в аккаунт.")
    channel = Streamer.query.filter_by(user_id=user.id, is_active=True).first()
    if not channel:
        raise WinterError(403, "forbidden", "Нужны права владельца канала.")
    return channel


def selected_season(channel, key, lock=False):
    require(number(key) and key > 0)
    query = Season.query.filter_by(streamer_id=channel.id, id=key)
    if lock:
        query.update({Season.version: Season.version}, synchronize_session=False)
    season = query.populate_existing().first()
    if not season:
        raise WinterError(404, "not_found", "Сезон не найден.")
    return season


def control_state(channel, season):
    status = phase(season) if season else None
    return dict(version=channel.controls_version, purchases_enabled=channel.purchases_enabled,
                season_id=season.id if season else None, status=status,
                capacity=season.capacity if season else None,
                tree_count=tree_count(season.capacity) if season else None,
                paused=status == "paused",
                placements_enabled=season.placements_enabled if season else None)


@season_cabinet_bp.route("/api/cabinet/season/controls", methods=["GET", "PATCH"])
def controls():
    channel = owner_channel()
    if request.method != "PATCH":
        season = (selected_season(channel, request.args.get("season_id", type=int))
                  if "season_id" in request.args else None)
        return control_state(channel, season)

    data = request.get_json(silent=True)
    require(isinstance(data, dict) and number(data.get("version")) and data["version"] > 0)
    fields = data.keys() - {"version", "season_id"}
    require(fields and fields <= {"paused", "placements_enabled", "purchases_enabled", "capacity"})
    require(all(type(data[f]) is bool for f in fields - {"capacity"}))
    require("season_id" in data or fields == {"purchases_enabled"})
    # Lock channel first, then season, in the same order as settings and purchases.
    updated = Streamer.query.filter_by(id=channel.id, user_id=channel.user_id, is_active=True,
                                       controls_version=data["version"]).update(
        {Streamer.controls_version: Streamer.controls_version + 1}, synchronize_session=False)
    if not updated:
        raise WinterError(409, "controls_changed", "Настройки изменились. Обновите кабинет.")
    db.session.refresh(channel)
    season = selected_season(channel, data["season_id"], lock=True) if "season_id" in data else None
    before = control_state(channel, season)
    before["version"] = data["version"]
    if fields & {"paused", "placements_enabled"}:
        if phase(season) not in ("active", "paused"):
            raise WinterError(409, "season_closed", "Управление доступно только во время сезона.")
        season.paused = data.get("paused", season.paused)
        season.placements_enabled = data.get("placements_enabled", season.placements_enabled)
    if "capacity" in fields:
        if season.ends_at <= now() or (not season.enabled and season.starts_at <= now()):
            raise WinterError(409, "season_closed", "Вместимость закрытого сезона не меняется.")
        resize(season, data["capacity"])
    if fields - {"purchases_enabled"}:
        season.version += 1
    if "purchases_enabled" in data:
        channel.purchases_enabled = data["purchases_enabled"]
    result = control_state(channel, season)
    db.session.add(AuditLog(actor_id=channel.user_id, streamer_id=channel.id, action="season_controls",
                            details_json=dict(before=before, after=result)))
    db.session.commit()
    return result


@season_cabinet_bp.get("/api/cabinet/season/stats")
def stats():
    channel = owner_channel()
    return season_stats(channel, selected_season(channel, request.args.get("season_id", type=int)))


@season_cabinet_bp.route("/api/cabinet/shop", methods=["GET", "PATCH"])
def manage_shop():
    channel = owner_channel()
    if request.method != "PATCH":
        return cabinet_catalog(channel)
    data = request.get_json(silent=True)
    require(isinstance(data, dict) and set(data) == {"version", "offers"})
    require(isinstance(data["version"], str) and len(data["version"]) == 64)
    edit_catalog(channel, data["offers"], actor_id=channel.user_id, version=data["version"])
    result = cabinet_catalog(channel)
    db.session.commit()
    return result


def report_season(channel):
    require(len(request.args.getlist("season_id")) == 1)
    return selected_season(channel, request.args.get("season_id", type=int))


@season_cabinet_bp.get("/api/cabinet/season/analytics")
def season_analytics():
    from app.services.season_analytics import analytics
    channel = owner_channel()
    return analytics(channel, report_season(channel))


@season_cabinet_bp.get("/api/cabinet/season/history")
def season_history():
    from app.services.season_reports import history_query, page
    channel = owner_channel()
    season = report_season(channel) if "season_id" in request.args else None
    require(set(request.args) <= {"season_id", "action", "limit", "before_id"})
    require(len(request.args.getlist("action")) <= 1)
    query = history_query(channel, season, request.args.get("action"))
    return page(query, season, request.args)


@season_cabinet_bp.get("/api/cabinet/season/export")
def season_export():
    from app.routes.season_archive import results_data
    from app.services.season_analytics import analytics
    from app.services.season_reports import download, history_query

    channel = owner_channel()
    require(set(request.args) <= {"season_id", "report", "format", "action"})
    require(all(len(request.args.getlist(k)) == 1 for k in request.args))
    report = request.args.get("report", "summary")
    fmt = request.args.get("format", "csv")
    require(report in {"summary", "analytics", "results", "history"} and fmt in {"csv", "json"})
    require("action" not in request.args or report == "history")
    season = None if report == "history" and "season_id" not in request.args else report_season(channel)
    if report == "history":
        data = history_query(channel, season, request.args.get("action"))
    elif report == "results":
        data = results_data(channel.slug, season.id)
    elif report == "analytics":
        data = analytics(channel, season)
    else:
        stats = season_stats(channel, season)
        stats.pop("channel_api")
        data = dict(channel=channel.slug, season=season_settings(season), stats=stats,
                    analytics=analytics(channel, season))
    return download(report, fmt, season, data)


@season_cabinet_bp.route("/api/admin/winter-pilot", methods=["GET", "PUT"])
def pilot_settings():
    from app.services.pilot_management import configure, overview

    user = get_current_user()
    if not user or user.is_banned:
        raise WinterError(401, "login_required", "Войдите в аккаунт.")
    if user.global_role != "admin":
        raise WinterError(403, "forbidden", "Нужны права администратора.")
    if request.method == "PUT":
        configure(user, request.get_json(silent=True))
        result = overview()
        db.session.commit()
        return result
    return overview()


@season_cabinet_bp.route("/api/cabinet/season/pilot", methods=["GET", "PATCH"])
def pilot_access():
    from app.services.pilot_management import invitations

    channel = owner_channel()
    if request.method == "PATCH":
        data = request.get_json(silent=True)
        require(isinstance(data, dict))
        season = selected_season(channel, data.get("season_id"), lock=True)
        result = invitations(channel, season, data)
        db.session.commit()
        return result
    return invitations(channel, report_season(channel))


@season_cabinet_bp.get("/api/cabinet/season/diagnostics")
def season_diagnostics():
    from app.services.winter_reliability import diagnostics, start_snapshot

    start_snapshot()
    channel = owner_channel()
    return diagnostics(channel, report_season(channel))


@season_cabinet_bp.get("/api/cabinet/season/incidents")
def season_incidents():
    from flask import current_app

    channel = owner_channel()
    return dict(channel=channel.slug, incidents=current_app.extensions["winter_incidents"].recent(channel.slug))
