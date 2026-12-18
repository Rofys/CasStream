from flask import Flask

from app.services import winter_incidents
from app.services.winter_monitor import register_winter_monitor


def monitor(path=None):
    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="test-only", WINTER_SHARED_PATH=path)
    register_winter_monitor(app)
    return app


def test_incident_storage(tmp_path, monkeypatch):
    path = tmp_path / "winter.sqlite"
    journal = monitor(path).extensions["winter_incidents"]
    other = monitor(path).extensions["winter_incidents"]
    monkeypatch.setattr(winter_incidents, "time", lambda: 100)
    journal.record("pine", "reward_failed")
    other.record("pine", "reward_failed")
    other.record("oak", "reward_failed")
    journal.record("pine", "private-data")
    monkeypatch.setattr(winter_incidents, "time", lambda: 120)
    journal.record("pine", "reward_failed")
    assert other.recent("pine") == [
        dict(code="reward_failed", count=1, created_at="1970-01-01T00:02:00Z"),
        dict(code="reward_failed", count=2, created_at="1970-01-01T00:01:40Z"),
    ]
    assert other.recent("pine", limit=1) == journal.recent("pine")[:1]
    assert b"pine" not in path.read_bytes() and b"private-data" not in path.read_bytes()


def test_incident_fallback(tmp_path):
    journal = monitor(tmp_path).extensions["winter_incidents"]
    journal.record("pine", "server_error")
    assert journal.recent("pine")[0]["code"] == "server_error"
    assert not journal.recent("oak")


def test_incident_classification():
    app = monitor()
    for endpoint, code, status in [
        ("winter.tree", "internal", 503),
        ("tree_shop.buy", "request_conflict", 409),
        ("live_api.overlay_events", "error", 500),
    ]:
        app.add_url_rule("/<slug>/" + endpoint, endpoint,
                         lambda slug, c=code, s=status: ({"code": c, "extra": "private-data"}, s))
    journal = app.extensions["winter_incidents"]
    client = app.test_client()
    for _ in range(19):
        client.get("/pine/winter.tree")
    assert not app.extensions["winter_monitor"]("pine")["overloaded"]
    client.get("/pine/live_api.overlay_events")
    client.get("/pine/tree_shop.buy")
    assert app.extensions["winter_monitor"]("pine")["overloaded"]
    app.view_functions["tree_shop.buy"] = lambda slug: ("", 500)
    client.get("/pine/tree_shop.buy")
    rows = journal.recent("pine")
    assert {row["code"] for row in rows} == {
        "server_error", "obs_failed", "overloaded", "purchase_conflict", "purchase_failed",
    }
    assert sum(r["count"] for r in rows if r["code"] == "server_error") == 19
    assert "private-data" not in str(rows)
