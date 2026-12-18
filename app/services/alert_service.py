import hmac
import secrets
from datetime import timedelta

from sqlalchemy import func

from app import db
from app.models import StreamAlert, User
from app.utils.time import utcnow


def ensure_overlay_token(streamer, regenerate=False, commit=True):
    """Creates or rotates the streamer's secret OBS overlay token."""
    if streamer is None:
        raise ValueError("Стример не найден")
    if regenerate or not streamer.overlay_token:
        streamer.overlay_token = secrets.token_urlsafe(24)
        if commit:
            db.session.commit()
    return streamer.overlay_token


def verify_overlay_token(streamer, candidate) -> bool:
    if streamer is None or not streamer.overlay_token or not candidate:
        return False
    return hmac.compare_digest(str(streamer.overlay_token).encode(), str(candidate).strip().encode())


def resolve_actor_name(user_id=None, actor_name=None) -> str | None:
    if actor_name:
        return str(actor_name)[:100]
    if user_id is None:
        return None
    user = db.session.get(User, user_id)
    if user is None:
        return None
    return (user.display_name or user.username or f"#{user.id}")[:100]


def emit_stream_alert(
    streamer_id,
    alert_type,
    title,
    subtitle=None,
    rarity=None,
    amount=None,
    actor_name=None,
    actor_id=None,
    commit=False,
):
    """Records a stream alert for OBS overlay consumption."""
    alert = StreamAlert(
        streamer_id=streamer_id,
        alert_type=str(alert_type)[:30],
        title=str(title)[:255],
        subtitle=str(subtitle)[:500] if subtitle else None,
        rarity=str(rarity)[:20] if rarity else None,
        amount=int(amount) if amount is not None else None,
        actor_name=resolve_actor_name(user_id=actor_id, actor_name=actor_name),
    )
    db.session.add(alert)
    if commit:
        db.session.commit()
    return alert


def serialize_alert(alert: StreamAlert) -> dict:
    return {
        "id": alert.id,
        "alert_type": alert.alert_type,
        "title": alert.title,
        "subtitle": alert.subtitle,
        "rarity": alert.rarity,
        "amount": alert.amount,
        "actor_name": alert.actor_name,
        "created_at": alert.created_at.isoformat() if alert.created_at else None,
    }


def get_stream_alerts(streamer_id, after_id=None, limit=20, replay=False):
    """Returns (latest_id, alerts) for polling. Initial connect starts from current latest_id unless replay=True."""
    latest_id = (
        db.session.query(func.max(StreamAlert.id))
        .filter(StreamAlert.streamer_id == streamer_id)
        .scalar()
    ) or 0

    if after_id is None and not replay:
        return latest_id, []

    query = StreamAlert.query.filter(StreamAlert.streamer_id == streamer_id)
    if after_id is not None:
        query = query.filter(StreamAlert.id > after_id)
    alerts = query.order_by(StreamAlert.id.asc()).limit(limit).all()
    new_latest = alerts[-1].id if alerts else max(latest_id, after_id or 0)
    return new_latest, alerts


def cleanup_old_alerts(max_age_hours=72, commit=True):
    """Deletes expired stream alerts older than max_age_hours."""
    cutoff = utcnow() - timedelta(hours=max(1, int(max_age_hours)))
    deleted = (
        StreamAlert.query.filter(StreamAlert.created_at < cutoff)
        .delete(synchronize_session=False)
    )
    if commit:
        db.session.commit()
    return deleted
