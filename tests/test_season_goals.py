from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

from app import db
from app.models import AuditLog, Season, TreeItem
from app.services.winter import now
from test_winter import FIRST, P, S, success, viewer, winter

URL = "/api/cabinet/season"
PATCH = URL + "/goals"
CONTROL = URL + "/controls"
GOALS = [{"threshold": 1, "reward": "lights"}, {"threshold": 2, "reward": "souvenir"}]


def test_live_goals_access_validation_and_csrf(app, client, winter):
    data = dict(season_id=7, goals=GOALS)
    assert client.patch(PATCH, json=data).status_code == 401
    assert viewer(app, 4).patch(PATCH, json=data).status_code == 403
    assert viewer(app, 5).patch(PATCH, json=data).status_code == 404
    owner = viewer(app, 1)
    for invalid in [[], GOALS[::-1], [GOALS[0], dict(GOALS[1], reward="lights")],
                    *[[dict(GOALS[0], threshold=t)] for t in (True, 0, 2001, "4")]]:
        assert owner.patch(PATCH, json=dict(data, goals=invalid)).status_code == 422
    app.config["CSRF_ENABLED"] = True
    assert owner.patch(PATCH, json=data).json["code"] == "csrf_failed"


def test_live_goals_once_and_retroactive_rewards(app, winter):
    for uid in (2, 3):
        success(viewer(app, uid).post(P, json=dict(FIRST, public_slot_id=f"a{uid}")))
    owner = viewer(app, 1)
    version = success(owner.get(CONTROL + "?season_id=7"))["version"]
    success(owner.patch(CONTROL, json=dict(version=version, paused=True, season_id=7)))
    initial = owner.get(S + "/tree")
    barrier = Barrier(2)
    goals = GOALS + [dict(threshold=50, reward="star")]

    def assign(_):
        client = viewer(app, 1)
        barrier.wait(timeout=10)
        return client.patch(PATCH, json=dict(season_id=7, goals=goals)).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(assign, range(2))) == [200, 409]
    db.session.remove()  # Discard the fixture's identity map after the worker commits.
    state = success(owner.get(S + "/tree", headers={"If-None-Match": initial.headers["ETag"]}))
    assert state["capacity"] == 50
    assert [g["reached"] for g in state["goals"]] == [True, True, False]
    assert AuditLog.query.filter_by(action="season_updated", streamer_id=1).count() == 1
    assert TreeItem.query.filter_by(source="reward").count() == 2
    current = success(owner.get(CONTROL + "?season_id=7"))
    assert current["version"] == version + 2
    success(owner.patch(CONTROL, json=dict(version=current["version"], paused=False, season_id=7)))
    success(viewer(app, 4).post(P, json=FIRST))
    assert TreeItem.query.filter_by(source="reward").count() == 3


def test_planned_goals_and_capacity(app, winter):
    client = viewer(app, 5)
    body = dict(season_id=None, enabled=True, starts_at=(now()+timedelta(days=2)).isoformat()+"Z",
                ends_at=(now()+timedelta(days=3)).isoformat()+"Z", goals=GOALS)
    assert client.put(URL, json=dict(body, goals=GOALS[::-1])).status_code == 422
    body["goals"] = [dict(reward="star", threshold=100)]
    body["season_id"] = success(client.put(URL, json=body))["season"]["season_id"]
    assert client.patch(PATCH, json=dict(season_id=body["season_id"], goals=GOALS)).status_code == 409
    body["goals"] = GOALS
    success(client.put(URL, json=body))
    assert db.session.get(Season, body["season_id"]).capacity == 100
