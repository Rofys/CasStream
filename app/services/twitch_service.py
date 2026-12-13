import hashlib
import hmac
import json
import logging
import threading
from datetime import datetime, timedelta, timezone

import requests
from flask import current_app
from sqlalchemy.exc import IntegrityError

from app import db
from app.models import AuditLog, Streamer, TwitchEventLog, TwitchRewardMapping, User
from app.services.alert_service import emit_stream_alert
from app.services.economy_service import change_balance, get_or_create_wallet
from app.utils.crypto import TokenCryptoError, decrypt_token, encrypt_token

logger = logging.getLogger(__name__)
_APP_TOKEN_LOCK = threading.Lock()

TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
TWITCH_HELIX_STREAMS_URL = "https://api.twitch.tv/helix/streams"
TWITCH_HELIX_REWARDS_URL = "https://api.twitch.tv/helix/channel_points/custom_rewards"
TWITCH_HELIX_REDEMPTIONS_URL = "https://api.twitch.tv/helix/channel_points/custom_rewards/redemptions"
TWITCH_HELIX_EVENTSUB_URL = "https://api.twitch.tv/helix/eventsub/subscriptions"

DEFAULT_TOPUP_REWARDS = [
    {
        "key": "small",
        "title": "Пополнение баланса +100",
        "cost": 100,
        "currency_amount": 100,
        "prompt": "Начисление 100 валюты канала в CasStream (нужен вход на платформу через Twitch).",
    },
    {
        "key": "medium",
        "title": "Пополнение баланса +500",
        "cost": 500,
        "currency_amount": 500,
        "prompt": "Начисление 500 валюты канала в CasStream (нужен вход на платформу через Twitch).",
    },
    {
        "key": "large",
        "title": "Пополнение баланса +1000",
        "cost": 1000,
        "currency_amount": 1000,
        "prompt": "Начисление 1000 валюты канала в CasStream (нужен вход на платформу через Twitch).",
    },
]


class TwitchError(ValueError):
    """Domain error for Twitch integration."""


class TwitchRewardExistsError(TwitchError):
    """Raised when a custom reward with the same title already exists on the channel."""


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


def clear_app_access_token_cache():
    with _APP_TOKEN_LOCK:
        cache = current_app.extensions.get("twitch_app_token_cache")
        if isinstance(cache, dict):
            cache.clear()


def get_app_access_token(force_refresh=False):
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    client_secret = current_app.config.get("TWITCH_CLIENT_SECRET", "")
    if not client_id or not client_secret:
        raise TwitchAuthError("Twitch Client ID/Secret не настроены")

    cache_key = (client_id, client_secret)
    now = _utcnow()
    with _APP_TOKEN_LOCK:
        cache = current_app.extensions.setdefault("twitch_app_token_cache", {})
        if not force_refresh:
            entry = cache.get(cache_key)
            if entry and entry["expires_at"] > now:
                return entry["token"]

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
            "expires_at": _utcnow() + timedelta(seconds=ttl),
        }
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
        if resp.status_code == 401:
            app_token = get_app_access_token(force_refresh=True)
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


def _twitch_streamer_request(streamer, method, url, **kwargs):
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
        req_fn = getattr(requests, method.lower())
        return req_fn(url, headers=headers, timeout=10, **kwargs)

    resp = _send(access_token)
    if resp.status_code == 401 and streamer.twitch_refresh_token_enc:
        refresh_streamer_token(streamer)
        access_token, _ = get_streamer_tokens(streamer)
        resp = _send(access_token)
    return resp


def fetch_channel_custom_rewards(streamer):
    resp = _twitch_streamer_request(
        streamer,
        "GET",
        TWITCH_HELIX_REWARDS_URL,
        params={"broadcaster_id": streamer.user.twitch_id},
    )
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


def upsert_reward_mapping(
    streamer,
    twitch_reward_id,
    currency_amount,
    reward_title=None,
    actor_user=None,
    twitch_cost=None,
    managed_by_app=None,
):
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

    cost_clean = None
    if twitch_cost is not None and str(twitch_cost).strip() != "":
        try:
            cost_clean = int(twitch_cost)
        except (TypeError, ValueError):
            raise TwitchError("Стоимость в баллах Twitch должна быть целым числом")
        if cost_clean < 1 or cost_clean > 1_000_000_000:
            raise TwitchError("Стоимость в баллах Twitch должна быть от 1 до 1 000 000 000")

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
            twitch_cost=cost_clean,
            managed_by_app=bool(managed_by_app) if managed_by_app is not None else False,
            is_active=True,
        )
        db.session.add(mapping)
    else:
        mapping.currency_amount = amount
        if title_clean is not None:
            mapping.reward_title = title_clean
        if cost_clean is not None:
            mapping.twitch_cost = cost_clean
        if managed_by_app is not None:
            mapping.managed_by_app = bool(managed_by_app)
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
                "twitch_cost": mapping.twitch_cost,
            },
        )
    )
    db.session.commit()
    return mapping


