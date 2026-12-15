import logging

from flask import current_app
from sqlalchemy.orm import joinedload

from app import db
from app.models import AuditLog, Streamer
from app.services.twitch.exceptions import TWITCH_HELIX_STREAMS_URL, TWITCH_HELIX_USERS_URL, TwitchError
from app.services.twitch.http import http_request
from app.services.twitch.oauth import get_app_access_token
from app.utils.time import utcnow
from app.utils.uploads import remove_uploaded_image

logger = logging.getLogger(__name__)


def _requests_mod():
    from app.services import twitch_service

    return twitch_service.requests


def sync_streamers_live_status():
    """Polls Twitch Helix /streams in batches of 100 with first=100 and cursor pagination."""
    streamers = (
        Streamer.query.options(joinedload(Streamer.user))
        .filter_by(is_active=True)
        .all()
    )
    eligible = []
    for streamer in streamers:
        user = streamer.user
        if user is None or not user.twitch_id:
            continue
        if str(user.twitch_id).startswith("dev_"):
            continue
        eligible.append((str(user.twitch_id), streamer))

    if not eligible:
        return {"checked": 0, "live": 0, "offline": 0}

    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    app_token = get_app_access_token()
    live_streams = {}

    for i in range(0, len(eligible), 100):
        batch = eligible[i : i + 100]
        base_params = [("first", 100)] + [("user_id", twitch_id) for twitch_id, _ in batch]
        cursor = None
        for _page in range(10):
            params = list(base_params)
            if cursor:
                params.append(("after", cursor))
            resp = http_request(
                "GET",
                TWITCH_HELIX_STREAMS_URL,
                requests_mod=_requests_mod(),
                headers={
                    "Client-Id": client_id,
                    "Authorization": f"Bearer {app_token}",
                },
                params=params,
                timeout=10,
            )
            if resp.status_code == 401:
                app_token = get_app_access_token(force_refresh=True)
                resp = http_request(
                    "GET",
                    TWITCH_HELIX_STREAMS_URL,
                    requests_mod=_requests_mod(),
                    headers={
                        "Client-Id": client_id,
                        "Authorization": f"Bearer {app_token}",
                    },
                    params=params,
                    timeout=10,
                )
            if resp.status_code == 429:
                logger.warning("Twitch Helix /streams rate-limited (429); aborting live status sync cycle")
                return {"checked": 0, "live": 0, "offline": 0, "rate_limited": True}
            resp.raise_for_status()
            body = resp.json() or {}
            for item in body.get("data", []):
                uid = str(item.get("user_id") or "")
                if uid:
                    live_streams[uid] = item
            pagination = body.get("pagination")
            cursor = pagination.get("cursor") if isinstance(pagination, dict) else None
            if not cursor:
                break

    now = utcnow()
    live_count = 0
    offline_count = 0
    for twitch_id, streamer in eligible:
        stream_info = live_streams.get(twitch_id)
        if stream_info is not None and stream_info.get("type", "live") == "live":
            streamer.is_live = True
            streamer.stream_title = (stream_info.get("title") or "")[:255] or None
            live_count += 1
        else:
            streamer.is_live = False
            streamer.stream_title = None
            offline_count += 1
        streamer.last_status_check = now

    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return {"checked": len(eligible), "live": live_count, "offline": offline_count}


def sync_streamer_twitch_media(streamer):
    """Fetches current profile_image_url and offline_image_url from Twitch Helix /users."""
    user = streamer.user if streamer else None
    if user is None or not user.twitch_id or str(user.twitch_id).startswith("dev_"):
        raise TwitchError("Канал не привязан к реальному аккаунту Twitch")

    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    app_token = get_app_access_token()
    params = [("id", str(user.twitch_id))]
    resp = http_request(
        "GET",
        TWITCH_HELIX_USERS_URL,
        requests_mod=_requests_mod(),
        headers={
            "Client-Id": client_id,
            "Authorization": f"Bearer {app_token}",
        },
        params=params,
        timeout=10,
    )
    if resp.status_code == 401:
        app_token = get_app_access_token(force_refresh=True)
        resp = http_request(
            "GET",
            TWITCH_HELIX_USERS_URL,
            requests_mod=_requests_mod(),
            headers={
                "Client-Id": client_id,
                "Authorization": f"Bearer {app_token}",
            },
            params=params,
            timeout=10,
        )
    if resp.status_code == 429:
        raise TwitchError("Twitch API временно ограничил запросы (429). Попробуйте позже.")
    resp.raise_for_status()

    items = (resp.json() or {}).get("data") or []
    if not items:
        raise TwitchError("Профиль пользователя на Twitch не найден")
    twitch_user = items[0]

    profile_image_url = (twitch_user.get("profile_image_url") or "").strip()[:500]
    offline_image_url = (twitch_user.get("offline_image_url") or "").strip()[:500]
    display_name = (twitch_user.get("display_name") or "").strip()[:100]

    files_to_remove = []
    if profile_image_url:
        user.avatar_url = profile_image_url
        if streamer.custom_avatar_url:
            files_to_remove.append(streamer.custom_avatar_url)
            streamer.custom_avatar_url = None
    if offline_image_url:
        if streamer.banner_url and streamer.banner_url != offline_image_url:
            files_to_remove.append(streamer.banner_url)
        streamer.banner_url = offline_image_url
    if display_name:
        user.display_name = display_name

    db.session.add(
        AuditLog(
            actor_id=user.id,
            streamer_id=streamer.id,
            action="streamer_twitch_media_synced",
            details_json={
                "avatar_updated": bool(profile_image_url),
                "banner_updated": bool(offline_image_url),
            },
        )
    )
    try:
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise

    for old_path in files_to_remove:
        remove_uploaded_image(old_path)

    return {
        "avatar_updated": bool(profile_image_url),
        "banner_updated": bool(offline_image_url),
    }
