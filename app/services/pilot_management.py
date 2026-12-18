"""Versioned pilot settings and per-season invitation lists."""
from app import db
from app.models import (AuditLog, PilotBadge, PilotInvite, PilotSeason, Season,
                        Streamer, User, WinterPilot)
from app.services.operation_service import begin_sqlite_write
from app.services.winter import WinterError, now, number, phase, require
from app.services.winter_pilot import config, participants


def check_version(data, expected):
    require(number(data.get("version")))
    if data["version"] != expected:
        raise WinterError(409, "pilot_changed", "Настройки изменились. Обновите данные.")


def candidates():
    return (db.session.query(Season, Streamer.slug).join(Streamer, Streamer.id == Season.streamer_id)
            .filter(Streamer.is_active.is_(True), Season.ends_at > now(), Season.ended_early.is_(False)))


def overview():
    pilot = config()
    return dict(version=pilot.version if pilot else 0, enabled=bool(pilot and pilot.enabled),
                participant_limit=pilot.participant_limit if pilot else 100,
                participants=participants().count(), badges=PilotBadge.query.count(),
                season_ids=sorted(row.season_id for row in PilotSeason.query),
                candidates=[dict(season_id=s.id, slug=slug, status=phase(s))
                            for s, slug in candidates().order_by(Season.id)])


def configure(actor, data):
    require(isinstance(data, dict) and set(data) == {"version", "enabled", "participant_limit", "season_ids"})
    ids = data["season_ids"]
    require(type(data["enabled"]) is bool and number(data["participant_limit"]) and data["participant_limit"] > 0)
    require(isinstance(ids, list) and len(ids) <= 500 and all(number(i) and i for i in ids)
            and len(set(ids)) == len(ids) and (ids or not data["enabled"]))
    begin_sqlite_write()
    if db.session.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    db.session.execute(insert(WinterPilot).values(id=1, version=0).on_conflict_do_nothing(index_elements=["id"]))
    pilot = config("exclusive")
    check_version(data, pilot.version)
    old = {row.season_id for row in PilotSeason.query}
    added, removed = set(ids) - old, old - set(ids)
    if added:
        require(candidates().filter(Season.id.in_(added)).count() == len(added))
    if removed:
        PilotInvite.query.filter(PilotInvite.season_id.in_(removed)).delete(synchronize_session=False)
        PilotSeason.query.filter(PilotSeason.season_id.in_(removed)).delete(synchronize_session=False)
    pilot.version += 1
    pilot.enabled, pilot.participant_limit = data["enabled"], data["participant_limit"]
    db.session.add_all(PilotSeason(season_id=i, version=pilot.version) for i in added)
    db.session.add(AuditLog(actor_id=actor.id, action="pilot_config", details_json=data))
    db.session.flush()


def invitations(channel, season, data=None):
    pilot = config("exclusive" if data is not None else None)
    selected = db.session.get(PilotSeason, season.id)
    if not selected or not pilot:
        raise WinterError(404, "not_found", "Сезон не включён в список пилота.")
    query = PilotInvite.query.filter_by(season_id=season.id)
    if data is not None:
        check_version(data, selected.version)
        if season.ends_at <= now() or season.ended_early:
            raise WinterError(409, "season_closed", "Сезон закрыт.")
        require(set(data) <= {"season_id", "version", "invite_only", "add_logins", "remove_ids"})
        mode = data.get("invite_only", selected.invite_only)
        names, remove = data.get("add_logins", []), data.get("remove_ids", [])
        require(type(mode) is bool and isinstance(names, list) and isinstance(remove, list)
                and len(names) + len(remove) <= 100 and (names or remove or "invite_only" in data))
        require(all(isinstance(n, str) and 0 < len(n.strip()) <= 100 and "\x00" not in n for n in names))
        require(all(number(i) and i for i in remove) and len(set(remove)) == len(remove))
        normalized = {n.strip().lower() for n in names}
        users = User.query.filter(db.func.lower(User.username).in_(normalized)).all()
        require(len(users) == len(names) == len(normalized)
                and {u.username.lower() for u in users} == normalized
                and all(not u.is_banned and u.id != channel.user_id for u in users))
        existing = {i.user_id: i for i in query}
        require(set(remove) <= existing.keys() and not any(u.id in remove for u in users))
        before = dict(invite_only=selected.invite_only, invited=len(existing))
        for key in remove:
            db.session.delete(existing[key])
        for user in users:
            if user.id not in existing:
                db.session.add(PilotInvite(season_id=season.id, user_id=user.id))
        pilot.version += 1
        selected.version, selected.invite_only = pilot.version, mode
        db.session.flush()
        after = dict(invite_only=mode, invited=query.count())
        db.session.add(AuditLog(actor_id=channel.user_id, streamer_id=channel.id, action="pilot_access",
                                details_json=dict(season_id=season.id, before=before, after=after)))
    rows = query.join(User).with_entities(User.id, User.username).order_by(User.id)
    return dict(season_id=season.id, enabled=pilot.enabled, version=selected.version,
                invite_only=selected.invite_only, invites=[dict(user_id=i, login=n) for i, n in rows])
