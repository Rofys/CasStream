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
        from app.operations import monitor_worker

        failures = []
        results = {}
        for name, task in (
            ("tokens", refresh_expiring_tokens),
            ("streams", sync_streamers_live_status),
            ("redemptions", retry_pending_redemption_syncs),
            ("alerts", cleanup_old_alerts),
            ("logins", cleanup_old_login_attempts),
            ("events", cleanup_old_twitch_events),
        ):
            try:
                result = task()
                results[name] = result
                if isinstance(result, dict) and any(
                    result.get(key) for key in ("failed", "abandoned", "rate_limited")
                ):
                    failures.append(name)
            except Exception:
                db.session.rollback()
                failures.append(name)
                logger.exception("Worker step failed: %s", name)
        monitor_worker(app, failures)
        return {"tokens": results.get("tokens"), "streams": results.get("streams"), "failures": failures}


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
