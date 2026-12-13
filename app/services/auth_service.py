import re
import threading
import time
from urllib.parse import urlencode

import requests
from flask import current_app, session
from sqlalchemy import func
from werkzeug.security import check_password_hash, generate_password_hash

from app import db
from app.models import AuditLog, Case, CaseItem, ChannelModerator, Currency, Streamer, User
from app.services.twitch_service import TwitchAuthError, save_streamer_tokens
from app.utils.themes import normalize_theme_payload

_ADMIN_LOGIN_LOCK = threading.Lock()
_ADMIN_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,50}$")
_DUMMY_PASSWORD_HASH = generate_password_hash("casstream-dummy-timing-guard-password")
_ADMIN_WINDOW_SECONDS = 900  # 15 minutes
_ADMIN_MAX_ATTEMPTS_PER_USER_IP = 5
_ADMIN_MAX_ATTEMPTS_PER_IP = 15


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


def get_current_user():
    user_id = session.get("user_id")
    if not user_id:
        return None
    user = db.session.get(User, user_id)
    if user is None or user.is_banned:
        session.pop("user_id", None)
        return None
    return user


def login_user(user):
    session["user_id"] = user.id
    session.permanent = False


def logout_user():
    session.clear()


def _prune_attempts(bucket, now):
    cutoff = now - _ADMIN_WINDOW_SECONDS
    return [ts for ts in bucket if ts > cutoff]


def _gc_attempt_store(store, now):
    if len(store) > 512:
        stale_keys = [k for k, vals in store.items() if not _prune_attempts(vals, now)]
        for k in stale_keys:
            store.pop(k, None)


def is_admin_login_rate_limited(remote_ip, username=""):
    now = time.monotonic()
    ip_key = f"ip:{remote_ip or 'unknown'}"
    user_ip_key = f"uip:{remote_ip or 'unknown'}:{(username or '').strip().lower()}"
    with _ADMIN_LOGIN_LOCK:
        store = current_app.extensions.setdefault("admin_login_attempts", {})
        _gc_attempt_store(store, now)
        ip_attempts = _prune_attempts(store.get(ip_key, []), now)
        if ip_attempts:
            store[ip_key] = ip_attempts
        else:
            store.pop(ip_key, None)
        if len(ip_attempts) >= _ADMIN_MAX_ATTEMPTS_PER_IP:
            return True
        if username:
            uip_attempts = _prune_attempts(store.get(user_ip_key, []), now)
            if uip_attempts:
                store[user_ip_key] = uip_attempts
            else:
                store.pop(user_ip_key, None)
            if len(uip_attempts) >= _ADMIN_MAX_ATTEMPTS_PER_USER_IP:
                return True
    return False


def record_admin_login_failure(remote_ip, username=""):
    now = time.monotonic()
    ip_key = f"ip:{remote_ip or 'unknown'}"
    user_ip_key = f"uip:{remote_ip or 'unknown'}:{(username or '').strip().lower()}"
    with _ADMIN_LOGIN_LOCK:
        store = current_app.extensions.setdefault("admin_login_attempts", {})
        _gc_attempt_store(store, now)
        ip_attempts = _prune_attempts(store.get(ip_key, []), now)
        ip_attempts.append(now)
        store[ip_key] = ip_attempts
        if username:
            uip_attempts = _prune_attempts(store.get(user_ip_key, []), now)
            uip_attempts.append(now)
            store[user_ip_key] = uip_attempts


def clear_admin_login_failures(remote_ip, username=""):
    user_ip_key = f"uip:{remote_ip or 'unknown'}:{(username or '').strip().lower()}"
    with _ADMIN_LOGIN_LOCK:
        store = current_app.extensions.get("admin_login_attempts")
        if isinstance(store, dict):
            store.pop(user_ip_key, None)


def create_or_update_local_admin(username, password, display_name=None):
    clean_username = (username or "").strip()
    if not _ADMIN_USERNAME_RE.match(clean_username):
        raise ValueError("Логин должен содержать 3–50 символов (латиница, цифры, _, -, .)")
    if not password or len(password) < 12:
        raise ValueError("Пароль администратора должен быть не короче 12 символов")

    existing = User.query.filter(func.lower(User.username) == clean_username.lower()).first()
    if existing is not None:
        if existing.twitch_id is not None:
            raise ValueError(
                f"Логин '{clean_username}' уже занят Twitch-пользователем. Выберите отдельный логин для локального администратора."
            )
        user = existing
        user.global_role = "admin"
        user.is_banned = False
        user.password_hash = generate_password_hash(password)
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
    user = User.query.filter(func.lower(User.username) == clean_username.lower()).first()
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

    token_resp = requests.post(
        "https://id.twitch.tv/oauth2/token",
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

    user_resp = requests.get(
        "https://api.twitch.tv/helix/users",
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
        if save_streamer_tokens_flag:
            db.session.add(
                AuditLog(
                    actor_id=user.id,
                    streamer_id=streamer.id,
                    action="twitch_channel_connected",
                    details_json={"twitch_id": twitch_id, "twitch_login": login},
                )
            )

    db.session.commit()
    return user
