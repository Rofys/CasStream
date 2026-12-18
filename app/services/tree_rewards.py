"""A participant row is the durable, unique badge for that user and season."""
from contextlib import contextmanager

import sqlalchemy as sa
from flask import current_app

from app import db
from app.models import PilotBadge
from app.models import Season, TreeItem, TreeParticipant


@contextmanager
def track_reward(slug):
    try:
        yield
    except Exception:
        current_app.extensions["winter_incidents"].record(slug, "reward_failed")
        raise


def new_year(season):
    return season.starts_at.year + (season.starts_at.month == 12)


def badges(channel, user, season_id):
    rows = (db.session.query(TreeParticipant, Season).join(Season)
            .filter(Season.streamer_id == channel.id, TreeParticipant.user_id == user.id))
    if season_id is not None:
        rows = rows.filter(Season.id == season_id)
    result = [dict(code="participant", title=f"Встречаем {new_year(season)}",
                 season_id=season.id, channel=channel.slug, acquired_at=p.created_at.isoformat() + "Z")
            for p, season in rows.order_by(Season.starts_at.desc())]
    badge = db.session.get(PilotBadge, user.id)
    if badge and any(row["season_id"] == badge.season_id for row in result):
        result.append(dict(code="first_tester", title="Первый тестировщик", rank=badge.rank,
                           channel=channel.slug, season_id=badge.season_id,
                           acquired_at=badge.created_at.isoformat() + "Z"))
    return result


def grant_souvenirs(season, newcomer_id=None):
    """Caller holds the season lock. Only insert missing awards, including late arrivals."""
    threshold = next((g["threshold"] for g in season.goals if g["reward"] == "souvenir"), None)
    if threshold is None:
        return 0
    count = TreeParticipant.query.filter_by(season_id=season.id).count()
    if count < threshold:
        return 0
    design = f"souvenir_{season.id}"
    owned = sa.exists().where(TreeItem.user_id == TreeParticipant.user_id,
                              TreeItem.streamer_id == season.streamer_id,
                              TreeItem.design == design)
    missing = sa.select(
        TreeParticipant.user_id, sa.literal(season.streamer_id), sa.literal(season.id),
        sa.literal(design), sa.literal(f"Сувенир {new_year(season)}"), sa.literal("reward"),
    ).where(TreeParticipant.season_id == season.id, ~owned)
    # Only the threshold crossing and explicit reconciliation need a full scan.
    if newcomer_id is not None and count > threshold:
        missing = missing.where(TreeParticipant.id == newcomer_id)
    result = db.session.execute(sa.insert(TreeItem.__table__).from_select(
        ["user_id", "streamer_id", "season_id", "design", "title", "source"], missing))
    return result.rowcount