def _find_duplicate_reward(streamer, title, existing_twitch_rewards=None, exclude_mapping_id=None):
    title_norm = (title or "").strip().lower()
    if not title_norm:
        return None
    for mapping in list_reward_mappings(streamer.id):
        if exclude_mapping_id is not None and mapping.id == exclude_mapping_id:
            continue
        if (mapping.reward_title or "").strip().lower() == title_norm:
            return {"source": "mapping", "title": mapping.reward_title, "id": mapping.twitch_reward_id}
    if existing_twitch_rewards is not None:
        for reward in existing_twitch_rewards:
            if (reward.get("title") or "").strip().lower() == title_norm:
                return {"source": "twitch", "title": reward.get("title"), "id": reward.get("id")}
    return None


def create_channel_custom_reward(
    streamer,
    title,
    cost,
    currency_amount=None,
    prompt=None,
    is_enabled=True,
    background_color=None,
    actor_user=None,
    existing_rewards=None,
):
    """Creates a Twitch Channel Points custom reward and links it in TwitchRewardMapping."""
    if streamer is None or streamer.user is None or not streamer.user.twitch_id:
        raise TwitchError("К аккаунту не привязан Twitch ID")
    if str(streamer.user.twitch_id).startswith("dev_"):
        raise TwitchError("Нельзя создавать награды Twitch для dev-аккаунта")

    title_clean = (title or "").strip()
    if not title_clean:
        raise TwitchError("Название награды обязательно")
    if len(title_clean) > 45:
        raise TwitchError("Название награды Twitch не должно превышать 45 символов")

    try:
        cost_val = int(cost)
    except (TypeError, ValueError):
        raise TwitchError("Стоимость в баллах Twitch должна быть целым числом")
    if cost_val < 1 or cost_val > 1_000_000_000:
        raise TwitchError("Стоимость в баллах Twitch должна быть от 1 до 1 000 000 000")

    if currency_amount is None or str(currency_amount).strip() == "":
        amount_val = cost_val
    else:
        try:
            amount_val = int(currency_amount)
        except (TypeError, ValueError):
            raise TwitchError("Номинал валюты должен быть целым числом")
    if amount_val <= 0:
        raise TwitchError("Номинал валюты должен быть больше 0")

    if existing_rewards is None:
        existing_rewards = fetch_channel_custom_rewards(streamer)

    dup = _find_duplicate_reward(streamer, title_clean, existing_twitch_rewards=existing_rewards)
    if dup is not None:
        raise TwitchRewardExistsError(f"Награда «{title_clean}» уже добавлена на канале")

    payload = {
        "title": title_clean,
        "cost": cost_val,
        "is_enabled": bool(is_enabled),
        "should_redemptions_skip_request_queue": False,
    }
    if prompt and str(prompt).strip():
        payload["prompt"] = str(prompt).strip()[:200]
    if background_color and str(background_color).strip():
        payload["background_color"] = str(background_color).strip()

    resp = _twitch_streamer_request(
        streamer,
        "POST",
        TWITCH_HELIX_REWARDS_URL,
        params={"broadcaster_id": str(streamer.user.twitch_id)},
        json=payload,
    )
    if resp.status_code == 400:
        try:
            err_msg = (resp.json() or {}).get("message") or ""
        except Exception:
            err_msg = ""
        if "CREATE_CUSTOM_REWARD_DUPLICATE_REWARD" in err_msg or "duplicate" in err_msg.lower():
            raise TwitchRewardExistsError(f"Награда «{title_clean}» уже существует на канале Twitch")
        raise TwitchError(err_msg or "Twitch отклонил создание награды")
    resp.raise_for_status()

    items = resp.json().get("data", [])
    if not items or not items[0].get("id"):
        raise TwitchError("Twitch не вернул созданную награду")
    created = items[0]
    if isinstance(existing_rewards, list):
        existing_rewards.append(created)

    reward_id = str(created["id"])
    created_title = created.get("title") or title_clean
    created_cost = int(created.get("cost") or cost_val)

    mapping = TwitchRewardMapping(
        streamer_id=streamer.id,
        twitch_reward_id=reward_id,
        reward_title=created_title,
        currency_amount=amount_val,
        twitch_cost=created_cost,
        managed_by_app=True,
        is_active=bool(created.get("is_enabled", is_enabled)),
    )
    db.session.add(mapping)
    db.session.add(
        AuditLog(
            actor_id=actor_user.id if actor_user else streamer.user_id,
            streamer_id=streamer.id,
            action="twitch_reward_created",
            details_json={
                "twitch_reward_id": reward_id,
                "reward_title": created_title,
                "twitch_cost": created_cost,
                "currency_amount": amount_val,
            },
        )
    )
    db.session.commit()
    return mapping


