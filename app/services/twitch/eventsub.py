import hashlib
import hmac
import json
import logging
from datetime import datetime, timedelta

from flask import current_app
from sqlalchemy.exc import IntegrityError

from app import db
from app.models import AuditLog, Streamer, TwitchEventLog, TwitchRedemptionReceipt, TwitchRewardMapping, User
from app.services.alert_service import emit_stream_alert
from app.services.operation_service import begin_sqlite_write
from app.services.twitch.exceptions import (
    TWITCH_HELIX_EVENTSUB_URL,
    TwitchError,
    TwitchSignatureError,
)
from app.services.twitch.http import http_request
from app.services.twitch.oauth import get_app_access_token
from app.services.twitch.rewards import get_redemption_status, update_redemption_status
from app.utils.time import ensure_utc, utcnow

logger = logging.getLogger(__name__)

# Tight timeout inside EventSub webhook so we stay safely within Twitch's 10s delivery SLA.
EVENTSUB_SYNC_TIMEOUT = 3
SYNC_PENDING = ("fulfill_pending", "refund_failed", "refunding")
REFUND_GRACE = timedelta(minutes=2)


def _requests_mod():
    from app.services import twitch_service

    return twitch_service.requests


def _change_balance(*args, **kwargs):
    from app.services import twitch_service

    return twitch_service.change_balance(*args, **kwargs)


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
    return ensure_utc(dt)


def create_eventsub_subscription(streamer, callback_url=None, secret=None, timeout=10):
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
    app_token = get_app_access_token(timeout=timeout)

    body = {
        "type": "channel.channel_points_custom_reward_redemption.add",
        "version": "1",
        "condition": {"broadcaster_user_id": broadcaster_id},
        "transport": {
            "method": "webhook",
            "callback": cb_url,
            "secret": eventsub_secret,
        },
    }

    def _post_sub(token):
        return http_request(
            "POST",
            TWITCH_HELIX_EVENTSUB_URL,
            requests_mod=_requests_mod(),
            headers={
                "Client-Id": client_id,
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
            },
            json=body,
            timeout=timeout,
        )

    resp = _post_sub(app_token)
    if resp.status_code == 401:
        app_token = get_app_access_token(force_refresh=True, timeout=timeout)
        resp = _post_sub(app_token)
    existing = resp.status_code == 409
    if not existing:
        resp.raise_for_status()
    items = [] if existing else resp.json().get("data", [])
    sub = items[0] if items else None
    try:
        db.session.add(
            AuditLog(
                actor_id=streamer.user_id,
                streamer_id=streamer.id,
                action="twitch_eventsub_subscribed",
                details_json={
                    "broadcaster_user_id": broadcaster_id,
                    "subscription_id": sub.get("id") if sub else None,
                    "status": "already_exists" if existing else sub.get("status") if sub else None,
                },
            )
        )
        db.session.commit()
    except Exception:
        db.session.rollback()
        raise
    return {"status": "already_exists" if existing else "created", "subscription": sub}


def list_eventsub_subscriptions(broadcaster_user_id=None, timeout=10):
    client_id = current_app.config.get("TWITCH_CLIENT_ID", "")
    app_token = get_app_access_token(timeout=timeout)
    params = {}
    if broadcaster_user_id:
        params["user_id"] = str(broadcaster_user_id)

    def _get_subs(token):
        return http_request(
            "GET",
            TWITCH_HELIX_EVENTSUB_URL,
            requests_mod=_requests_mod(),
            headers={
                "Client-Id": client_id,
                "Authorization": f"Bearer {token}",
            },
            params=params,
            timeout=timeout,
        )

    resp = _get_subs(app_token)
    if resp.status_code == 401:
        app_token = get_app_access_token(force_refresh=True, timeout=timeout)
        resp = _get_subs(app_token)
    resp.raise_for_status()
    return resp.json().get("data", [])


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
        age = abs((utcnow() - parsed_ts).total_seconds())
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


def _claim_redemption(streamer_id, redemption_id):
    # The receipt commits with the credit or the durable refund intent.
    begin_sqlite_write()
    key = (streamer_id, redemption_id)
    db.session.add(TwitchRedemptionReceipt(streamer_id=streamer_id, redemption_id=redemption_id))
    try:
        db.session.flush()
    except IntegrityError:
        db.session.rollback()
        if db.session.get(TwitchRedemptionReceipt, key) is None:
            raise
        return False
    return True


