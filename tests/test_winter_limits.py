from concurrent.futures import ThreadPoolExecutor

import pytest

from app.services import winter_limits

CHANNEL = "/api/channels/pine"
SEASON = CHANNEL + "/seasons/7"


@pytest.fixture(autouse=True)
def limits(app, monkeypatch):
    app.config.update(CSRF_ENABLED=True, WINTER_RATE_LIMITS={
        key: (1, 10) for key in winter_limits.DEFAULT_LIMITS
    })
    monkeypatch.setattr(winter_limits, "monotonic", lambda: 100)


def test_public_budget_and_retry(client, monkeypatch):
    assert client.get(SEASON + "/tree").status_code == 404
    headers = {"X-Forwarded-For": "192.0.2.2"}
    result = client.get(SEASON + "/participants/1/tree", headers=headers)
    assert result.status_code == 429 and result.json["code"] == "rate_limited"
    assert result.headers["Retry-After"] == "10"
    assert result.cache_control.private and result.cache_control.no_store
    assert client.get(SEASON + "/tree", environ_base={"REMOTE_ADDR": "192.0.2.3"}).status_code == 404
    assert client.get(SEASON.replace("pine", "oak") + "/tree").status_code == 404
    monkeypatch.setattr(winter_limits, "monotonic", lambda: 109.5)
    assert client.head(SEASON + "/tree").headers["Retry-After"] == "1"
    monkeypatch.setattr(winter_limits, "monotonic", lambda: 110)
    assert client.get(SEASON + "/tree").status_code == 404


def test_csrf_and_separate_budgets(client):
    with client.session_transaction() as sess:
        sess["_csrf_token"] = "fixture"
    path = CHANNEL + "/purchases"
    headers = {"X-CSRFToken": "fixture"}
    assert client.post(path).status_code == 403
    assert client.post(path, headers=headers).status_code == 401
    assert client.post(path, headers=headers).status_code == 429
    assert client.get(CHANNEL + "/shop").status_code == 401
    assert client.get(CHANNEL + "/collection").status_code == 429
    assert client.get(SEASON + "/me").status_code == 429
    assert client.get(SEASON + "/participants/hidden").status_code == 429
    assert client.post(SEASON + "/me/placements", headers=headers).status_code == 404
    assert client.put(SEASON + "/me/main", headers=headers).status_code == 429
    assert client.post(SEASON + "/placements/1/hide", headers=headers).status_code == 404
    assert client.post(SEASON + "/placements/1/hide", headers=headers).status_code == 429
    assert client.post(SEASON + "/participants/1/restore", headers=headers).status_code == 429
    for _ in range(2):
        for endpoint in ("scene", "events"):
            assert client.get("/api/overlay/pine/" + endpoint).status_code == 404
        assert client.get("/api/cabinet/season").status_code == 401


def test_same_ip_different_sessions(client):
    for uid in (10, 11):
        with client.session_transaction() as sess:
            sess["user_id"] = uid
        assert client.get(SEASON + "/me").status_code == 404
        assert client.get(SEASON + "/me").status_code == 429
    assert client.get(SEASON + "/participants/hidden").status_code == 429


def test_atomic_and_bounded():
    budget = winter_limits.WinterBuckets(max_keys=2)
    with ThreadPoolExecutor(max_workers=8) as workers:
        results = list(workers.map(lambda _: budget.consume("key", 10, 30), range(100)))
    assert results.count(0) == 10 and results.count(3) == 90
    for key in range(50):
        budget.consume(key, 1, 10)
    assert list(budget.entries) == [48, 49]