def ensure_default_topup_rewards(streamer, actor_user=None):
    """Creates the 3 predefined balance top-up rewards on Twitch if not already present on the channel."""
    existing_rewards = fetch_channel_custom_rewards(streamer)
    created = []
    skipped = []
    errors = []

    for preset in DEFAULT_TOPUP_REWARDS:
        title = preset["title"]
        dup = _find_duplicate_reward(streamer, title, existing_twitch_rewards=existing_rewards)
        if dup is not None:
            skipped.append(title)
            continue
        try:
            mapping = create_channel_custom_reward(
                streamer,
                title=title,
                cost=preset["cost"],
                currency_amount=preset["currency_amount"],
                prompt=preset.get("prompt"),
                actor_user=actor_user,
                existing_rewards=existing_rewards,
            )
            created.append(mapping)
        except TwitchRewardExistsError:
            skipped.append(title)
        except Exception as exc:
            db.session.rollback()
            errors.append({"title": title, "error": str(exc)})

    return {"created": created, "skipped": skipped, "errors": errors}


def update_reward_denomination(
    streamer,
    mapping_id,
    currency_amount=None,
    twitch_cost=None,
    reward_title=None,
    actor_user=None,
):
    """Updates reward nominal (Twitch cost and/or CasStream currency payout)."""
    if streamer is None:
        raise TwitchError("Стример не найден")
    mapping = db.session.get(TwitchRewardMapping, mapping_id)
    if mapping is None or mapping.streamer_id != streamer.id:
        raise TwitchError("Привязка награды не найдена")

    new_amount = mapping.currency_amount
    if currency_amount is not None and str(currency_amount).strip() != "":
        try:
            new_amount = int(currency_amount)
        except (TypeError, ValueError):
            raise TwitchError("Номинал валюты должен быть целым числом")
        if new_amount <= 0:
            raise TwitchError("Номинал валюты должен быть больше 0")

    new_cost = mapping.twitch_cost
    cost_changed = False
    if twitch_cost is not None and str(twitch_cost).strip() != "":
        try:
            parsed_cost = int(twitch_cost)
        except (TypeError, ValueError):
            raise TwitchError("Стоимость в баллах Twitch должна быть целым числом")
        if parsed_cost < 1 or parsed_cost > 1_000_000_000:
            raise TwitchError("Стоимость в баллах Twitch должна быть от 1 до 1 000 000 000")
        if parsed_cost != mapping.twitch_cost:
            new_cost = parsed_cost
            cost_changed = True

    new_title = mapping.reward_title
    title_changed = False
    if reward_title is not None and str(reward_title).strip() != "":
        clean_title = str(reward_title).strip()
        if len(clean_title) > 45:
            raise TwitchError("Название награды Twitch не должно превышать 45 символов")
        if clean_title != mapping.reward_title:
            new_title = clean_title
            title_changed = True

    if cost_changed and not mapping.managed_by_app:
        raise TwitchError(
            "Изменение стоимости баллов Twitch доступно только для наград, созданных из кабинета CasStream"
        )

    if mapping.managed_by_app and (cost_changed or title_changed):
        if title_changed:
            existing_rewards = fetch_channel_custom_rewards(streamer)
            dup = _find_duplicate_reward(
                streamer,
                new_title,
                existing_twitch_rewards=existing_rewards,
                exclude_mapping_id=mapping.id,
            )
            if dup is not None:
                raise TwitchRewardExistsError(f"Награда «{new_title}» уже существует на канале")
        patch_body = {}
        if cost_changed:
            patch_body["cost"] = new_cost
        if title_changed:
            patch_body["title"] = new_title
        resp = _twitch_streamer_request(
            streamer,
            "PATCH",
            TWITCH_HELIX_REWARDS_URL,
            params={
                "broadcaster_id": str(streamer.user.twitch_id),
                "id": mapping.twitch_reward_id,
            },
            json=patch_body,
        )
        resp.raise_for_status()

    mapping.currency_amount = new_amount
    mapping.twitch_cost = new_cost
    mapping.reward_title = new_title

    db.session.add(
        AuditLog(
            actor_id=actor_user.id if actor_user else streamer.user_id,
            streamer_id=streamer.id,
            action="twitch_reward_updated",
            details_json={
                "mapping_id": mapping.id,
                "twitch_reward_id": mapping.twitch_reward_id,
                "reward_title": mapping.reward_title,
                "twitch_cost": mapping.twitch_cost,
                "currency_amount": mapping.currency_amount,
            },
        )
    )
    db.session.commit()
    return mapping


