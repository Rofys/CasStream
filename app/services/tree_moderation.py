"""Channel moderation. The caller serializes writes on Season and commits the audit together."""
from sqlalchemy import case, func

from app import db
from app.models import AuditLog, ChannelModerator, TreeBranch, TreeParticipant, TreePlacement, User
from app.services.winter import WinterError, phase, public_slot, require, version


def _authorize(season, channel, user):
    if not user or user.is_banned:
        raise WinterError(401, "login_required", "Войдите в аккаунт.")
    if season.streamer_id != channel.id or (
        user.id != channel.user_id and not ChannelModerator.query.filter_by(
            streamer_id=channel.id, user_id=user.id).first()
    ):
        raise WinterError(403, "forbidden", "Нет прав модератора.")


def participant_search(term):
    """Normalize both sides even on PostgreSQL clusters using the C locale."""
    if db.engine.dialect.name == "sqlite":
        return func.casefold, term.casefold()
    upper = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЪЫЬЭЮЯ"

    def fold(column):
        return func.lower(func.translate(column, upper, upper.lower()))

    return fold, term.lower()


def search_list(season, channel, user, query):
    _authorize(season, channel, user)
    query = query.strip()
    require(0 < len(query) <= 80 and "\x00" not in query)
    fold, needle = participant_search(query)
    rows = (db.session.query(TreeParticipant.id, TreeParticipant.nickname, TreeParticipant.hidden,
                             User.username, User.display_name, TreeBranch.id.label("branch_id"))
            .join(User, User.id == TreeParticipant.user_id)
            .outerjoin(TreeBranch, TreeBranch.participant_id == TreeParticipant.id)
            .filter(TreeParticipant.season_id == season.id,
                    fold(User.username).contains(needle, autoescape=True)
                    | fold(User.display_name).contains(needle, autoescape=True)
                    | fold(TreeParticipant.nickname).contains(needle, autoescape=True))
            .order_by(case((fold(User.username) == needle, 0), else_=1),
                      TreeParticipant.id).limit(51).all())
    return dict(has_more=len(rows) > 50, participants=[
        dict(participant_id=row.id, nickname=row.nickname, hidden=row.hidden,
             username=row.username, display_name=row.display_name, branch_id=row.branch_id)
        for row in rows[:50]])


def hidden_list(season, channel, user):
    _authorize(season, channel, user)
    rows = (db.session.query(TreeParticipant.id, TreeParticipant.nickname)
            .filter_by(season_id=season.id, hidden=True).order_by(TreeParticipant.id))
    return dict(participants=[dict(participant_id=key, nickname=name) for key, name in rows])


def unplaced_list(season, channel, user):
    _authorize(season, channel, user)
    placed = TreePlacement.query.filter(TreePlacement.participant_id == TreeParticipant.id).exists()
    rows = (db.session.query(TreeParticipant.id, TreeParticipant.nickname)
            .filter_by(season_id=season.id, hidden=False).filter(~placed).order_by(TreeParticipant.id))
    return dict(participants=[dict(participant_id=key, nickname=name) for key, name in rows])


def restore(season, channel, user, participant_id, data):
    _authorize(season, channel, user)
    require(isinstance(data, dict) and {"reason"} <= data.keys() <= {"reason", "public_slot_id", "public_tree_number"})
    require(isinstance(data["reason"], str))
    reason = data["reason"].strip()
    require(0 < len(reason) <= 500 and "\x00" not in reason)
    person = TreeParticipant.query.filter_by(id=participant_id, season_id=season.id, hidden=True).first()
    if not person:
        raise WinterError(404, "not_found", "Скрытый участник не найден.")
    first = (TreePlacement.query.filter_by(participant_id=person.id)
             .order_by(TreePlacement.id).first())
    tree = slot = branch = None
    if first:
        require("public_slot_id" in data)
        tree, slot = public_slot(season, data, person)
        branch = TreeBranch(season_id=season.id, participant_id=person.id, placement_id=first.id, tree_number=tree, slot_id=slot)
        db.session.add(branch)
    person.hidden = False
    person.revision += 1
    season.version += 1
    db.session.flush()
    details = dict(participant_id=person.id, branch_id=branch.id if branch else None,
                   main_placement_id=first.id if first else None,
                   public_slot_id=slot, public_tree_number=tree, revision=person.revision)
    db.session.add(AuditLog(actor_id=user.id, streamer_id=channel.id, action="tree_restore",
                            details_json=dict(details, reason=reason, season_id=season.id)))
    return dict(details, hidden=False, version=version(season, phase(season)))
