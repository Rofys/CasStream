import secrets
import string
from datetime import datetime, timedelta, timezone

from flask import current_app

from app import db
from app.models import (
    User,
    Streamer,
    Currency,
    Case,
    CaseItem,
    PrizeTemplate,
    InviteCode,
    InviteRedemption,
    AuditLog,
)


class InviteError(ValueError):
    pass


def _utcnow():
    return datetime.now(timezone.utc)


def _generate_code():
    alphabet = string.ascii_uppercase + string.digits
    while True:
        part1 = "".join(secrets.choice(alphabet) for _ in range(4))
        part2 = "".join(secrets.choice(alphabet) for _ in range(4))
        code = f"STRM-{part1}-{part2}"
        if not InviteCode.query.filter_by(code=code).first():
            return code


def create_invite(admin_user, target_twitch_login=None, max_uses=1, expires_in_days=None, note=None):
    expires_at = None
    if expires_in_days is not None:
        expires_at = _utcnow() + timedelta(days=expires_in_days)

    code = _generate_code()
    invite = InviteCode(
        code=code,
        created_by_id=admin_user.id if admin_user is not None else None,
        target_twitch_login=target_twitch_login,
        max_uses=max_uses if max_uses is not None else 1,
        expires_at=expires_at,
        note=note,
        is_active=True,
    )
    db.session.add(invite)
    db.session.flush()

    db.session.add(AuditLog(
        actor_id=admin_user.id if admin_user is not None else None,
        action="invite_created",
        details_json={
            "invite_code_id": invite.id,
            "code": code,
            "target_twitch_login": target_twitch_login,
            "max_uses": invite.max_uses,
        },
    ))
    db.session.commit()
    return invite


def redeem_invite(user, code):
    try:
        invite = InviteCode.query.filter_by(code=code).with_for_update().first()
        if invite is None:
            raise InviteError("Код не найден")

        now = _utcnow()
        expires_at = invite.expires_at
        if expires_at is not None and expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at is not None and expires_at < now:
            raise InviteError("Срок действия кода истёк")

        if invite.uses_count >= invite.max_uses:
            raise InviteError("Лимит использований кода исчерпан")

        if not invite.is_active:
            raise InviteError("Код неактивен")

        if invite.target_twitch_login:
            if (user.username or "").lower() != invite.target_twitch_login.lower():
                raise InviteError("Код предназначен другому пользователю")

        existing_streamer = Streamer.query.filter_by(user_id=user.id).first()
        if existing_streamer is not None:
            raise InviteError("Пользователь уже является стримером")

        invite.uses_count += 1
        if invite.uses_count >= invite.max_uses:
            invite.is_active = False

        db.session.add(InviteRedemption(
            invite_code_id=invite.id,
            user_id=user.id,
        ))

        streamer = Streamer(
            user_id=user.id,
            slug=(user.username or "").lower(),
            is_active=True,
        )
        db.session.add(streamer)
        db.session.flush()

        currency = Currency(
            streamer_id=streamer.id,
            name=f"Монеты {user.display_name or user.username}",
            symbol="🪙",
        )
        db.session.add(currency)

        case = Case(
            streamer_id=streamer.id,
            title="Стартовый кейс (черновик)",
            description="Стартовый кейс, созданный при активации инвайта",
            price=100,
            is_active=False,
        )
        db.session.add(case)
        db.session.flush()

        templates = PrizeTemplate.query.all()
        for template in templates:
            db.session.add(CaseItem(
                case_id=case.id,
                title=template.title,
                description=template.description,
                icon_url=template.icon_url,
                rarity=template.default_rarity or "common",
                item_type="prize",
                currency_amount=None,
                weight=1,
            ))

        db.session.add(AuditLog(
            actor_id=user.id,
            streamer_id=streamer.id,
            action="invite_redeemed",
            details_json={
                "invite_code_id": invite.id,
                "code": invite.code,
                "streamer_id": streamer.id,
            },
        ))

        db.session.commit()
        return streamer
    except Exception:
        db.session.rollback()
        raise