def update_redemption_status(streamer, reward_id, redemption_id, status):
    """Updates a Twitch Channel Points redemption status to FULFILLED or CANCELED (refunds points)."""
    if status not in ("FULFILLED", "CANCELED"):
        raise TwitchError("Недопустимый статус заявки Twitch")
    if not reward_id or not redemption_id:
        raise TwitchError("Не указан ID награды или заявки Twitch")
    resp = _twitch_streamer_request(
        streamer,
        "PATCH",
        TWITCH_HELIX_REDEMPTIONS_URL,
        params={
            "id": str(redemption_id),
            "broadcaster_id": str(streamer.user.twitch_id),
            "reward_id": str(reward_id),
        },
        json={"status": status},
    )
    resp.raise_for_status()
    return resp.json().get("data", [])


def _should_sync_twitch_reward(streamer, mapping) -> bool:
    return bool(
        mapping is not None
        and mapping.managed_by_app
        and streamer is not None
        and streamer.twitch_access_token_enc
        and streamer.user is not None
        and streamer.user.twitch_id
        and not str(streamer.user.twitch_id).startswith("dev_")
    )


def toggle_reward_mapping(streamer, mapping_id, actor_user=None):
    if streamer is None:
        raise TwitchError("Стример не найден")
    mapping = db.session.get(TwitchRewardMapping, mapping_id)
    if mapping is None or mapping.streamer_id != streamer.id:
        raise TwitchError("Привязка награды не найдена")

    new_active = not mapping.is_active
    if _should_sync_twitch_reward(streamer, mapping):
        resp = _twitch_streamer_request(
            streamer,
            "PATCH",
            TWITCH_HELIX_REWARDS_URL,
            params={
                "broadcaster_id": str(streamer.user.twitch_id),
                "id": mapping.twitch_reward_id,
            },
            json={"is_enabled": new_active},
        )
        if resp.status_code == 404:
            raise TwitchError("Награда не найдена на Twitch (возможно, удалена на канале)")
        resp.raise_for_status()

    mapping.is_active = new_active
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

    if _should_sync_twitch_reward(streamer, mapping):
        resp = _twitch_streamer_request(
            streamer,
            "DELETE",
            TWITCH_HELIX_REWARDS_URL,
            params={
                "broadcaster_id": str(streamer.user.twitch_id),
                "id": mapping.twitch_reward_id,
            },
        )
        if resp.status_code != 404:
            resp.raise_for_status()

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
            try:
                db.session.flush()
            except IntegrityError:
                db.session.rollback()
                return {"type": "revocation", "status": "revoked"}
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
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return {"type": "notification", "status": "duplicate"}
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
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return {"type": "notification", "status": "duplicate"}
        return {"type": "notification", "status": "ignored"}

    viewer = User.query.filter_by(twitch_id=viewer_twitch_id).first()
    if viewer is None:
        # Claim message_id atomically BEFORE calling Twitch Helix API to prevent concurrent double-refunds.
        event_log = TwitchEventLog(
            message_id=message_id,
            event_type=sub_type,
            streamer_id=streamer.id,
            status="refunding",
            payload_json=payload,
        )
        db.session.add(event_log)
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return {"type": "notification", "status": "duplicate"}

        refunded = False
        refund_error = None
        if redemption_id and streamer.twitch_access_token_enc:
            try:
                update_redemption_status(streamer, reward_id, redemption_id, "CANCELED")
                refunded = True
            except Exception as exc:
                refund_error = str(exc)

        event_log.status = "refunded" if refunded else "refund_failed"
        db.session.add(
            AuditLog(
                actor_id=None,
                streamer_id=streamer.id,
                action="twitch_reward_refunded",
                details_json={
                    "message_id": message_id,
                    "redemption_id": redemption_id,
                    "twitch_reward_id": reward_id,
                    "viewer_twitch_id": viewer_twitch_id,
                    "viewer_login": event.get("user_login"),
                    "refunded": refunded,
                    "reason": "viewer_not_logged_in",
                    "error": refund_error,
                },
            )
        )
        db.session.commit()
        return {
            "type": "notification",
            "status": "refunded" if refunded else "refund_failed",
            "refunded": refunded,
            "reason": "viewer_not_logged_in",
        }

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
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            return {"type": "notification", "status": "duplicate"}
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
    try:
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
    except Exception:
        db.session.rollback()
        raise

    if mapping.managed_by_app and redemption_id and streamer.twitch_access_token_enc:
        try:
            update_redemption_status(streamer, reward_id, redemption_id, "FULFILLED")
        except Exception:
            logger.exception(
                "Failed to mark Twitch redemption %s as FULFILLED for streamer %s",
                redemption_id,
                streamer.slug,
            )

    return {
        "type": "notification",
        "status": "processed",
        "streamer_id": streamer.id,
        "viewer_id": viewer.id,
        "amount": mapping.currency_amount,
        "balance": wallet.balance,
    }
