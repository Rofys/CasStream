import os
from datetime import timedelta
from unittest.mock import patch

from flask_migrate import upgrade
from sqlalchemy import text

from app import create_app, db
from app.models import TwitchEventLog
from app.services.twitch.eventsub import SYNC_PENDING, cleanup_old_twitch_events
from app.utils.time import utcnow
from app.workers import run_worker_cycle


def test_ready_checks_migrations_and_tables(database_url):
    app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    client = app.test_client()
    with app.app_context():
        upgrade(revision="d9a8b7c6e5f4")
        assert client.get("/health").status_code == 200
        assert client.get("/ready").status_code == 503
        upgrade()
        assert client.get("/ready").status_code == 200
        db.session.execute(text("DROP TABLE twitch_redemption_receipts"))
        db.session.commit()
        assert client.get("/ready").status_code == 503
        db.session.remove()
        db.engine.dispose()


def test_gate_blocks_during_release_and_rejects_retired_workers(tmp_path):
    import pytest
    fcntl = pytest.importorskip("fcntl")
    generation = tmp_path / "web-generation"
    generation.write_text("first")
    application = create_app("testing", {"WEB_GENERATION_FILE": generation})
    client = application.test_client()
    assert client.get("/health").status_code == 200
    with (tmp_path / "web.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        assert client.post("/api/twitch/eventsub").status_code == 503
        assert client.get("/health").status_code == 503
    assert client.get("/health").status_code == 200
    generation.write_text("second")
    assert client.get("/health").status_code == 503
    assert client.get("/ready").json["status"] == "stale"


def test_worker_health_and_notifications(app, client):
    assert client.get("/health/worker").status_code == 503
    assert not run_worker_cycle(app)["failures"]
    assert client.get("/health/worker").status_code == 200
    os.utime(app.config["WORKER_HEARTBEAT"], (1, 1))
    app.config["WORKER_ALERT_URL"] = "https://example.invalid/alerts"
    with patch("app.operations.requests.post") as notify, patch(
        "app.workers.twitch_worker.refresh_expiring_tokens", return_value={"failed": 1}
    ):
        assert app.test_cli_runner().invoke(args=["twitch-sync"]).exit_code != 0
        assert "tokens" in notify.call_args.kwargs["json"]["text"]
    assert client.get("/health/worker").status_code == 503
    assert app.test_cli_runner().invoke(args=["worker-health"]).exit_code != 0


def test_cleanup_preserves_unfinished_events(app):
    for status in (*SYNC_PENDING, "processed"):
        db.session.add(TwitchEventLog(message_id=status, event_type="test", status=status,
                                      created_at=utcnow() - timedelta(days=45)))
    db.session.commit()
    assert cleanup_old_twitch_events() == 1
    assert {row.status for row in TwitchEventLog.query.all()} == set(SYNC_PENDING)


def test_redemption_queue_uses_sqlite_326_compatible_ordering(app):
    from sqlalchemy import event
    from app.services.twitch.eventsub import retry_pending_redemption_syncs

    now = utcnow()
    attempted = TwitchEventLog(message_id="older", event_type="test", status="refund_failed",
                               last_attempt_at=now, created_at=now - timedelta(hours=1))
    fresh = TwitchEventLog(message_id="fresh", event_type="test", status="refund_failed")
    db.session.add_all([attempted, fresh])
    db.session.commit()
    queries = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if "ORDER BY" in statement:
            queries.append(statement.upper())

    event.listen(db.engine, "before_cursor_execute", capture)
    try:
        retry_pending_redemption_syncs(batch_limit=1)
    finally:
        event.remove(db.engine, "before_cursor_execute", capture)
    assert queries and all("NULLS FIRST" not in sql for sql in queries)
    # With no streamer, the selected row is abandoned without a network call.
    assert fresh.status == "sync_abandoned"
    assert attempted.status == "refund_failed"
