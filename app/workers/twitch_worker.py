import logging
import threading

from app import db
from app.services.alert_service import cleanup_old_alerts
from app.services.auth_service import cleanup_old_login_attempts
from app.services.twitch_service import (
    cleanup_old_twitch_events,
    refresh_expiring_tokens,
    retry_pending_redemption_syncs,
    sync_streamers_live_status,
)

logger = logging.getLogger(__name__)


def run_worker_cycle(app):
    """Runs a single Twitch sync + token refresh + cleanup cycle inside app context."""
    with app.app_context():
        refresh_result = {"checked": 0, "refreshed": 0, "failed": 0}
        status_result = {"checked": 0, "live": 0, "offline": 0}

        try:
            refresh_result = refresh_expiring_tokens()
        except Exception as exc:
            db.session.rollback()
            logger.exception("Twitch token refresh failed: %s", exc)

        try:
            status_result = sync_streamers_live_status()
        except Exception as exc:
            db.session.rollback()
            logger.exception("Twitch live status sync failed: %s", exc)

        try:
            retry_pending_redemption_syncs()
        except Exception as exc:
            db.session.rollback()
            logger.exception("Twitch pending redemption sync retry failed: %s", exc)

        try:
            cleanup_old_alerts()
        except Exception as exc:
            db.session.rollback()
            logger.exception("Stream alert cleanup failed: %s", exc)

        try:
            cleanup_old_login_attempts()
        except Exception as exc:
            db.session.rollback()
            logger.exception("Admin login attempts cleanup failed: %s", exc)

        try:
            cleanup_old_twitch_events()
        except Exception as exc:
            db.session.rollback()
            logger.exception("Twitch event log cleanup failed: %s", exc)

        return {"tokens": refresh_result, "streams": status_result}


def _normalize_interval(interval_seconds):
    try:
        value = int(interval_seconds)
    except (TypeError, ValueError):
        value = 60
    return max(15, min(3600, value))


def start_twitch_worker(app, interval_seconds=None, stop_event=None):
    """Starts a daemon thread updating streamer statuses and refreshing tokens every 60-90s."""
    interval = _normalize_interval(
        interval_seconds
        if interval_seconds is not None
        else app.config.get("TWITCH_WORKER_INTERVAL", 60)
    )
    stop_flag = stop_event or threading.Event()

    def _loop():
        while not stop_flag.is_set():
            run_worker_cycle(app)
            if stop_flag.wait(interval):
                break

    thread = threading.Thread(target=_loop, name="twitch-worker", daemon=True)
    thread.start()
    return thread, stop_flag
