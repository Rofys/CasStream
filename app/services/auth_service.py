from urllib.parse import urlencode

import requests
from flask import current_app, session

from app import db
from app.models import AuditLog, Case, CaseItem, ChannelModerator, Currency, Streamer, User
from app.services.twitch_service import TwitchAuthError, save_streamer_tokens
from app.utils.themes import normalize_theme_payload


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
    session.pop("user_id", None)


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
    streamer = Streamer.query.filter_by(user_id=user.id).first()
    if streamer is not None and (save_streamer_tokens_flag or refresh_token or access_token):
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
