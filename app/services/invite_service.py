import re
import secrets
import string
from datetime import timedelta, timezone

from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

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
from app.services.case_service import STARTER_DESCRIPTION, STARTER_TITLE
from app.services.operation_service import begin_sqlite_write
from app.utils.time import utcnow as _utcnow
from app.utils.validation import INT32_MAX, parse_strict_int


class InviteError(ValueError):
    pass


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
    uses = parse_strict_int(
        1 if max_uses is None else max_uses,
        "Лимит использований",
        min_value=1,
        max_value=INT32_MAX,
        exc_cls=InviteError,
    )

    expires_at = None
    if expires_in_days is not None:
        days = parse_strict_int(
            expires_in_days,
            "Срок действия",
            min_value=1,
            max_value=3650,
            exc_cls=InviteError,
        )
        expires_at = _utcnow() + timedelta(days=days)

    clean_target = (str(target_twitch_login).strip().lstrip("@")[:100] or None) if target_twitch_login else None
    clean_note = (str(note).strip()[:1000] or None) if note else None

    code = _generate_code()
    invite = InviteCode(
        code=code,
        created_by_id=admin_user.id if admin_user is not None else None,
        target_twitch_login=clean_target,
        max_uses=uses,
        expires_at=expires_at,
        note=clean_note,
        is_active=True,
    )
    try:
        db.session.add(invite)
        db.session.flush()

        db.session.add(AuditLog(
            actor_id=admin_user.id if admin_user is not None else None,
            action="invite_created",
            details_json={
                "invite_code_id": invite.id,
                "code": code,
                "target_twitch_login": clean_target,
                "max_uses": invite.max_uses,
            },
        ))
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return invite


def redeem_invite(user, code):
    try:
        begin_sqlite_write()
        invite = InviteCode.query.filter_by(code=code).populate_existing().with_for_update().first()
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

        claimed = db.session.execute(
            update(InviteCode)
            .where(InviteCode.id == invite.id, InviteCode.is_active.is_(True),
                   InviteCode.uses_count < InviteCode.max_uses)
            .values(uses_count=InviteCode.uses_count + 1,
                    is_active=InviteCode.uses_count + 1 < InviteCode.max_uses)
            .execution_options(synchronize_session=False)
        )
        if claimed.rowcount != 1:
            raise InviteError("Лимит использований кода исчерпан")
        db.session.refresh(invite)

        db.session.add(InviteRedemption(
            invite_code_id=invite.id,
            user_id=user.id,
        ))

        streamer = None
        for attempt in range(5):
            candidate_slug = _unique_streamer_slug(user.username or "")
            if attempt > 0:
                candidate_slug = f"{candidate_slug[:80]}_{secrets.token_hex(3)}"
            try:
                with db.session.begin_nested():
                    streamer = Streamer(
                        user_id=user.id,
                        slug=candidate_slug,
                        is_active=True,
                    )
                    db.session.add(streamer)
                    db.session.flush()
                break
            except IntegrityError:
                if Streamer.query.filter_by(user_id=user.id).first() is not None:
                    raise InviteError("Пользователь уже является стримером")
                if attempt == 4:
                    raise

        from app.services.shop_starter import seed_channel_shop
        seed_channel_shop(streamer)

        currency = Currency(
            streamer_id=streamer.id,
            name=f"Монеты {user.display_name or user.username}"[:100],
            symbol="🪙",
        )
        db.session.add(currency)

        case = Case(
            streamer_id=streamer.id,
            title=STARTER_TITLE,
            description=STARTER_DESCRIPTION,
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
