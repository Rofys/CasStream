import re
import secrets
import string
from datetime import datetime, timedelta, timezone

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


def _unique_streamer_slug(raw_username: str) -> str:
    base = re.sub(r"[^a-z0-9_-]+", "", (raw_username or "").strip().lower())
    if not base:
        base = "streamer"
    base = base[:85]
    candidate = base
    counter = 2
    while Streamer.query.filter_by(slug=candidate).first() is not None:
        candidate = f"{base}_{counter}"
        counter += 1
    return candidate


def create_invite(admin_user, target_twitch_login=None, max_uses=1, expires_in_days=None, note=None):
    uses = 1 if max_uses is None else max_uses
    if isinstance(uses, bool):
        raise InviteError("Лимит использований должен быть целым числом")
    try:
        uses = int(uses)
    except (TypeError, ValueError):
        raise InviteError("Лимит использований должен быть целым числом")
    if uses < 1:
        raise InviteError("Лимит использований должен быть не меньше 1")

    expires_at = None
    if expires_in_days is not None:
        if isinstance(expires_in_days, bool):
            raise InviteError("Срок действия должен быть целым числом дней")
        try:
            days = int(expires_in_days)
        except (TypeError, ValueError):
            raise InviteError("Срок действия должен быть целым числом дней")
        expires_at = _utcnow() + timedelta(days=days)

    code = _generate_code()
    invite = InviteCode(
        code=code,
        created_by_id=admin_user.id if admin_user is not None else None,
        target_twitch_login=target_twitch_login,
        max_uses=uses,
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
            slug=_unique_streamer_slug(user.username or ""),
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
