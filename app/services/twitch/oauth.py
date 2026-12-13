import logging
import threading
from datetime import timedelta

from flask import current_app

from app import db
from app.models import Streamer
from app.services.twitch.exceptions import TwitchAuthError, TwitchError, TWITCH_TOKEN_URL
from app.services.twitch.http import http_request
from app.utils.crypto import TokenCryptoError, decrypt_token, encrypt_token
from app.utils.time import ensure_utc, utcnow

logger = logging.getLogger(__name__)
_APP_TOKEN_LOCK = threading.Lock()


def _requests_mod():
    from app.services import twitch_service

    return twitch_service.requests


def save_streamer_tokens(streamer, access_token, refresh_token=None, expires_in=None, commit=True):
    if streamer is None:
        raise TwitchError("Стример не найден")
    if access_token:
        streamer.twitch_access_token_enc = encrypt_token(access_token)
    if refresh_token:
        streamer.twitch_refresh_token_enc = encrypt_token(refresh_token)
    if expires_in is not None:
        try:
            seconds = int(expires_in)
        except (TypeError, ValueError):
            seconds = 0
        streamer.token_expires_at = utcnow() + timedelta(seconds=max(0, seconds))
    if commit:
        db.session.commit()
    return streamer


def get_streamer_tokens(streamer):
    if streamer is None:
        return None, None
    access_token = (
        decrypt_token(streamer.twitch_access_token_enc)
        if streamer.twitch_access_token_enc
        else None
    )
    refresh_token = (
        decrypt_token(streamer.twitch_refresh_token_enc)
        if streamer.twitch_refresh_token_enc
        else None
    )
    return access_token, refresh_token


def refresh_streamer_token(
    streamer,
    commit=True,
    skip_if_fresh_seconds=None,
    expected_access_token_enc=None,
    timeout=10,
):
    """Refreshes a streamer's OAuth token under a row-level lock to prevent concurrent refresh-token races."""
    if streamer is None or not streamer.twitch_refresh_token_enc:
        raise TwitchAuthError("Refresh-токен стримера отсутствует")

    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    client_secret = current_app.config.get("TWITCH_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        raise TwitchAuthError("Twitch Client ID/Secret не настроены")

    try:
        # Lock the streamer row to serialize concurrent token refreshes across worker and web processes.
        locked = (
            Streamer.query.filter_by(id=streamer.id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if locked is None or not locked.twitch_refresh_token_enc:
            raise TwitchAuthError("Refresh-токен стримера отсутствует")

        if (
            expected_access_token_enc is not None
            and locked.twitch_access_token_enc
            and locked.twitch_access_token_enc != expected_access_token_enc
        ):
            # Another concurrent worker already refreshed the access token while we waited for the lock.
            if commit:
                db.session.commit()
            return True

        if skip_if_fresh_seconds is not None and locked.token_expires_at is not None:
            if ensure_utc(locked.token_expires_at) > utcnow() + timedelta(seconds=int(skip_if_fresh_seconds)):
                if commit:
                    db.session.commit()
                return True

        try:
            _, refresh_token = get_streamer_tokens(locked)
        except TokenCryptoError as exc:
            raise TwitchAuthError(str(exc)) from exc

        resp = http_request(
            "POST",
            TWITCH_TOKEN_URL,
            requests_mod=_requests_mod(),
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "grant_type": "refresh_token",
                "refresh_token": refresh_token,
            },
            timeout=timeout,
        )
        resp.raise_for_status()
        data = resp.json()
        new_access = data.get("access_token")
        if not new_access:
            raise TwitchAuthError("Twitch не вернул новый access_token")

        save_streamer_tokens(
            locked,
            access_token=new_access,
            refresh_token=data.get("refresh_token") or refresh_token,
            expires_in=data.get("expires_in"),
            commit=commit,
        )
        return True
    except Exception:
        if commit:
            db.session.rollback()
        raise


def refresh_expiring_tokens(leeway_seconds=300):
    now = utcnow()
    cutoff = now + timedelta(seconds=leeway_seconds)
    rows = (
        db.session.query(Streamer.id, Streamer.token_expires_at)
        .filter(
            Streamer.is_active.is_(True),
            Streamer.twitch_refresh_token_enc.isnot(None),
        )
        .all()
    )
    due_ids = [
        sid
        for sid, exp in rows
        if exp is None or ensure_utc(exp) <= cutoff
    ]

    checked = 0
    refreshed = 0
    failed = 0
    for sid in due_ids:
        streamer = db.session.get(Streamer, sid)
        if streamer is None or not streamer.is_active or not streamer.twitch_refresh_token_enc:
            continue
        checked += 1
        try:
            refresh_streamer_token(streamer, skip_if_fresh_seconds=leeway_seconds)
            refreshed += 1
        except Exception:
            db.session.rollback()
            failed += 1

    return {"checked": checked, "refreshed": refreshed, "failed": failed}


def clear_app_access_token_cache():
    with _APP_TOKEN_LOCK:
        cache = current_app.extensions.get("twitch_app_token_cache")
        if isinstance(cache, dict):
            cache.clear()


def get_app_access_token(force_refresh=False, timeout=10):
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    client_secret = current_app.config.get("TWITCH_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        raise TwitchAuthError("Twitch Client ID/Secret не настроены")

    cache_key = (client_id, client_secret)
    now = utcnow()
    with _APP_TOKEN_LOCK:
        cache = current_app.extensions.setdefault("twitch_app_token_cache", {})
        if not force_refresh:
            entry = cache.get(cache_key)
            if entry and entry["expires_at"] > now:
                return entry["token"]

    resp = http_request(
        "POST",
        TWITCH_TOKEN_URL,
        requests_mod=_requests_mod(),
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "client_credentials",
        },
        timeout=timeout,
    )
    resp.raise_for_status()
    payload = resp.json()
    token = payload.get("access_token")
    if not token:
        raise TwitchAuthError("Не удалось получить app access token Twitch")

    try:
        expires_in = int(payload.get("expires_in", 3600))
    except (TypeError, ValueError):
        expires_in = 3600
    ttl = max(60, expires_in - 60)
    with _APP_TOKEN_LOCK:
        cache = current_app.extensions.setdefault("twitch_app_token_cache", {})
        cache[cache_key] = {
            "token": token,
            "expires_at": utcnow() + timedelta(seconds=ttl),
        }
    return token


def twitch_streamer_request(streamer, method, url, *, timeout=10, **kwargs):
    """Executes an authenticated Twitch Helix request on behalf of a streamer with 401 refresh retry."""
    if streamer is None or streamer.user is None or not streamer.user.twitch_id:
        raise TwitchError("К аккаунту не привязан Twitch ID")
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    access_token, _ = get_streamer_tokens(streamer)
    if not access_token:
        raise TwitchAuthError("Twitch-канал не авторизован")

    extra_headers = dict(kwargs.pop("headers", {}) or {})

    def _send(token):
        headers = {
            "Client-Id": client_id,
            "Authorization": f"Bearer {token}",
            **extra_headers,
        }
        return http_request(
            method,
            url,
            requests_mod=_requests_mod(),
            headers=headers,
            timeout=timeout,
            **kwargs,
        )

    used_access_enc = streamer.twitch_access_token_enc
    resp = _send(access_token)
    if resp.status_code == 401 and streamer.twitch_refresh_token_enc:
        refresh_streamer_token(
            streamer,
            expected_access_token_enc=used_access_enc,
            timeout=timeout,
        )
        access_token, _ = get_streamer_tokens(streamer)
        resp = _send(access_token)
    return resp
