import multiprocessing
from concurrent.futures import ProcessPoolExecutor

from flask import Flask

from app.services import winter_shared, winter_monitor
from app.services.winter_limits import register_winter_limits


def build(path):
    app = Flask(__name__)
    app.config.update(TESTING=True, SECRET_KEY="shared-fixture", WINTER_SHARED_PATH=str(path),
                      WINTER_RATE_LIMITS={"public": (1, 120)})
    winter_monitor.register_winter_monitor(app)
    register_winter_limits(app)
    app.add_url_rule("/<slug>/tree", "winter.tree", lambda slug: {"ok": True})
    app.add_url_rule("/<slug>/events", "live_api.overlay_events", lambda slug: {"events": []})
    return app


def issue(path):
    app = build(path)
    return app.test_client().get("/pine/tree").status_code


def test_workers_share_budgets_and_health(tmp_path):
    path = tmp_path / "pilot.db"
    app = build(path)
    with ProcessPoolExecutor(2, mp_context=multiprocessing.get_context("spawn")) as pool:
        assert sorted(pool.map(issue, [path, path])) == [200, 429]
    other = build(path)
    assert other.test_client().get("/fir/tree").status_code == 200
    assert other.test_client().get("/pine/events").status_code == 200
    health = app.extensions["winter_monitor"]("pine")
    assert health["scope"] == "host" and health["requests"] == 3
    assert health["rate_limited"] == health["obs_requests"] == 1
    assert not health["degraded"]
    assert b"pine" not in path.read_bytes() and b"127.0.0.1" not in path.read_bytes()


def test_thresholds_and_recovery(tmp_path, monkeypatch):
    path = tmp_path / "pilot.db"
    store = build(path).extensions["winter_shared"]
    read = build(path).extensions["winter_monitor"]
    for module in (winter_shared, winter_monitor):
        monkeypatch.setattr(module, "time", lambda: 500)
    for _ in range(19):
        store.record("pine", 1, 200, False)
        store.record("pine", 900, 429, False)
        store.record("fir", 500, 200, False)
    assert not read("pine")["overloaded"] and not read("fir")["overloaded"]
    store.record("pine", 1, 500, False)
    store.record("fir", 500, 200, False)
    assert read("pine")["overloaded"] and read("fir")["overloaded"]
    assert read("pine")["admission_samples"] == 20
    for module in (winter_shared, winter_monitor):
        monkeypatch.setattr(module, "time", lambda: 561)
    assert not read("pine")["overloaded"] and read("pine")["requests"] == 39
    assert not read("fir")["overloaded"]


def test_store_failure_does_not_stop_obs(tmp_path):
    app = build(tmp_path)
    client = app.test_client()
    assert client.get("/pine/tree").status_code == 200
    assert client.get("/pine/tree").status_code == 429
    assert client.get("/pine/events").status_code == 200
    result = app.extensions["winter_monitor"]("pine")
    assert result["degraded"] and result["scope"] == "process"
    assert result["obs_requests"] == result["rate_limited"] == 1


def test_wal_recovery_does_not_split_worker_budgets(tmp_path, monkeypatch):
    path = tmp_path / "pilot.db"
    first, second = build(path), build(path)
    assert first.test_client().get("/pine/tree").status_code == 200
    sqlite = winter_shared.sqlite3
    connect = sqlite.connect
    recovering = True

    def connect_during_recovery(*args, **kwargs):
        nonlocal recovering
        if recovering:
            recovering = False
            busy = sqlite.OperationalError("database is locked")
            busy.sqlite_errorcode = sqlite.SQLITE_BUSY_RECOVERY
            raise busy
        return connect(*args, **kwargs)

    monkeypatch.setattr(sqlite, "connect", connect_during_recovery)
    assert second.test_client().get("/pine/tree").status_code == 429
    assert not second.extensions["winter_monitor"]("pine")["degraded"]
