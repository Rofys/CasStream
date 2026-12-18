import re
from datetime import timedelta
from urllib.parse import urlencode

import requests
from flask import current_app, g, has_app_context, has_request_context, session
from sqlalchemy import func, inspect as sa_inspect
from werkzeug.security import check_password_hash, generate_password_hash

from app import db
from app.models import AdminLoginAttempt, AuditLog, Case, CaseItem, ChannelModerator, Currency, Streamer, User
from app.services.twitch.http import http_request
from app.services.twitch_service import TwitchAuthError, save_streamer_tokens
from app.utils.themes import normalize_theme_payload
from app.utils.time import utcnow

_ADMIN_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,50}$")
_DUMMY_PASSWORD_HASH = generate_password_hash("casstream-dummy-timing-guard-password")
_ADMIN_WINDOW_SECONDS = 900  # 15 minutes (per-IP & per-user+IP)
_ADMIN_GLOBAL_USER_WINDOW_SECONDS = 120  # 2 minutes (global per-username — limits distributed brute-force without prolonged lockout DoS)
_ADMIN_MAX_ATTEMPTS_PER_USER_IP = 5
_ADMIN_MAX_ATTEMPTS_PER_IP = 15
_ADMIN_MAX_ATTEMPTS_PER_USER = 20


DEV_USERS = {
    "admin": ("dev_admin", "admin", "Dev Admin"),
    "streamer": ("dev_streamer", "user", "Dev Streamer"),
    "streamer2": ("dev_streamer_2", "user", "NeonFox"),
    "streamer3": ("dev_streamer_3", "user", "CyberWolf"),
    "mod": ("dev_mod", "user", "Dev Moderator"),
    "viewer": ("dev_viewer", "user", "Dev Viewer"),
}

DEV_STREAMER_PROFILES = {
    "streamer2": {
        "slug": "neonfox",
        "bio": "Ночные стримы, инди-хорроры и розыгрыши кейсов для чата.",
        "is_live": True,
        "stream_title": "Ночной марафон • Играем и открываем кейсы!",
        "currency_name": "FoxCoin",
        "currency_symbol": "🦊",
        "preset": "cyber_crimson",
        "case_title": "Ночной кейс Fox",
        "case_price": 50,
    },
    "streamer3": {
        "slug": "cyberwolf",
        "bio": "Соревновательные катки, разборы и призы за баллы канала.",
        "is_live": False,
        "stream_title": None,
        "currency_name": "WolfBit",
        "currency_symbol": "⚡",
        "preset": "emerald_arcade",
        "case_title": "Кейс Волка",
        "case_price": 75,
    },
}


def _is_session_valid_for_user(user) -> bool:
    if user is None or user.is_banned:
        return False
    sess_sv = session.get("sv")
    if sess_sv is not None and int(sess_sv) != int(getattr(user, "session_version", 1) or 1):
        return False
    if user.global_role == "admin" and has_app_context():
        login_at = session.get("login_at")
        max_age = int(current_app.config.get("ADMIN_SESSION_MAX_AGE_SECONDS", 12 * 3600) or 0)
        if login_at is not None and max_age > 0:
            try:
                if (utcnow().timestamp() - float(login_at)) > max_age:
                    return False
            except (TypeError, ValueError):
                return False
    return True


def get_current_user():
    user_id = session.get("user_id")
    if not user_id:
        if has_request_context():
            g._cached_current_user_id = None
            g._cached_current_user = None
        return None
    if has_request_context() and getattr(g, "_cached_current_user_id", None) == user_id:
        cached = getattr(g, "_cached_current_user", None)
        if cached is not None:
            try:
                if sa_inspect(cached).persistent and _is_session_valid_for_user(cached):
                    return cached
            except Exception:
                g._cached_current_user_id = None
                g._cached_current_user = None
    user = db.session.get(User, user_id)
    if not _is_session_valid_for_user(user):
        session.pop("user_id", None)
        session.pop("sv", None)
        session.pop("login_at", None)
        if has_request_context():
            g._cached_current_user_id = None
            g._cached_current_user = None
        return None
    if has_request_context():
        g._cached_current_user_id = user_id
        g._cached_current_user = user
    return user


def login_user(user):
    session["user_id"] = user.id
    session["sv"] = int(getattr(user, "session_version", 1) or 1)
    session["login_at"] = int(utcnow().timestamp())
    session.permanent = False
    if has_request_context():
        g._cached_current_user_id = user.id
        g._cached_current_user = user


def logout_user():
    session.clear()
    if has_request_context():
        g._cached_current_user_id = None
        g._cached_current_user = None


def _admin_attempt_cutoff(window_seconds=_ADMIN_WINDOW_SECONDS):
    return utcnow() - timedelta(seconds=window_seconds)