def _cancel_and_log_refund(
    *,
    message_id,
    sub_type,
    streamer,
    mapping,
    reward_id,
    redemption_id,
    viewer_twitch_id,
    viewer_login,
    payload,
    reason,
):
    """Atomically claims message_id and attempts a Twitch Channel Points refund (CANCELED).

    On transient failure, status is recorded as `refund_failed` so the background worker retries it.
    """
    if not _claim_redemption(streamer.id, redemption_id):
        return {"type": "notification", "status": "duplicate"}
    can_refund = bool(
        mapping.managed_by_app
        and redemption_id
        and streamer.twitch_access_token_enc
    )
    event_log = TwitchEventLog(
        message_id=message_id,
        event_type=sub_type,
        streamer_id=streamer.id,
        status="refunding" if can_refund else "refund_skipped",
        payload_json=payload,
    )
    db.session.add(event_log)
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        return {"type": "notification", "status": "duplicate"}

    event_log_id = event_log.id
    streamer_id = streamer.id
    refunded = False
    refund_error = None
    if can_refund:
        try:
            update_redemption_status(
                streamer,
                reward_id,
                redemption_id,
                "CANCELED",
                timeout=EVENTSUB_SYNC_TIMEOUT,
            )
            refunded = True
        except Exception as exc:
            db.session.rollback()
            refund_error = str(exc)
    else:
        refund_error = "reward_not_managed_by_app" if not mapping.managed_by_app else "missing_redemption_or_token"

    final_status = "refunded" if refunded else ("refund_skipped" if not can_refund else "refund_failed")
    event_log = db.session.get(TwitchEventLog, event_log_id)
    if event_log is not None:
        event_log.status = final_status
    db.session.add(
        AuditLog(
            actor_id=None,
            streamer_id=streamer_id,
            action="twitch_reward_refunded",
            details_json={
                "message_id": message_id,
                "redemption_id": redemption_id,
                "twitch_reward_id": reward_id,
                "viewer_twitch_id": viewer_twitch_id,
                "viewer_login": viewer_login,
                "refunded": refunded,
                "reason": reason,
                "error": refund_error,
            },
        )
    )
    db.session.commit()
    return {
        "type": "notification",
        "status": final_status,
        "refunded": refunded,
        "reason": reason,
    }


