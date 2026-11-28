import os

import requests
from flask import current_app, session

from app import db
from app.models import User


DEV_USERS = {
    "admin": ("dev_admin", "admin", "Dev Admin"),
    "streamer": ("dev_streamer", "user", "Dev Streamer"),
    "mod": ("dev_mod", "user", "Dev Moderator"),
    "viewer": ("dev_viewer", "user", "Dev Viewer"),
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
    return user


def twitch_auth_url():
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    redirect_uri = current_app.config.get("TWITCH_REDIRECT_URI", "")
    return (
        "https://id.twitch.tv/oauth2/authorize"
        f"?client_id={client_id}"
        f"&redirect_uri={redirect_uri}"
        "&response_type=code"
        "&scope=user:read:email"
    )


def twitch_callback(code):
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    client_secret = current_app.config.get("TWITCH_CLIENT_SECRET", "")
    redirect_uri = current_app.config.get("TWITCH_REDIRECT_URI", "")

    token_resp = requests.post(
        "https://id.twitch.tv/oauth2/token",
        params={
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

    twitch_id = twitch_user.get("id")
    user = User.query.filter_by(twitch_id=twitch_id).first()
    if user is None:
        user = User(
            twitch_id=twitch_id,
            username=twitch_user.get("login", twitch_id),
            display_name=twitch_user.get("display_name"),
            avatar_url=twitch_user.get("profile_image_url"),
            global_role="user",
        )
        db.session.add(user)
    else:
        user.username = twitch_user.get("login", user.username)
        user.display_name = twitch_user.get("display_name", user.display_name)
        user.avatar_url = twitch_user.get("profile_image_url", user.avatar_url)
    db.session.commit()
    return user
