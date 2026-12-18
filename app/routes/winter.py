from flask import Blueprint, g, jsonify, request

from app import db
from app.models import PilotBadge
from app.services.tree_rewards import track_reward
from app.services.winter_pilot import access, admission, award
from app.models import (AuditLog, ChannelModerator, Season, SeasonVisit, Streamer, TreeBranch,
                        TreeItem, TreeParticipant, TreePlacement)
from app.services.auth_service import get_current_user
from app.services.tree_moderation import (hidden_list, participant_search, search_list,
                                          unplaced_list, restore as restore_participant)
from app.services.winter import (SLOTS, WinterError, change, me, number, occupancy,
                                 phase, require, tree_count, tree_slots, tree_summary, version)

winter_bp = Blueprint("winter", __name__, url_prefix="/api/channels/<slug>/seasons/<int:season_id>")


@winter_bp.app_errorhandler(WinterError)
def problem(exc):
    db.session.rollback()
    headers = {"Cache-Control": "private, no-store"}
    if exc.status == 429:
        headers["Retry-After"] = "15"
    return exc.body, exc.status, headers


@winter_bp.before_request
def load_season():
    if request.method == "OPTIONS":
        return
    slug = request.view_args.pop("slug")
    key = request.view_args.pop("season_id")
    if any(not number(value) for value in request.view_args.values()):
        raise WinterError(404, "not_found", "Объект не найден.")
    channel = Streamer.query.filter_by(slug=slug, is_active=True).first()
    if not channel or not number(key):
        raise WinterError(404, "not_found", "Канал или сезон не найден.")
    write = request.method not in ("GET", "HEAD")
    if write or request.endpoint in {"winter.mine", "winter.hidden", "winter.unplaced", "winter.search"}:
        g.viewer = get_current_user()
        if not g.viewer or g.viewer.is_banned:
            raise WinterError(401, "login_required", "Войдите в аккаунт.")
    query = Season.query.filter_by(id=key, streamer_id=channel.id)
    if write and request.endpoint != "winter.visit":
        # SQLite has no SELECT FOR UPDATE. Serialize writers before reading revision.
        query.update({Season.version: Season.version}, synchronize_session=False)
    season = query.populate_existing().first()
    if not season or not (season.enabled or season.ended_early):
        raise WinterError(404, "not_found", "Сезон не найден.")
    g.channel, g.season, g.phase = channel, season, phase(season)
    if write and g.phase not in ("active", "paused"):
        raise WinterError(409, "season_closed", "Сезон сейчас не активен.")


@winter_bp.after_request
def cache(response):
    response.cache_control.no_cache = True
    if request.endpoint not in ("winter.tree", "winter.personal", "winter.participants") or response.status_code >= 400:
        response.cache_control.private = True
        response.cache_control.no_store = True
    return response


def conditional(**data):
    response = jsonify(data)
    response.add_etag()
    return response.make_conditional(request)


def _owned_item(user_id):
    # Legacy or inconsistent placements must not expose another collection.
    return db.and_(TreeItem.id == TreePlacement.item_id,
                   TreeItem.streamer_id == g.channel.id, TreeItem.user_id == user_id)


@winter_bp.get("/tree")
def tree():
    require(len(request.args.getlist("tree")) <= 1)
    selected = request.args.get("tree", type=int) if "tree" in request.args else 1
    require(number(selected) and selected > 0)
    # One snapshot: only join full placements for the selected tree. Each other
    # occupied tree contributes one count row, regardless of the number of viewers.
    counts = occupancy(g.season.id).subquery()
    participants = (db.session.query(db.func.count(TreeParticipant.id))
                    .filter(TreeParticipant.season_id == g.season.id).scalar_subquery())
    rows = (db.session.query(Season, participants, counts.c.tree_number, counts.c.occupied,
                             TreeBranch, TreeParticipant, TreeItem)
            .select_from(Season)
            .outerjoin(counts, db.true())
            .outerjoin(TreeBranch, db.and_(TreeBranch.season_id == Season.id,
                                           TreeBranch.tree_number == counts.c.tree_number,
                                           counts.c.tree_number == selected))
            .outerjoin(TreeParticipant, TreeParticipant.id == TreeBranch.participant_id)
            .outerjoin(TreePlacement, TreePlacement.id == TreeBranch.placement_id)
            .outerjoin(TreeItem, _owned_item(TreeParticipant.user_id))
            .filter(Season.id == g.season.id).populate_existing().order_by(TreeBranch.id).all())
    season, count = rows[0][:2]
    if selected > tree_count(season.capacity):
        raise WinterError(404, "not_found", "Ёлка не найдена.")
    trees = tree_summary(season.capacity, {r[2]: r[3] for r in rows if r[2] is not None})
    status = phase(season)
    public = [dict(id=b.id, slot_id=b.slot_id, design=i.design, title=i.title,
                   nickname=p.nickname, participant_id=p.id, main_placement_id=b.placement_id)
              for _, _, _, _, b, p, i in rows if b and i and not p.hidden]
    return conditional(season_id=season.id, status=status, version=version(season, status),
                       starts_at=season.starts_at.isoformat() + "Z", ends_at=season.ends_at.isoformat() + "Z",
                       placements_enabled=season.placements_enabled and status == "active",
                       participants=count, capacity=season.capacity, tree_count=len(trees), trees=trees,
                       tree_number=selected, slots=[SLOTS[k] for k in tree_slots(season.capacity, selected)],
                       placements=public,
                       goals=[dict(goal, reached=count >= goal["threshold"]) for goal in season.goals])


