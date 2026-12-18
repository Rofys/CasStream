"""Channel moderation. The caller serializes writes on Season and commits the audit together."""
from app import db
from app.models import AuditLog, ChannelModerator, TreeBranch, TreeParticipant, TreePlacement
from app.services.winter import WinterError, phase, public_slot, require, version


def _authorize(season, channel, user):
    if not user or user.is_banned:
        raise WinterError(401, "login_required", "Войдите в аккаунт.")
    if season.streamer_id != channel.id or (
        user.id != channel.user_id and not ChannelModerator.query.filter_by(
            streamer_id=channel.id, user_id=user.id).first()
    ):
        raise WinterError(403, "forbidden", "Нет прав модератора.")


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
