from sqlalchemy import func, or_

from app import db
from app.models import User, Streamer, ChannelModerator, AuditLog
from app.services.economy_service import change_balance
from app.utils.access import can_manage_streamer as _can_manage_streamer
from app.utils.validation import INT64_MAX, parse_strict_int


class ModerationError(ValueError):
    pass


class ModerationAccessError(PermissionError):
    pass


def _find_user(username):
    if not username:
        return None
    login = username.strip().lstrip("@")
    if not login:
        return None
    matches = User.query.filter(
        or_(
            func.lower(User.username) == login.lower(),
            func.lower(User.twitch_id) == login.lower(),
        )
    ).all()
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0]
    # Prefer Twitch-linked user when resolving by username/twitch_id to avoid local admin collision.
    for u in matches:
        if u.twitch_id is not None:
            return u
    return matches[0]


def _can_manage_moderators(actor_user, streamer):
    if streamer is None:
        return False
    if actor_user.global_role == "admin":
        return True
    return bool(streamer.is_active and streamer.user_id == actor_user.id)


def add_moderator(streamer, target_username, actor_user):
    if not _can_manage_moderators(actor_user, streamer):
        raise ModerationAccessError("Нет прав на управление модераторами")
    target = _find_user(target_username)
    if target is None:
        raise ModerationError("Пользователь не найден")
    if target.id == streamer.user_id:
        raise ModerationError("Нельзя добавить владельца канала")
    existing = ChannelModerator.query.filter_by(streamer_id=streamer.id, user_id=target.id).first()
    if existing is not None:
        raise ModerationError("Пользователь уже модератор")
    mod = ChannelModerator(streamer_id=streamer.id, user_id=target.id, assigned_by_id=actor_user.id)
    db.session.add(mod)
    db.session.add(AuditLog(
        actor_id=actor_user.id,
        streamer_id=streamer.id,
        action="moderator_added",
        details_json={"target_user_id": target.id, "target_username": target.username},
    ))
    db.session.commit()
    return mod


def remove_moderator(streamer, moderator_user_id, actor_user):
    if not _can_manage_moderators(actor_user, streamer):
        raise ModerationAccessError("Нет прав на управление модераторами")
    mod = ChannelModerator.query.filter_by(streamer_id=streamer.id, user_id=moderator_user_id).first()
    if mod is None:
        raise ModerationError("Модератор не найден")
    db.session.delete(mod)
    db.session.add(AuditLog(
        actor_id=actor_user.id,
        streamer_id=streamer.id,
        action="moderator_removed",
        details_json={"target_user_id": moderator_user_id},
    ))
    db.session.commit()
    return True


def manual_adjust_balance(actor_user, streamer_id, target_username, amount, reason):
    streamer = db.session.get(Streamer, streamer_id)
    if streamer is None or (actor_user.global_role != "admin" and not streamer.is_active):
        raise ModerationError("Канал не найден")
    if not _can_manage_streamer(actor_user, streamer_id):
        raise ModerationAccessError("Нет прав на корректировку баланса")
    amount = parse_strict_int(
        amount,
        "Сумма",
        min_value=-INT64_MAX,
        max_value=INT64_MAX,
        exc_cls=ModerationError,
    )
    if amount == 0:
        raise ModerationError("Сумма не может быть равна нулю")
    if not reason or not str(reason).strip():
        raise ModerationError("Причина обязательна")
    target = _find_user(target_username)
    if target is None:
        raise ModerationError("Пользователь не найден")
    reason = str(reason).strip()[:500]
    try:
        change_balance(
            user_id=target.id,
            streamer_id=streamer_id,
            amount=amount,
            tx_type="manual_adjust",
            actor_id=actor_user.id,
            reason=reason,
            commit=False,
        )
        db.session.add(AuditLog(
            actor_id=actor_user.id,
            streamer_id=streamer_id,
            action="manual_balance_adjust",
            details_json={"target_user_id": target.id, "target_username": target.username, "amount": amount, "reason": reason},
        ))
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return target


def toggle_user_ban(actor_user, target_user_id):
    if actor_user is None or actor_user.global_role != "admin":
        raise ModerationAccessError("Только администратор может управлять блокировками")
    target = db.session.get(User, target_user_id)
    if target is None:
        raise ModerationError("Пользователь не найден")
    if target.id == actor_user.id:
        raise ModerationError("Нельзя забанить себя")
    try:
        target.is_banned = not target.is_banned
        db.session.add(
            AuditLog(
                actor_id=actor_user.id,
                action="user_ban_toggled",
                details_json={"target_user_id": target.id, "is_banned": target.is_banned},
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return target


def get_audit_logs(actor_user, streamer_id=None, limit=50):
    if actor_user.global_role == "admin":
        query = AuditLog.query
        if streamer_id is not None:
            query = query.filter_by(streamer_id=streamer_id)
        return query.order_by(AuditLog.created_at.desc()).limit(limit).all()
    # streamer or moderator
    if streamer_id is not None and _can_manage_streamer(actor_user, streamer_id):
        return AuditLog.query.filter_by(streamer_id=streamer_id).order_by(AuditLog.created_at.desc()).limit(limit).all()
    # streamer's own channels
    owned = Streamer.query.filter_by(user_id=actor_user.id).all()
    streamer_ids = [s.id for s in owned]
    if streamer_ids:
        return AuditLog.query.filter(AuditLog.streamer_id.in_(streamer_ids)).order_by(AuditLog.created_at.desc()).limit(limit).all()
    return []