@winter_bp.get("/participants")
def participants():
    require(request.args.keys() <= {"query", "page"})
    require(all(len(request.args.getlist(key)) == 1 for key in request.args))
    raw = request.args.get("page", "1")
    require(len(raw) <= 10 and raw.isascii() and raw.isdecimal() and 0 < int(raw) <= 2147483647)
    page, size = int(raw), 30
    term = request.args.get("query", "")
    require(len(term) <= 100 and term.isprintable())
    term = term.strip()
    people = db.session.query(TreeParticipant.id, TreeParticipant.nickname, TreeParticipant.user_id).filter_by(
        season_id=g.season.id, hidden=False)
    if term:
        fold, needle = participant_search(term)
        people = people.filter(fold(TreeParticipant.nickname).contains(needle, autoescape=True))

    # One snapshot, including the total for a page that became empty after moderation.
    matches = people.cte()
    count = db.session.query(db.func.count(matches.c.id).label("total")).subquery()
    batch = db.session.query(matches).order_by(matches.c.id).limit(size).offset((page - 1) * size).subquery()
    rows = (db.session.query(count.c.total, batch.c.id, batch.c.nickname, TreeBranch.tree_number,
                             TreeBranch.slot_id, TreeItem.title, TreeItem.design)
            .select_from(count).outerjoin(batch, db.true())
            .outerjoin(TreeBranch, TreeBranch.participant_id == batch.c.id)
            .outerjoin(TreePlacement, TreePlacement.id == TreeBranch.placement_id)
            .outerjoin(TreeItem, _owned_item(batch.c.user_id))
            .order_by(batch.c.id).all())
    total = rows[0].total
    result = [dict(participant_id=r.id, nickname=r.nickname, public_tree_number=r.tree_number,
                   public_slot_id=r.slot_id, title=r.title, design=r.design) for r in rows if r.id is not None]
    return conditional(participants=result, total=total, page=page, pages=max(1, (total + size - 1) // size))


@winter_bp.get("/participants/<int:participant_id>/tree")
def personal(participant_id):
    rows = (db.session.query(TreeParticipant, TreeBranch, TreePlacement, TreeItem)
            .select_from(TreeParticipant)
            .outerjoin(TreeBranch, TreeBranch.participant_id == TreeParticipant.id)
            .outerjoin(TreePlacement, TreePlacement.participant_id == TreeParticipant.id)
            .outerjoin(TreeItem, _owned_item(TreeParticipant.user_id))
            .filter(TreeParticipant.id == participant_id, TreeParticipant.season_id == g.season.id,
                    TreeParticipant.hidden.is_(False)).order_by(TreePlacement.id).all())
    if not rows:
        raise WinterError(404, "not_found", "Участник не найден.")
    person, branch = rows[0][:2]
    return conditional(participant_id=person.id, nickname=person.nickname, version=person.revision,
                       public_tree_number=branch.tree_number if branch else None,
                       main_placement_id=branch.placement_id if branch else None, slots=list(SLOTS.values()),
                       placements=[dict(id=r.id, slot_id=r.slot_id, design=i.design, title=i.title)
                                   for _, _, r, i in rows if r and i])


def viewer_state(person):
    state = me(g.season, g.viewer, person, g.phase, g.channel.purchases_enabled)
    state["pilot"] = access(g.channel, g.season.id, g.viewer)
    if not state["pilot"]["allowed"]:
        state["actions"] = []
    if db.session.get(PilotBadge, g.viewer.id):
        state["achievements"].append("first_tester")
    return state


@winter_bp.get("/me")
@winter_bp.post("/me/placements")
@winter_bp.route("/me/placements/<int:target>", methods=["PATCH", "DELETE"])
@winter_bp.put("/me/main")
def mine(target=None):
    season, user = g.season, g.viewer
    person = TreeParticipant.query.filter_by(season_id=season.id, user_id=user.id).first()
    if request.method in ("GET", "HEAD"):
        return viewer_state(person)
    if g.phase == "paused":
        raise WinterError(409, "season_paused", "Сезон на паузе.")
    if not season.placements_enabled:
        raise WinterError(409, "placements_disabled", "Изменение ёлки временно отключено.")
    if request.method == "DELETE":
        require(not request.get_data() and len(request.args.getlist("revision")) == 1)
        data = {"revision": request.args.get("revision", type=int)}
    else:
        data = request.get_json(silent=True)
        require(isinstance(data, dict))
    joining = person is None and request.method == "POST"
    pilot = admission(g.channel, season.id, user, "exclusive" if joining else "shared")
    person = change(season, user, person, request.method, data, target, g.channel.slug)
    if joining and pilot:
        with track_reward(g.channel.slug):
            award(user.id, season.id)
    result = dict(version=version(season, g.phase), me=viewer_state(person))
    db.session.commit()
    return result


@winter_bp.post("/placements/<int:branch_id>/hide")
@winter_bp.post("/participants/<int:participant_id>/hide")
def hide(branch_id=None, participant_id=None):
    channel, user = g.channel, g.viewer
    if channel.user_id != user.id and not ChannelModerator.query.filter_by(
            streamer_id=channel.id, user_id=user.id).first():
        raise WinterError(403, "forbidden", "Нет прав модератора.")
    body = request.get_json(silent=True)
    require(isinstance(body, dict) and isinstance(body.get("reason"), str) and 0 < len(body["reason"].strip()) <= 500
            and "\x00" not in body["reason"])
    if participant_id is not None:
        require(set(body) == {"reason"})
        person = TreeParticipant.query.filter_by(id=participant_id, season_id=g.season.id, hidden=False).first()
        if not person:
            raise WinterError(404, "not_found", "Участник не найден.")
        if TreePlacement.query.filter_by(participant_id=person.id).first():
            raise WinterError(409, "placement_exists", "Участник уже повесил игрушку. Обновите список.")
    else:
        branch = TreeBranch.query.filter_by(id=branch_id, season_id=g.season.id).first()
        if not branch:
            raise WinterError(404, "not_found", "Размещение не найдено.")
        person = db.session.get(TreeParticipant, branch.participant_id)
        db.session.delete(branch)
    person.hidden = True
    person.revision += 1
    db.session.add(AuditLog(actor_id=user.id, streamer_id=channel.id, action="tree_hide",
                            details_json=dict(reason=body["reason"].strip(), season_id=g.season.id,
                                              participant_id=person.id, branch_id=branch_id)))
    g.season.version += 1
    result = dict(version=version(g.season, g.phase), hidden=True)
    db.session.commit()
    return result


@winter_bp.get("/participants/unplaced")
def unplaced():
    return unplaced_list(g.season, g.channel, g.viewer)


@winter_bp.get("/participants/search")
def search():
    return search_list(g.season, g.channel, g.viewer, request.args.get("q", ""))


@winter_bp.get("/participants/hidden")
def hidden():
    return hidden_list(g.season, g.channel, g.viewer)


@winter_bp.post("/participants/<int:participant_id>/restore")
def restore(participant_id):
    result = restore_participant(g.season, g.channel, g.viewer, participant_id, request.get_json(silent=True))
    db.session.commit()
    return result


@winter_bp.post("/visit")
def visit():
    """Count an authenticated visitor once per UTC day, without changing the public version."""
    from app.services.winter import now
    from app.services.operation_service import begin_sqlite_write

    begin_sqlite_write()
    if db.session.get_bind().dialect.name == "postgresql":
        from sqlalchemy.dialects.postgresql import insert
    else:
        from sqlalchemy.dialects.sqlite import insert
    season = (Season.query.filter_by(id=g.season.id, streamer_id=g.channel.id)
              .with_for_update(read=True).populate_existing().one())
    if phase(season) not in ("active", "paused"):
        raise WinterError(409, "season_closed", "Сезон сейчас не активен.")
    admission(g.channel, season.id, g.viewer, "shared")
    day = now().date()
    stmt = insert(SeasonVisit).values(season_id=season.id, user_id=g.viewer.id, day=day)
    db.session.execute(stmt.on_conflict_do_nothing(index_elements=["season_id", "user_id", "day"]))
    db.session.commit()
    return dict(day=day.isoformat(), recorded=True)
