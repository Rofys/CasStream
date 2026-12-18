"""Public, read-only summaries of completed channel seasons."""
from flask import Blueprint, jsonify, request
from sqlalchemy import func, or_

from app import db
from app.models import Season, Streamer, TreeBranch, TreeItem, TreeParticipant, TreePlacement
from app.services.winter import WinterError, now, number, require, tree_count, tree_summary

season_archive_bp = Blueprint("season_archive", __name__, url_prefix="/api/channels/<slug>/seasons")


def _response(**fields):
    response = jsonify(fields)
    response.cache_control.no_cache = True
    response.add_etag()
    return response.make_conditional(request)


def _published(slug):
    channel = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if channel is None:
        raise WinterError(404, "not_found", "Канал не найден.")
    return Season.query.filter(Season.streamer_id == channel.id, or_(Season.enabled, Season.ended_early))


def _summaries(query):
    participants = (db.select(func.count(TreeParticipant.id))
                    .where(TreeParticipant.season_id == Season.id).scalar_subquery())
    occupied = (db.select(func.count(TreeBranch.id)).join(
        TreeParticipant, TreeParticipant.id == TreeBranch.participant_id)
        .where(TreeBranch.season_id == Season.id, TreeParticipant.hidden.is_(False)).scalar_subquery())
    return query.add_columns(participants, occupied)


def _summary(season, participants, occupied):
    return dict(season_id=season.id, status="closed", starts_at=season.starts_at.isoformat() + "Z",
                ends_at=season.ends_at.isoformat() + "Z", ended_early=season.ended_early,
                capacity=season.capacity, tree_count=tree_count(season.capacity), occupied=occupied,
                participants=participants,
                goals=[dict(threshold=g["threshold"], reward=g["reward"],
                            reached=participants >= g["threshold"]) for g in season.goals])


def _positive(key, default):
    if key not in request.args:
        return default
    value = request.args.get(key, type=int)
    require(len(request.args.getlist(key)) == 1 and number(value) and value > 0)
    return value


@season_archive_bp.get("/archive")
def archive(slug):
    page, limit = _positive("page", 1), _positive("limit", 10)
    require(limit <= 50)
    query = _published(slug).filter(Season.ends_at <= now())
    rows = (_summaries(query).order_by(Season.ends_at.desc(), Season.id.desc())
            .offset((page - 1) * limit).limit(limit))
    return _response(slug=slug, page=page, limit=limit, total=query.count(),
                     seasons=[_summary(*row) for row in rows])


@season_archive_bp.get("/<int:season_id>/results")
def results(slug, season_id):
    return _response(**results_data(slug, season_id))


def results_data(slug, season_id):
    require(number(season_id) and season_id > 0)
    row = _summaries(_published(slug).filter(Season.id == season_id)).first()
    if row is None:
        raise WinterError(404, "not_found", "Сезон не найден.")
    season = row[0]
    if season.ends_at > now():
        raise WinterError(409, "season_not_finished", "Сезон ещё не завершён.")
    visible = (TreeBranch.query.join(TreeParticipant, TreeParticipant.id == TreeBranch.participant_id)
               .filter(TreeBranch.season_id == season.id, TreeParticipant.hidden.is_(False)))
    counts = (visible.with_entities(TreeBranch.tree_number, func.count(TreeBranch.id))
              .group_by(TreeBranch.tree_number).all())
    ranking = (visible.join(TreePlacement, TreePlacement.id == TreeBranch.placement_id)
               .join(TreeItem, TreeItem.id == TreePlacement.item_id)
               .filter(TreeItem.streamer_id == season.streamer_id, TreeItem.user_id == TreeParticipant.user_id)
               .with_entities(TreeItem.design, func.count(TreeBranch.id))
               .group_by(TreeItem.design).order_by(func.count(TreeBranch.id).desc(), TreeItem.design).limit(10))
    return dict(slug=slug, **_summary(*row), trees=tree_summary(season.capacity, dict(counts)),
                     top_designs=[dict(design=design, count=count) for design, count in ranking])
