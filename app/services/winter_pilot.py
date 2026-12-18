"""Pilot admission. Callers lock the season before locking the global pilot row."""
from flask import current_app

from app import db
from app.models import PilotBadge, PilotInvite, PilotSeason, Season, TreeParticipant, WinterPilot
from app.services.winter import WinterError, now


def config(lock=None):
    query = WinterPilot.query.filter_by(id=1)
    if lock:
        query = query.with_for_update(read=lock == "shared")
    return query.populate_existing().first()


def participants():
    stamp = now()
    return (db.session.query(TreeParticipant.user_id)
            .join(PilotSeason, PilotSeason.season_id == TreeParticipant.season_id)
            .join(Season, Season.id == PilotSeason.season_id)
            .filter(Season.enabled.is_(True), Season.starts_at <= stamp, Season.ends_at > stamp)
            .distinct())


def admission(channel, season_id, user, lock=None):
    pilot = config(lock)
    if not pilot or not pilot.enabled:
        return False
    selected = db.session.get(PilotSeason, season_id)
    if not selected or (selected.invite_only and user.id != channel.user_id
                        and not db.session.get(PilotInvite, (season_id, user.id))):
        raise WinterError(403, "pilot_restricted", "Для участия нужно приглашение в этот сезон.")
    if TreeParticipant.query.filter_by(season_id=season_id, user_id=user.id).first():
        return True
    if current_app.extensions["winter_monitor"](channel.slug).get("overloaded"):
        raise WinterError(429, "pilot_overloaded", "Приём участников временно приостановлен.")
    active = participants()
    if not active.filter(TreeParticipant.user_id == user.id).first() and active.count() >= pilot.participant_limit:
        raise WinterError(429, "pilot_full", "Все места пилота заняты.")
    return True


def access(channel, season_id, user):
    try:
        enabled = admission(channel, season_id, user)
    except WinterError as exc:
        return dict(enabled=True, allowed=False, code=exc.body["code"])
    return dict(enabled=enabled, allowed=True, code=None)


def award(user_id, season_id):
    # Serialized by the exclusive pilot lock through placement commit.
    if db.session.get(PilotBadge, user_id):
        return
    rank = (db.session.query(db.func.max(PilotBadge.rank)).scalar() or 0) + 1
    if rank <= 20:
        db.session.add(PilotBadge(user_id=user_id, season_id=season_id, rank=rank))
        db.session.flush()
