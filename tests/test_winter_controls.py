from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest

from app import db
from app.models import AuditLog, Season, Streamer, Transaction, Wallet
from app.services.winter import now
from test_tree_shop import BUY, SHOP, order, store, viewer

CONTROL = "/api/cabinet/season/controls"
STATS = "/api/cabinet/season/stats?season_id=7"
S = "/api/channels/pine/seasons/7"
P = S + "/me/placements"
FIRST = dict(revision=0, item_id=None, slot_id="a1", public_slot_id="a1")


@pytest.fixture
def owner(app, store):
    return viewer(app, 1)


def switch(owner, **changes):
    state = owner.get(CONTROL + "?season_id=7").json
    result = owner.patch(CONTROL, json=dict(season_id=7, version=state["version"], **changes))
    assert result.status_code == 200, result.json
    return result.json


def test_pause_restore_and_resume(app, owner):
    guest = viewer(app)
    channel = db.session.get(Streamer, 1)
    channel.overlay_token = "local-fixture"
    db.session.commit()
    state = guest.post(P, json=FIRST).json["me"]
    tree = guest.get(S + "/tree")
    before = tree.json
    assert switch(owner, paused=True)["status"] == "paused"
    paused = guest.get(S + "/tree", headers={"If-None-Match": tree.headers["ETag"]}).json
    assert paused["placements"] == before["placements"] and paused["version"] > before["version"]
    assert paused["status"] == "paused" and not paused["placements_enabled"]
    headers = {"X-Overlay-Token": "local-fixture"}
    assert guest.get("/api/overlay/pine/scene", headers=headers).json["tree_version"] == paused["version"]
    assert guest.get("/api/overlay/pine/events", headers=headers).status_code == 200
    assert not guest.get(S + "/me").json["actions"]
    assert guest.delete(P + f"/{state['main_placement_id']}?revision=1").json["code"] == "season_paused"
    assert guest.post(BUY, json=order()).json["code"] == "season_paused"
    assert [o["design"] for o in guest.get(SHOP).json["offers"]] == ["blue"]
    assert guest.post(BUY, json=dict(order(), offer_id=10, expected_price=50)).status_code == 200
    branch = paused["placements"][0]["id"]
    assert owner.post(S + f"/placements/{branch}/hide", json={"reason": "test"}).status_code == 200
    restore = S + f"/participants/{state['participant_id']}/restore"
    assert owner.post(restore, json=dict(reason="ok", public_slot_id="a2")).status_code == 200
    assert switch(owner, paused=False)["status"] == "active"
    assert guest.get(S + "/tree").json["placements"][0]["slot_id"] == "a2"
    assert guest.post(BUY, json=order()).json["balance"] == 600
    summary = owner.get(STATS).json
    assert summary["period_sales"] == dict(purchases=2, buyers=1, coins=250)
    assert summary["seasonal_sales"]["coins"] == 200


def test_independent_switches_and_replay(app, owner):
    user = viewer(app)
    switch(owner, placements_enabled=False)
    assert user.post(P, json=FIRST).json["code"] == "placements_disabled"
    assert user.get(S + "/me").json["actions"] == ["buy"]
    data = order()
    receipt = user.post(BUY, json=data).json
    assert receipt["balance"] == 650
    switch(owner, purchases_enabled=False, placements_enabled=True)
    assert not user.get(SHOP).json["purchases_enabled"]
    assert user.get(SHOP).json["offers"] == []
    assert user.post(BUY, json=data).json == receipt
    assert user.post(BUY, json=dict(order(), offer_id=10, expected_price=50)).json["code"] == "purchases_disabled"
    assert user.get(S + "/me").json["actions"] == ["place"]
    assert user.post(P, json=FIRST).status_code == 200
    assert Wallet.query.one().balance == 650 and Transaction.query.count() == 1
    assert AuditLog.query.filter_by(action="season_controls").count() == 2
    assert viewer(app, 2).get(CONTROL).json["purchases_enabled"]
    assert owner.patch(CONTROL, json=dict(version=3, purchases_enabled=True)).status_code == 200
    assert len(user.get(SHOP).json["offers"]) == 2


def test_controls_authorization_and_expiry(app, owner, client):
    assert client.get(STATS).status_code == client.get(CONTROL).status_code == 401
    assert viewer(app).get(STATS).status_code == 403
    assert viewer(app, 2).get(STATS).status_code == 404
    assert viewer(app, 2).patch(CONTROL, json=dict(version=1, season_id=7, paused=True)).status_code == 404
    for bad in (dict(paused=1, season_id=7), dict(paused=True), dict(secret=True), {}):
        assert owner.patch(CONTROL, json=dict(version=1, **bad)).status_code == 422
    switch(owner, paused=True)
    db.session.get(Season, 7).ends_at = now() - timedelta(minutes=1)
    db.session.commit()
    assert owner.get(STATS).json["status"] == "closed"
    assert owner.patch(CONTROL, json=dict(version=2, season_id=7, paused=False)).json["code"] == "season_closed"
    assert owner.get(CONTROL).json["version"] == 2
    app.config["CSRF_ENABLED"] = True
    assert owner.patch(CONTROL, json=dict(version=2, purchases_enabled=False)).json["code"] == "csrf_failed"


def test_control_conflict(app, owner):
    barrier = Barrier(2)

    def submit(field):
        client = viewer(app, 1)
        barrier.wait(timeout=10)
        return client.patch(CONTROL, json=dict(version=1, season_id=7, **field))

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, [dict(paused=True), dict(purchases_enabled=False)]))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert next(r.json for r in results if r.status_code == 409)["code"] == "controls_changed"
    assert AuditLog.query.filter_by(action="season_controls").count() == 1


def test_stats_and_monitor(app, owner, monkeypatch):
    user = viewer(app)
    app.config["WINTER_RATE_LIMITS"] = {"public": (1, 30)}
    assert user.get(S + "/tree").status_code == 200
    assert user.get(S + "/tree").status_code == 429
    data = order()
    assert user.post(BUY, json=data).json == user.post(BUY, json=data).json
    assert user.post(P, json=FIRST).status_code == 200
    assert user.get("/api/overlay/pine/scene").status_code == 403
    response = owner.get(STATS)
    assert response.cache_control.private and response.cache_control.no_store
    body = response.json
    assert body["participants"] == body["occupied"] == body["personal_placements"] == 1
    assert body["seasonal_sales"] == dict(purchases=1, coins=200, buyers=1, top=[dict(design="penguin", units=1)])
    assert body["period_sales"] == dict(purchases=1, buyers=1, coins=200)
    health = body["channel_api"]
    assert health["requests"] == 6 and health["rate_limited"] == health["obs_requests"] == 1
    assert health["server_errors"] == 0 and health["p95_ms"] >= 0
    from app.services import winter_monitor
    future = winter_monitor.monotonic() + 301
    monkeypatch.setattr(winter_monitor, "monotonic", lambda: future)
    assert owner.get(STATS).json["channel_api"]["requests"] == 0