def process_eventsub_message(headers, raw_body):
    if not verify_eventsub_signature(headers, raw_body):
        raise TwitchSignatureError("Недействительная подпись Twitch EventSub")

    message_id = str(_get_header(headers, "Twitch-Eventsub-Message-Id") or "").strip()
    if not message_id or len(message_id) > 128:
        raise TwitchError("Некорректный Twitch-Eventsub-Message-Id")
    message_type = (_get_header(headers, "Twitch-Eventsub-Message-Type") or "").strip()

    try:
        body_text = raw_body.decode("utf-8") if isinstance(raw_body, (bytes, bytearray)) else raw_body
        payload = json.loads(body_text or "{}")
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise TwitchError("Некорректный JSON от Twitch EventSub") from exc

    if not isinstance(payload, dict):
        raise TwitchError("Тело события Twitch EventSub должно быть JSON-объектом")

    if message_type == "webhook_callback_verification":
        challenge = payload.get("challenge")
        if not isinstance(challenge, str) or not challenge:
            raise TwitchError("Отсутствует challenge в запросе верификации")
        return {"type": "verification", "challenge": challenge}

    raw_subscription = payload.get("subscription")
    if raw_subscription is not None and not isinstance(raw_subscription, dict):
        raise TwitchError("Некорректное поле subscription в Twitch EventSub")
    subscription = raw_subscription or {}
    sub_type = str(subscription.get("type") or "unknown")[:100]

    if message_type == "revocation":
        existing = TwitchEventLog.query.filter_by(message_id=message_id).first()
        if existing is None:
            cond = subscription.get("condition") if isinstance(subscription.get("condition"), dict) else {}
            rev_broadcaster_id = str(cond.get("broadcaster_user_id") or "").strip()
            rev_streamer = None
            if rev_broadcaster_id:
                rev_user = User.query.filter_by(twitch_id=rev_broadcaster_id).first()
                if rev_user is not None:
                    rev_streamer = Streamer.query.filter_by(user_id=rev_user.id).first()
            rev_streamer_id = rev_streamer.id if rev_streamer is not None else None
            db.session.add(
                TwitchEventLog(
                    message_id=message_id,
                    event_type=sub_type,
                    streamer_id=rev_streamer_id,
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
                    streamer_id=rev_streamer_id,
                    action="twitch_eventsub_revoked",
                    details_json={
                        "message_id": message_id,
                        "subscription_type": sub_type,
                        "status": subscription.get("status"),
                        "broadcaster_user_id": rev_broadcaster_id or None,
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

    raw_event = payload.get("event")
    if raw_event is not None and not isinstance(raw_event, dict):
        raise TwitchError("Некорректное поле event в Twitch EventSub")
    event = raw_event or {}
    broadcaster_id = str(event.get("broadcaster_user_id") or "").strip()
    viewer_twitch_id = str(event.get("user_id") or "").strip()
    raw_reward = event.get("reward")
    if raw_reward is not None and not isinstance(raw_reward, dict):
        raise TwitchError("Некорректное поле reward в Twitch EventSub")
    reward_data = raw_reward or {}
    reward_id = str(reward_data.get("id") or "").strip()
    reward_title = reward_data.get("title") or ""
    redemption_id = str(event.get("id") or "").strip()
    if not redemption_id or len(redemption_id) > 128:
        raise TwitchError("Некорректный ID покупки Twitch")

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
        return _cancel_and_log_refund(
            message_id=message_id,
            sub_type=sub_type,
            streamer=streamer,
            mapping=mapping,
            reward_id=reward_id,
            redemption_id=redemption_id,
            viewer_twitch_id=viewer_twitch_id,
            viewer_login=event.get("user_login"),
            payload=payload,
            reason="viewer_not_logged_in",
        )

    if viewer.is_banned:
        if mapping.managed_by_app and redemption_id and streamer.twitch_access_token_enc:
            return _cancel_and_log_refund(
                message_id=message_id,
                sub_type=sub_type,
                streamer=streamer,
                mapping=mapping,
                reward_id=reward_id,
                redemption_id=redemption_id,
                viewer_twitch_id=viewer_twitch_id,
                viewer_login=event.get("user_login"),
                payload=payload,
                reason="viewer_banned",
            )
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

    if not _claim_redemption(streamer.id, redemption_id):
        return {"type": "notification", "status": "duplicate"}

    needs_fulfill = bool(mapping.managed_by_app and redemption_id and streamer.twitch_access_token_enc)
    event_log = TwitchEventLog(
        message_id=message_id,
        event_type=sub_type,
        streamer_id=streamer.id,
        status="fulfill_pending" if needs_fulfill else "processed",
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
        wallet, _ = _change_balance(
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

    event_log_id = event_log.id
    wallet_balance = wallet.balance
    amount = mapping.currency_amount
    streamer_id = streamer.id
    streamer_slug = streamer.slug
    viewer_id = viewer.id

    if needs_fulfill:
        try:
            update_redemption_status(
                streamer,
                reward_id,
                redemption_id,
                "FULFILLED",
                timeout=EVENTSUB_SYNC_TIMEOUT,
            )
        except Exception:
            db.session.rollback()
            logger.exception(
                "Failed to mark Twitch redemption %s as FULFILLED for streamer %s; queued for background retry",
                redemption_id,
                streamer_slug,
            )
        else:
            ev = db.session.get(TwitchEventLog, event_log_id)
            if ev is not None:
                ev.status = "processed"
                db.session.commit()

    return {
        "type": "notification",
        "status": "processed",
        "streamer_id": streamer_id,
        "viewer_id": viewer_id,
        "amount": amount,
        "balance": wallet_balance,
    }


def _is_permanent_twitch_http_error(exc: Exception) -> bool:
    resp = getattr(exc, "response", None)
    status = getattr(resp, "status_code", None)
    return status in (400, 404)


def retry_pending_redemption_syncs(max_age_hours=24, batch_limit=50):
    """Retries Twitch FULFILLED/CANCELED syncs that failed or timed out during EventSub webhook delivery."""
    now = utcnow()
    cutoff = now - timedelta(hours=max(1, int(max_age_hours)))
    pending_ids = [
        row[0]
        for row in db.session.query(TwitchEventLog.id)
        .filter(TwitchEventLog.status.in_(SYNC_PENDING))
        .filter((TwitchEventLog.status != "refunding") | (TwitchEventLog.created_at <= now - REFUND_GRACE))
        .filter((TwitchEventLog.next_retry_at.is_(None)) |
                (TwitchEventLog.next_retry_at <= now) | (TwitchEventLog.created_at < cutoff))
        .order_by(
            # SQLite 3.26 lacks NULLS FIRST. False sorts before true on both databases.
            TwitchEventLog.last_attempt_at.is_not(None).asc(),
            TwitchEventLog.last_attempt_at.asc(),
            TwitchEventLog.created_at.asc(),
            TwitchEventLog.id.asc(),
        )
        .limit(batch_limit)
        .all()
    ]

    retried = 0
    succeeded = 0
    abandoned = 0
    failed = 0

    for ev_id in pending_ids:
        ev = db.session.get(TwitchEventLog, ev_id)
        if ev is None or ev.status not in SYNC_PENDING:
            continue

        if ev.status != "refunding" and ev.created_at is not None and ensure_utc(ev.created_at) < cutoff:
            ev.status = "sync_abandoned"
            db.session.commit()
            abandoned += 1
            continue

        payload = ev.payload_json if isinstance(ev.payload_json, dict) else {}
        event = payload.get("event") if isinstance(payload.get("event"), dict) else {}
        reward = event.get("reward") if isinstance(event.get("reward"), dict) else {}
        reward_id = str(reward.get("id") or "").strip()
        redemption_id = event.get("id")
        streamer = db.session.get(Streamer, ev.streamer_id) if ev.streamer_id else None

        if (
            streamer is None
            or not streamer.is_active
            or not streamer.twitch_access_token_enc
            or not reward_id
            or not redemption_id
        ):
            ev.status = "sync_abandoned"
            db.session.commit()
            abandoned += 1
            continue

        target_status = "FULFILLED" if ev.status == "fulfill_pending" else "CANCELED"
        done_status = "processed" if target_status == "FULFILLED" else "refunded"
        retried += 1
        try:
            # A worker may have stopped after Twitch accepted the refund but before our commit.
            if target_status == "CANCELED":
                remote = get_redemption_status(streamer, reward_id, redemption_id)
                if remote == "FULFILLED":
                    ev.status = "sync_abandoned"
                    ev.last_error = "Already fulfilled on Twitch"
                    db.session.commit()
                    abandoned += 1
                    continue
                if remote == "UNFULFILLED":
                    update_redemption_status(streamer, reward_id, redemption_id, target_status, timeout=5)
            else:
                update_redemption_status(streamer, reward_id, redemption_id, target_status, timeout=5)
            ev = db.session.get(TwitchEventLog, ev_id)
            if ev is not None:
                ev.status = done_status
                ev.retry_count += 1
                ev.last_attempt_at = utcnow()
                ev.next_retry_at = ev.last_error = None
            db.session.commit()
            succeeded += 1
        except Exception as exc:
            db.session.rollback()
            ev_retry = db.session.get(TwitchEventLog, ev_id)
            if ev_retry is None or ev_retry.status not in SYNC_PENDING:
                continue
            if ev_retry.status == "refunding":
                ev_retry.status = "refund_failed"
            ev_retry.retry_count += 1
            ev_retry.last_attempt_at = utcnow()
            status = getattr(getattr(exc, "response", None), "status_code", None)
            ev_retry.last_error = (f"HTTP {status}" if status else type(exc).__name__)[:100]
            if _is_permanent_twitch_http_error(exc):
                ev_retry.status = "sync_abandoned"
                ev_retry.next_retry_at = None
                db.session.commit()
                abandoned += 1
                logger.warning(
                    "Permanent Twitch HTTP error (%s) syncing TwitchEventLog id=%s; marked sync_abandoned",
                    getattr(getattr(exc, "response", None), "status_code", None),
                    ev_id,
                )
            else:
                delay = min(3600, 60 * 2 ** min(ev_retry.retry_count - 1, 6))
                ev_retry.next_retry_at = ev_retry.last_attempt_at + timedelta(seconds=delay)
                db.session.commit()
                failed += 1
                logger.exception("Retry sync (%s) failed for TwitchEventLog id=%s", target_status, ev_id)

    return {"retried": retried, "succeeded": succeeded, "failed": failed, "abandoned": abandoned}


def cleanup_old_twitch_events(max_age_days=30, commit=True):
    """Deletes expired TwitchEventLog entries older than max_age_days."""
    cutoff = utcnow() - timedelta(days=max(1, int(max_age_days)))
    deleted = (
        TwitchEventLog.query.filter(TwitchEventLog.created_at < cutoff,
                                    TwitchEventLog.status.notin_(SYNC_PENDING))
        .delete(synchronize_session=False)
    )
    if commit:
        db.session.commit()
    return deleted