def _trusted_admin_ips() -> set[str]:
    if not has_app_context():
        return set()
    raw = str(current_app.config.get("ADMIN_TRUSTED_IPS") or "")
    return {p.strip() for p in raw.split(",") if p.strip()}


def cleanup_old_login_attempts(commit=True):
    cutoff = _admin_attempt_cutoff()
    deleted = (
        AdminLoginAttempt.query.filter(AdminLoginAttempt.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    if commit:
        db.session.commit()
    return deleted


def is_admin_login_rate_limited(remote_ip, username=""):
    ip_clean = str(remote_ip or "unknown").strip()[:64]
    user_clean = str(username or "").strip().lower()[:100]
    cutoff = _admin_attempt_cutoff(_ADMIN_WINDOW_SECONDS)

    ip_count = AdminLoginAttempt.query.filter(
        AdminLoginAttempt.ip_address == ip_clean,
        AdminLoginAttempt.created_at >= cutoff,
    ).count()
    if ip_count >= _ADMIN_MAX_ATTEMPTS_PER_IP:
        return True

    if user_clean:
        uip_count = AdminLoginAttempt.query.filter(
            AdminLoginAttempt.ip_address == ip_clean,
            AdminLoginAttempt.username == user_clean,
            AdminLoginAttempt.created_at >= cutoff,
        ).count()
        if uip_count >= _ADMIN_MAX_ATTEMPTS_PER_USER_IP:
            return True
        if ip_clean not in _trusted_admin_ips():
            global_cutoff = _admin_attempt_cutoff(_ADMIN_GLOBAL_USER_WINDOW_SECONDS)
            user_total_count = AdminLoginAttempt.query.filter(
                AdminLoginAttempt.username == user_clean,
                AdminLoginAttempt.created_at >= global_cutoff,
            ).count()
            if user_total_count >= _ADMIN_MAX_ATTEMPTS_PER_USER:
                return True
    return False


def record_admin_login_failure(remote_ip, username=""):
    ip_clean = str(remote_ip or "unknown").strip()[:64]
    user_clean = str(username or "").strip().lower()[:100]
    try:
        attempt = AdminLoginAttempt(
            ip_address=ip_clean,
            username=user_clean,
        )
        db.session.add(attempt)
        db.session.commit()
        return attempt.id
    except Exception:
        db.session.rollback()
        raise


def reserve_admin_login_attempt(remote_ip, username=""):
    """Records an attempt atomically BEFORE slow password hashing to block parallel burst bypasses.

    Returns (allowed: bool, attempt_id: int | None). On successful login, caller removes it via clear_admin_login_failures.
    """
    if is_admin_login_rate_limited(remote_ip, username):
        return False, None
    attempt_id = record_admin_login_failure(remote_ip, username)
    # Re-check counts including this reservation (subtracting 1 for self so the N-th attempt is still evaluated).
    ip_clean = str(remote_ip or "unknown").strip()[:64]
    user_clean = str(username or "").strip().lower()[:100]
    cutoff = _admin_attempt_cutoff(_ADMIN_WINDOW_SECONDS)
    if (
        AdminLoginAttempt.query.filter(
            AdminLoginAttempt.ip_address == ip_clean,
            AdminLoginAttempt.created_at >= cutoff,
        ).count()
        > _ADMIN_MAX_ATTEMPTS_PER_IP
    ):
        return False, attempt_id
    if user_clean:
        if (
            AdminLoginAttempt.query.filter(
                AdminLoginAttempt.ip_address == ip_clean,
                AdminLoginAttempt.username == user_clean,
                AdminLoginAttempt.created_at >= cutoff,
            ).count()
            > _ADMIN_MAX_ATTEMPTS_PER_USER_IP
        ):
            return False, attempt_id
        if ip_clean not in _trusted_admin_ips():
            global_cutoff = _admin_attempt_cutoff(_ADMIN_GLOBAL_USER_WINDOW_SECONDS)
            if (
                AdminLoginAttempt.query.filter(
                    AdminLoginAttempt.username == user_clean,
                    AdminLoginAttempt.created_at >= global_cutoff,
                ).count()
                > _ADMIN_MAX_ATTEMPTS_PER_USER
            ):
                return False, attempt_id
    return True, attempt_id


def clear_admin_login_failures(remote_ip, username=""):
    ip_clean = str(remote_ip or "unknown").strip()[:64]
    user_clean = str(username or "").strip().lower()[:100]
    try:
        query = AdminLoginAttempt.query.filter(AdminLoginAttempt.ip_address == ip_clean)
        if user_clean:
            query = query.filter(AdminLoginAttempt.username == user_clean)
        query.delete(synchronize_session=False)
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise


def create_or_update_local_admin(username, password, display_name=None):
    clean_username = (username or "").strip()
    if not _ADMIN_USERNAME_RE.match(clean_username):
        raise ValueError("Логин должен содержать 3–50 символов (латиница, цифры, _, -, .)")
    if not password or len(password) < 12:
        raise ValueError("Пароль администратора должен быть не короче 12 символов")

    twitch_conflict = User.query.filter(
        func.lower(User.username) == clean_username.lower(),
        User.twitch_id.isnot(None),
    ).first()
    if twitch_conflict is not None:
        raise ValueError(
            f"Логин '{clean_username}' уже занят Twitch-пользователем. Выберите отдельный логин для локального администратора."
        )

    existing = User.query.filter(
        func.lower(User.username) == clean_username.lower(),
        User.twitch_id.is_(None),
    ).first()
    if existing is not None:
        user = existing
        user.global_role = "admin"
        user.is_banned = False
        user.password_hash = generate_password_hash(password)
        user.session_version = (user.session_version or 1) + 1
        if display_name:
            user.display_name = display_name.strip()[:100]
        created = False
    else:
        user = User(
            twitch_id=None,
            username=clean_username,
            display_name=(display_name or clean_username).strip()[:100],
            global_role="admin",
            password_hash=generate_password_hash(password),
            is_banned=False,
        )
        db.session.add(user)
        db.session.flush()
        created = True

    db.session.add(
        AuditLog(
            actor_id=None,
            action="cli_local_admin_saved",
            details_json={
                "user_id": user.id,
                "username": user.username,
                "created": created,
            },
        )
    )
    db.session.commit()
    return user, created


def authenticate_local_admin(username, password, remote_ip=None):
    clean_username = (username or "").strip()
    if not clean_username or not password:
        return None
    user = User.query.filter(
        func.lower(User.username) == clean_username.lower(),
        User.password_hash.isnot(None),
    ).first()
    if (
        user is None
        or user.global_role != "admin"
        or user.is_banned
        or not user.password_hash
    ):
        # Timing guard against username enumeration
        check_password_hash(_DUMMY_PASSWORD_HASH, password)
        return None
    if not check_password_hash(user.password_hash, password):
        return None
    db.session.add(
        AuditLog(
            actor_id=user.id,
            action="admin_login",
            details_json={"username": user.username, "ip": remote_ip},
        )
    )
    db.session.commit()
    return user


def authenticate_dev(role):
    if role not in DEV_USERS:
        return None
    username, global_role, display_name = DEV_USERS[role]
    user = User.query.filter_by(username=username).first()
    if user is None:
        user = User(
            username=username,
            display_name=display_name,
            global_role=global_role,
            twitch_id=f"dev_{role}",
        )
        db.session.add(user)
        db.session.commit()
    if user.is_banned:
        return None
    if role in DEV_STREAMER_PROFILES:
        _ensure_dev_streamer_profile(user, role)
    return user


def ensure_dev_moderator_assignment(mod_user):
    neonfox = Streamer.query.filter_by(slug="neonfox").first()
    if neonfox is None or neonfox.user_id == mod_user.id:
        return None
    existing = ChannelModerator.query.filter_by(
        streamer_id=neonfox.id, user_id=mod_user.id
    ).first()
    if existing is None:
        existing = ChannelModerator(
            streamer_id=neonfox.id,
            user_id=mod_user.id,
            assigned_by_id=neonfox.user_id,
        )
        db.session.add(existing)
        db.session.commit()
    return existing


def _ensure_dev_streamer_profile(user, role):
    cfg = DEV_STREAMER_PROFILES[role]
    streamer = Streamer.query.filter_by(user_id=user.id).first()
    if streamer is None:
        streamer = Streamer(
            user_id=user.id,
            slug=cfg["slug"],
            bio=cfg["bio"],
            is_live=cfg["is_live"],
            stream_title=cfg["stream_title"],
            is_active=True,
            socials_json={"twitch": user.username},
            theme_json=normalize_theme_payload(cfg["preset"], None, None),
        )
        db.session.add(streamer)
        db.session.flush()
        from app.services.shop_starter import seed_channel_shop
        seed_channel_shop(streamer)
        db.session.add(
            Currency(
                streamer_id=streamer.id,
                name=cfg["currency_name"],
                symbol=cfg["currency_symbol"],
            )
        )
        case = Case(
            streamer_id=streamer.id,
            title=cfg["case_title"],
            description="Стартовый кейс канала для быстрого тестирования.",
            price=cfg["case_price"],
            is_active=True,
        )
        db.session.add(case)
        db.session.flush()
        db.session.add_all([
            CaseItem(case_id=case.id, title="Сказать привет на стриме", rarity="common", item_type="prize", weight=45),
            CaseItem(case_id=case.id, title="Бонус валюты +150", rarity="rare", item_type="currency", currency_amount=150, weight=30),
            CaseItem(case_id=case.id, title="Сигна от стримера", rarity="epic", item_type="prize", weight=18),
            CaseItem(case_id=case.id, title="Выбор следующей игры", rarity="legendary", item_type="prize", weight=7),
        ])
        db.session.commit()
    return streamer


def twitch_auth_url(state=None, scopes=None):
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    redirect_uri = current_app.config.get("TWITCH_REDIRECT_URI", "")
    if not client_id:
        raise TwitchAuthError("TWITCH_CLIENT_ID не настроен")
    scope_str = " ".join(scopes) if scopes else "user:read:email"
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": scope_str,
    }
    if state:
        params["state"] = state
    return f"https://id.twitch.tv/oauth2/authorize?{urlencode(params)}"


def twitch_callback(code, current_user=None, save_streamer_tokens_flag=False):
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    client_secret = current_app.config.get("TWITCH_CLIENT_SECRET", "")
    redirect_uri = current_app.config.get("TWITCH_REDIRECT_URI", "")
    if not client_id or not client_secret:
        raise TwitchAuthError("Twitch Client ID/Secret не настроены")

    token_resp = http_request(
        "POST",
        "https://id.twitch.tv/oauth2/token",
        requests_mod=requests,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "code": code,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        },
        timeout=10,
    )
    token_resp.raise_for_status()
    token_data = token_resp.json()
    access_token = token_data.get("access_token")
    refresh_token = token_data.get("refresh_token")
    expires_in = token_data.get("expires_in")
    if not access_token:
        raise TwitchAuthError("Twitch не вернул access_token")

    user_resp = http_request(
        "GET",
        "https://api.twitch.tv/helix/users",
        requests_mod=requests,
        headers={
            "Client-Id": client_id,
            "Authorization": f"Bearer {access_token}",
        },
        timeout=10,
    )
    user_resp.raise_for_status()
    data = user_resp.json().get("data", [])
    if not data:
        return None
    twitch_user = data[0]

    twitch_id = str(twitch_user.get("id") or "")
    if not twitch_id:
        return None

    login = twitch_user.get("login") or twitch_id
    display_name = twitch_user.get("display_name") or login
    avatar_url = twitch_user.get("profile_image_url")

    if current_user is not None:
        if current_user.is_banned:
            return current_user
        if (
            current_user.twitch_id
            and not str(current_user.twitch_id).startswith("dev_")
            and str(current_user.twitch_id) != twitch_id
        ):
            raise TwitchAuthError("К вашему аккаунту уже привязан другой Twitch-аккаунт")
        conflict = User.query.filter(User.twitch_id == twitch_id, User.id != current_user.id).first()
        if conflict is not None:
            raise TwitchAuthError("Этот Twitch-аккаунт уже привязан к другому пользователю")
        user = current_user
        user.twitch_id = twitch_id
        user.username = login
        user.display_name = display_name
        user.avatar_url = avatar_url
    else:
        user = User.query.filter_by(twitch_id=twitch_id).first()
        if user is None:
            user = User(
                twitch_id=twitch_id,
                username=login,
                display_name=display_name,
                avatar_url=avatar_url,
                global_role="user",
            )
            db.session.add(user)
        else:
            if user.is_banned:
                return user
            user.username = login
            user.display_name = display_name
            user.avatar_url = avatar_url

    db.session.flush()
    raw_scope = token_data.get("scope")
    if isinstance(raw_scope, str):
        granted_scopes = set(raw_scope.split())
    elif isinstance(raw_scope, (list, tuple, set)):
        granted_scopes = {str(s) for s in raw_scope}
    else:
        granted_scopes = set()

    streamer = Streamer.query.filter_by(user_id=user.id).first()
    has_channel_scope = bool(
        {"channel:read:redemptions", "channel:manage:redemptions"} & granted_scopes
    )
    if streamer is not None and (save_streamer_tokens_flag or has_channel_scope):
        save_streamer_tokens(
            streamer,
            access_token=access_token,
            refresh_token=refresh_token,
            expires_in=expires_in,
            commit=False,
        )
        # Keep only the capability the cabinet needs, never the OAuth response.
        can_manage = ("channel:manage:redemptions" in granted_scopes
                      if isinstance(raw_scope, (str, list, tuple, set)) else None)
        db.session.add(AuditLog(
            actor_id=user.id,
            streamer_id=streamer.id,
            action="twitch_channel_connected",
            details_json={"twitch_id": twitch_id, "twitch_login": login,
                          "can_manage_redemptions": can_manage},
        ))

    db.session.commit()
    return user
