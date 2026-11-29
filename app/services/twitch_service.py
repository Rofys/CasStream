import hashlib
import hmac
import json
from datetime import datetime, timedelta, timezone

import requests
from flask import current_app
from sqlalchemy.exc import IntegrityError

from app import db
from app.models import AuditLog, Streamer, TwitchEventLog, TwitchRewardMapping, User
from app.services.alert_service import emit_stream_alert
from app.services.economy_service import change_balance, get_or_create_wallet
from app.utils.crypto import TokenCryptoError, decrypt_token, encrypt_token

TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
TWITCH_HELIX_STREAMS_URL = "https://api.twitch.tv/helix/streams"
TWITCH_HELIX_REWARDS_URL = "https://api.twitch.tv/helix/channel_points/custom_rewards"
TWITCH_HELIX_EVENTSUB_URL = "https://api.twitch.tv/helix/eventsub/subscriptions"


class TwitchError(ValueError):
    """Domain error for Twitch integration."""


class TwitchAuthError(TwitchError):
    """Raised when Twitch OAuth configuration or token exchange fails."""


class TwitchSignatureError(PermissionError):
    """Raised when an EventSub webhook signature is missing or invalid."""


def _utcnow():
    return datetime.now(timezone.utc)


def _ensure_utc(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _get_header(headers, name):
    if hasattr(headers, "get"):
        val = headers.get(name)
        if val is not None:
            return val
    target = name.lower()
    for k, v in dict(headers).items():
        if str(k).lower() == target:
            return v
    return None


def _parse_twitch_timestamp(ts_str):
    if not ts_str or not isinstance(ts_str, str):
        return None
    normalized = ts_str.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return _ensure_utc(dt)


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
        streamer.token_expires_at = _utcnow() + timedelta(seconds=max(0, seconds))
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


def refresh_streamer_token(streamer):
    if streamer is None or not streamer.twitch_refresh_token_enc:
        raise TwitchAuthError("Refresh-токен стримера отсутствует")

    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    client_secret = current_app.config.get("TWITCH_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        raise TwitchAuthError("Twitch Client ID/Secret не настроены")

    try:
        _, refresh_token = get_streamer_tokens(streamer)
    except TokenCryptoError as exc:
        raise TwitchAuthError(str(exc)) from exc

    resp = requests.post(
        TWITCH_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
        },
        timeout=10,
    )
    resp.raise_for_status()
    data = resp.json()
    new_access = data.get("access_token")
    if not new_access:
        raise TwitchAuthError("Twitch не вернул новый access_token")

    save_streamer_tokens(
        streamer,
        access_token=new_access,
        refresh_token=data.get("refresh_token") or refresh_token,
        expires_in=data.get("expires_in"),
        commit=True,
    )
    return True


def refresh_expiring_tokens(leeway_seconds=300):
    now = _utcnow()
    cutoff = now + timedelta(seconds=leeway_seconds)
    streamers = Streamer.query.filter(
        Streamer.is_active.is_(True),
        Streamer.twitch_refresh_token_enc.isnot(None),
    ).all()

    checked = 0
    refreshed = 0
    failed = 0
    for streamer in streamers:
        expires_at = _ensure_utc(streamer.token_expires_at)
        if expires_at is not None and expires_at > cutoff:
            continue
        checked += 1
        try:
            refresh_streamer_token(streamer)
            refreshed += 1
        except Exception:
            db.session.rollback()
            failed += 1

    return {"checked": checked, "refreshed": refreshed, "failed": failed}


def get_app_access_token():
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    client_secret = current_app.config.get("TWITCH_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        raise TwitchAuthError("Twitch Client ID/Secret не настроены")

    resp = requests.post(
        TWITCH_TOKEN_URL,
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "grant_type": "client_credentials",
        },
        timeout=10,
    )
    resp.raise_for_status()
    token = resp.json().get("access_token")
    if not token:
        raise TwitchAuthError("Не удалось получить app access token Twitch")
    return token


def sync_streamers_live_status():
    streamers = Streamer.query.filter_by(is_active=True).all()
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
        params = [("user_id", twitch_id) for twitch_id, _ in batch]
        resp = requests.get(
            TWITCH_HELIX_STREAMS_URL,
            headers={
                "Client-Id": client_id,
                "Authorization": f"Bearer {app_token}",
            },
            params=params,
            timeout=10,
        )
        resp.raise_for_status()
        for item in resp.json().get("data", []):
            uid = str(item.get("user_id") or "")
            if uid:
                live_streams[uid] = item

    now = _utcnow()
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

    db.session.commit()
    return {"checked": len(eligible), "live": live_count, "offline": offline_count}


def fetch_channel_custom_rewards(streamer):
    if streamer is None or streamer.user is None or not streamer.user.twitch_id:
        raise TwitchError("К аккаунту не привязан Twitch ID")
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    access_token, _ = get_streamer_tokens(streamer)
    if not access_token:
        raise TwitchAuthError("Twitch-канал не авторизован")

    def _request(token):
        return requests.get(
            TWITCH_HELIX_REWARDS_URL,
            headers={
                "Client-Id": client_id,
                "Authorization": f"Bearer {token}",
            },
            params={"broadcaster_id": streamer.user.twitch_id},
            timeout=10,
        )

    resp = _request(access_token)
    if resp.status_code == 401 and streamer.twitch_refresh_token_enc:
        refresh_streamer_token(streamer)
        access_token, _ = get_streamer_tokens(streamer)
        resp = _request(access_token)
    resp.raise_for_status()
    return resp.json().get("data", [])


def create_eventsub_subscription(streamer, callback_url=None, secret=None):
    """Registers EventSub webhook subscription for channel point redemptions."""
    if streamer is None or streamer.user is None or not streamer.user.twitch_id:
        raise TwitchError("К аккаунту не привязан Twitch ID")
    broadcaster_id = str(streamer.user.twitch_id)
    if broadcaster_id.startswith("dev_"):
        raise TwitchError("Нельзя подписаться на EventSub для dev-аккаунта")

    cb_url = (callback_url or current_app.config.get("TWITCH_EVENTSUB_CALLBACK_URL") or "").strip()
    if not cb_url or not cb_url.startswith(("https://", "http://")):
        raise TwitchError("TWITCH_EVENTSUB_CALLBACK_URL не настроен")

    eventsub_secret = (secret or current_app.config.get("TWITCH_EVENTSUB_SECRET") or "").strip()
    if not eventsub_secret:
        raise TwitchError("TWITCH_EVENTSUB_SECRET не настроен")

    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    app_token = get_app_access_token()

    resp = requests.post(
        TWITCH_HELIX_EVENTSUB_URL,
        headers={
            "Client-Id": client_id,
            "Authorization": f"Bearer {app_token}",
            "Content-Type": "application/json",
        },
        json={
            "type": "channel.channel_points_custom_reward_redemption.add",
            "version": "1",
            "condition": {"broadcaster_user_id": broadcaster_id},
            "transport": {
                "method": "webhook",
                "callback": cb_url,
                "secret": eventsub_secret,
            },
        },
        timeout=10,
    )
    if resp.status_code == 409:
        return {"status": "already_exists", "subscription": None}
    resp.raise_for_status()

    items = resp.json().get("data", [])
    sub = items[0] if items else None
    db.session.add(
        AuditLog(
            actor_id=streamer.user_id,
            streamer_id=streamer.id,
            action="twitch_eventsub_subscribed",
            details_json={
                "broadcaster_user_id": broadcaster_id,
                "subscription_id": sub.get("id") if sub else None,
                "status": sub.get("status") if sub else None,
            },
        )
    )
    db.session.commit()
    return {"status": "created", "subscription": sub}


def list_eventsub_subscriptions(broadcaster_user_id=None):
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    app_token = get_app_access_token()
    params = {}
    if broadcaster_user_id:
        params["user_id"] = str(broadcaster_user_id)
    resp = requests.get(
        TWITCH_HELIX_EVENTSUB_URL,
        headers={
            "Client-Id": client_id,
            "Authorization": f"Bearer {app_token}",
        },
        params=params,
        timeout=10,
    )
    resp.raise_for_status()
    return resp.json().get("data", [])


def list_reward_mappings(streamer_id):
    return (
        TwitchRewardMapping.query.filter_by(streamer_id=streamer_id)
        .order_by(TwitchRewardMapping.id.desc())
        .all()
    )


def upsert_reward_mapping(streamer, twitch_reward_id, currency_amount, reward_title=None, actor_user=None):
    if streamer is None:
        raise TwitchError("Стример не найден")
    reward_id = (twitch_reward_id or "").strip()
    if not reward_id:
        raise TwitchError("ID награды Twitch обязателен")
    try:
        amount = int(currency_amount)
    except (TypeError, ValueError):
        raise TwitchError("Количество валюты должно быть целым числом")
    if amount <= 0:
        raise TwitchError("Количество валюты должно быть больше 0")

    title_clean = (reward_title or "").strip() or None
    mapping = TwitchRewardMapping.query.filter_by(
        streamer_id=streamer.id,
        twitch_reward_id=reward_id,
    ).first()

    if mapping is None:
        mapping = TwitchRewardMapping(
            streamer_id=streamer.id,
            twitch_reward_id=reward_id,
            reward_title=title_clean,
            currency_amount=amount,
            is_active=True,
        )
        db.session.add(mapping)
    else:
        mapping.currency_amount = amount
        if title_clean is not None:
            mapping.reward_title = title_clean
        mapping.is_active = True

    db.session.add(
        AuditLog(
            actor_id=actor_user.id if actor_user else streamer.user_id,
            streamer_id=streamer.id,
            action="twitch_reward_mapping_saved",
            details_json={
                "twitch_reward_id": reward_id,
                "reward_title": mapping.reward_title,
                "currency_amount": amount,
            },
        )
    )
    db.session.commit()
    return mapping


def toggle_reward_mapping(streamer, mapping_id, actor_user=None):
    if streamer is None:
        raise TwitchError("Стример не найден")
    mapping = db.session.get(TwitchRewardMapping, mapping_id)
    if mapping is None or mapping.streamer_id != streamer.id:
        raise TwitchError("Привязка награды не найдена")
    mapping.is_active = not mapping.is_active
    db.session.add(
        AuditLog(
            actor_id=actor_user.id if actor_user else streamer.user_id,
            streamer_id=streamer.id,
            action="twitch_reward_mapping_toggled",
            details_json={"mapping_id": mapping.id, "is_active": mapping.is_active},
        )
    )
    db.session.commit()
    return mapping


def delete_reward_mapping(streamer, mapping_id, actor_user=None):
    if streamer is None:
        raise TwitchError("Стример не найден")
    mapping = db.session.get(TwitchRewardMapping, mapping_id)
    if mapping is None or mapping.streamer_id != streamer.id:
        raise TwitchError("Привязка награды не найдена")
    reward_id = mapping.twitch_reward_id
    db.session.delete(mapping)
    db.session.add(
        AuditLog(
            actor_id=actor_user.id if actor_user else streamer.user_id,
            streamer_id=streamer.id,
            action="twitch_reward_mapping_deleted",
            details_json={"mapping_id": mapping_id, "twitch_reward_id": reward_id},
        )
    )
    db.session.commit()
    return True


def verify_eventsub_signature(headers, raw_body, secret=None, max_age_seconds=600):
    eventsub_secret = (
        secret
        if secret is not None
        else current_app.config.get("TWITCH_EVENTSUB_SECRET", "")
    )
    if not eventsub_secret:
        return False

    message_id = _get_header(headers, "Twitch-Eventsub-Message-Id")
    timestamp = _get_header(headers, "Twitch-Eventsub-Message-Timestamp")
    signature = _get_header(headers, "Twitch-Eventsub-Message-Signature")

    if not message_id or not timestamp or not signature:
        return False
    if not signature.lower().startswith("sha256="):
        return False

    parsed_ts = _parse_twitch_timestamp(timestamp)
    if parsed_ts is None:
        return False
    if max_age_seconds is not None:
        age = abs((_utcnow() - parsed_ts).total_seconds())
        if age > max_age_seconds:
            return False

    body_bytes = raw_body if isinstance(raw_body, (bytes, bytearray)) else str(raw_body).encode("utf-8")
    hmac_message = message_id.encode("utf-8") + timestamp.encode("utf-8") + bytes(body_bytes)
    expected = "sha256=" + hmac.new(
        eventsub_secret.encode("utf-8"),
        hmac_message,
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(expected, signature.lower())


def _find_or_create_twitch_viewer(twitch_user_id, user_login, user_name):
    viewer = User.query.filter_by(twitch_id=str(twitch_user_id)).first()
    if viewer is None:
        login = (user_login or f"twitch_{twitch_user_id}").strip()
        viewer = User(
            twitch_id=str(twitch_user_id),
            username=login,
            display_name=(user_name or login).strip(),
            global_role="user",
        )
        db.session.add(viewer)
        db.session.commit()
    return viewer


def process_eventsub_message(headers, raw_body):
    if not verify_eventsub_signature(headers, raw_body):
        raise TwitchSignatureError("Недействительная подпись Twitch EventSub")

    message_id = _get_header(headers, "Twitch-Eventsub-Message-Id")
    message_type = (_get_header(headers, "Twitch-Eventsub-Message-Type") or "").strip()

    try:
        body_text = raw_body.decode("utf-8") if isinstance(raw_body, (bytes, bytearray)) else raw_body
        payload = json.loads(body_text or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TwitchError("Некорректный JSON от Twitch EventSub") from exc

    if message_type == "webhook_callback_verification":
        challenge = payload.get("challenge")
        if not challenge:
            raise TwitchError("Отсутствует challenge в запросе верификации")
        return {"type": "verification", "challenge": challenge}

    subscription = payload.get("subscription") or {}
    sub_type = subscription.get("type") or "unknown"

    if message_type == "revocation":
        existing = TwitchEventLog.query.filter_by(message_id=message_id).first()
        if existing is None:
            db.session.add(
                TwitchEventLog(
                    message_id=message_id,
                    event_type=sub_type,
                    status="revoked",
                    payload_json=payload,
                )
            )
            db.session.add(
                AuditLog(
                    action="twitch_eventsub_revoked",
                    details_json={
                        "message_id": message_id,
                        "subscription_type": sub_type,
                        "status": subscription.get("status"),
                    },
                )
            )
            db.session.commit()
        return {"type": "revocation", "status": "revoked"}

    if message_type != "notification":
        raise TwitchError(f"Неподдерживаемый тип сообщения EventSub: {message_type}")

    if TwitchEventLog.query.filter_by(message_id=message_id).first() is not None:
        return {"type": "notification", "status": "duplicate"}

    if sub_type != "channel.channel_points_custom_reward_redemption.add":
        db.session.add(
            TwitchEventLog(
                message_id=message_id,
                event_type=sub_type,
                status="ignored",
                payload_json=payload,
            )
        )
        db.session.commit()
        return {"type": "notification", "status": "ignored"}

    event = payload.get("event") or {}
    broadcaster_id = str(event.get("broadcaster_user_id") or "").strip()
    viewer_twitch_id = str(event.get("user_id") or "").strip()
    reward_data = event.get("reward") or {}
    reward_id = str(reward_data.get("id") or "").strip()
    reward_title = reward_data.get("title") or ""
    redemption_id = event.get("id")

    streamer_user = User.query.filter_by(twitch_id=broadcaster_id).first() if broadcaster_id else None
    streamer = (
        Streamer.query.filter_by(user_id=streamer_user.id, is_active=True).first()
        if streamer_user is not None
        else None
    )
    mapping = (
        TwitchRewardMapping.query.filter_by(
            streamer_id=streamer.id,
            twitch_reward_id=reward_id,
            is_active=True,
        ).first()
        if streamer is not None and reward_id
        else None
    )

    if streamer is None or mapping is None or not viewer_twitch_id:
        db.session.add(
            TwitchEventLog(
                message_id=message_id,
                event_type=sub_type,
                streamer_id=streamer.id if streamer else None,
                status="ignored",
                payload_json=payload,
            )
        )
        db.session.commit()
        return {"type": "notification", "status": "ignored"}

    viewer = _find_or_create_twitch_viewer(
        viewer_twitch_id,
        event.get("user_login"),
        event.get("user_name"),
    )
    if viewer.is_banned:
        db.session.add(
            TwitchEventLog(
                message_id=message_id,
                event_type=sub_type,
                streamer_id=streamer.id,
                status="ignored",
                payload_json=payload,
            )
        )
        db.session.commit()
        return {"type": "notification", "status": "ignored"}

    # Ensure wallet exists before flushing TwitchEventLog so change_balance commits both atomically.
    get_or_create_wallet(viewer.id, streamer.id)

    event_log = TwitchEventLog(
        message_id=message_id,
        event_type=sub_type,
        streamer_id=streamer.id,
        status="processed",
        payload_json=payload,
    )
    db.session.add(event_log)
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        return {"type": "notification", "status": "duplicate"}

    reason_title = mapping.reward_title or reward_title or reward_id
    wallet, _ = change_balance(
        user_id=viewer.id,
        streamer_id=streamer.id,
        amount=mapping.currency_amount,
        tx_type="twitch_redeem",
        actor_id=viewer.id,
        reason=f"Twitch: {reason_title}",
        metadata={
            "eventsub_message_id": message_id,
            "redemption_id": redemption_id,
            "twitch_reward_id": reward_id,
            "reward_title": reason_title,
        },
        commit=False,
    )

    emit_stream_alert(
        streamer_id=streamer.id,
        alert_type="twitch_redeem",
        title=f"{reason_title} (+{mapping.currency_amount})",
        subtitle="Баллы канала Twitch",
        rarity="rare",
        amount=mapping.currency_amount,
        actor_name=viewer.display_name or viewer.username,
        commit=False,
    )

    db.session.add(
        AuditLog(
            actor_id=viewer.id,
            streamer_id=streamer.id,
            action="twitch_reward_redeemed",
            details_json={
                "message_id": message_id,
                "redemption_id": redemption_id,
                "twitch_reward_id": reward_id,
                "amount": mapping.currency_amount,
                "viewer_id": viewer.id,
            },
        )
    )
    db.session.commit()

    return {
        "type": "notification",
        "status": "processed",
        "streamer_id": streamer.id,
        "viewer_id": viewer.id,
        "amount": mapping.currency_amount,
        "balance": wallet.balance,
    }
