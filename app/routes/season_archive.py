"""Public summaries and private viewer results for completed seasons."""
from flask import Blueprint, jsonify, request
from sqlalchemy import func, or_

from app import db
from app.models import Season, Streamer, TreeBranch, TreeItem, TreeParticipant, TreePlacement
from app.services.auth_service import get_current_user
from app.services.tree_rewards import badges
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


@season_archive_bp.after_request
def private_results(response):
    if request.endpoint == "season_archive.personal_results":
        response.cache_control.private = True
        response.cache_control.no_store = True
    return response


@season_archive_bp.get("/<int:season_id>/results/me")
def personal_results(slug, season_id):
    user = get_current_user()
    if not user or user.is_banned:
        raise WinterError(401, "login_required", "Войдите в аккаунт.")
    require(number(season_id) and season_id > 0)
    season = _published(slug).filter(Season.id == season_id).first()
    if season is None:
        raise WinterError(404, "not_found", "Сезон не найден.")
    if season.ends_at > now():
        raise WinterError(409, "season_not_finished", "Сезон ещё не завершён.")
    channel = db.session.get(Streamer, season.streamer_id)
    person = TreeParticipant.query.filter_by(season_id=season.id, user_id=user.id).first()
    owned = TreeItem.query.filter_by(user_id=user.id, streamer_id=channel.id)
    places = []
    if person:
        rows = (owned.join(TreePlacement, TreePlacement.item_id == TreeItem.id)
                .filter(TreePlacement.participant_id == person.id)
                .add_columns(TreePlacement.slot_id).order_by(TreePlacement.id))
        places = [dict(design=item.design, title=item.title, slot_id=slot) for item, slot in rows]
    # Permanent offers have no season key. Include only purchases during this season.
    permanent = db.and_(TreeItem.season_id.is_(None), TreeItem.source == "purchase",
                        TreeItem.acquired_at >= season.starts_at, TreeItem.acquired_at < season.ends_at)
    items = owned.filter(or_(TreeItem.season_id == season.id, permanent)).order_by(TreeItem.id)
    return dict(participant_id=person.id if person else None, hidden=bool(person and person.hidden),
                placements=places,
                badges=[dict(title=b["title"], code=b["code"]) for b in badges(channel, user, season.id)],
                items=[dict(design=i.design, title=i.title, source=i.source) for i in items])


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
               .with_entities(TreeItem.design, func.count(TreeBranch.id), func.min(TreeItem.title))
               .group_by(TreeItem.design).order_by(func.count(TreeBranch.id).desc(), TreeItem.design).limit(10).all())
    return dict(slug=slug, **_summary(*row), trees=tree_summary(season.capacity, dict(counts)),
                design_titles={design: title for design, _, title in ranking},
                top_designs=[dict(design=design, count=count) for design, count, _ in ranking])
