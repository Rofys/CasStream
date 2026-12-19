from datetime import timedelta

import pytest

from app import db
from app.models import Season, StreamAlert, Streamer, User
from app.services.alert_service import ensure_overlay_token
from app.services.winter import now

CABINET = "/api/cabinet/overlay"
SCENE = "/api/overlay/pine/scene"
EVENTS = "/api/overlay/pine/events"
ROOT = "/api/channels/pine/seasons/7"
HEADERS = {"X-Overlay-Token": "test-pine"}


def login(client, uid):
    with client.session_transaction() as session:
        session.update(user_id=uid, sv=1)


@pytest.fixture(autouse=True)
def channels(app):
    db.session.add_all([User(id=i, username=f"user{i}") for i in (1, 2, 3)])
    db.session.flush()
    db.session.add_all([Streamer(id=1, user_id=1, slug="pine", overlay_token="test-pine"),
                        Streamer(id=2, user_id=2, slug="oak", overlay_token="test-oak")])
    db.session.commit()


def test_scene_access(client, app):
    assert client.get(CABINET).status_code == 401
    login(client, 3)
    assert client.get(CABINET).status_code == 403
    assert client.put(CABINET, json={}).status_code == 403
    assert client.get(SCENE + "?token=test-pine").status_code == 403
    assert client.get(SCENE, headers={"X-Overlay-Token": "é"}).status_code == 403
    assert client.get(SCENE.replace("pine", "oak"), headers=HEADERS).status_code == 403
    assert client.get(SCENE.replace("pine", "missing"), headers=HEADERS).status_code == 404
    result = client.get(SCENE, headers=HEADERS)
    assert result.cache_control.no_store and result.cache_control.private
    assert result.json["season_id"] is result.json["tree_version"] is None
    assert b"test-pine" not in result.data
    login(client, 1)
    app.config["CSRF_ENABLED"] = True
    assert client.put(CABINET, json=result.json["scene"]).json["code"] == "csrf_failed"
    assert client.get("/overlay/pine?token=test-pine").status_code == 200
    ensure_overlay_token(db.session.get(Streamer, 1), regenerate=True)
    assert client.get(SCENE, headers=HEADERS).json["code"] == "invalid_overlay_token"
    assert client.get(EVENTS, headers=HEADERS).status_code == 403


def test_layout_validation_and_stale_editor(client):
    login(client, 1)
    initial = client.get(CABINET).json
    assert initial["widgets"]["alerts"]["visible"] and not initial["widgets"]["tree"]["visible"]
    for invalid in ({"x": -1}, {"width": 0}, {"x": 0.9}, {"height": 0.6}, {"visible": 1},
                    {"x": True}, {"z": 2}, {"z": 100}, {"z": 1.5}, {"extra": True}):
        draft = client.get(CABINET).json
        draft["widgets"]["tree"].update(invalid)
        assert client.put(CABINET, json=draft).status_code == 422
    for draft in (dict(initial, version=True), dict(initial, widgets={}),
                  dict(initial, widgets=dict(initial["widgets"], chat={})), dict(initial, token="fake")):
        assert client.put(CABINET, json=draft).status_code == 422
    assert client.get(CABINET).json == initial
    initial["widgets"]["tree"]["visible"] = True
    saved = client.put(CABINET, json=initial).json
    assert saved["version"] == initial["version"] + 1
    assert client.put(CABINET, json=initial).json["code"] == "scene_changed"
    assert client.get(SCENE, headers=HEADERS).json["scene"] == saved
    login(client, 2)
    assert not client.get(CABINET).json["widgets"]["tree"]["visible"]


def test_full_hd_layout_round_trip_during_pause(client):
    moment = now()
    db.session.add(Season(id=7, streamer_id=1, paused=True, capacity=41,
                          starts_at=moment - timedelta(hours=1),
                          ends_at=moment + timedelta(hours=1)))
    db.session.commit()
    login(client, 1)
    draft = client.get(CABINET).json
    draft["widgets"] = {
        "alerts": dict(visible=True, x=37 / 1920, y=57 / 1080,
                       width=600 / 1920, height=240 / 1080, z=0),
        "tree": dict(visible=True, x=1421 / 1920, y=359 / 1080,
                     width=499 / 1920, height=721 / 1080, z=99),
    }
    saved = client.put(CABINET, json=draft)
    assert saved.status_code == 200
    assert saved.json == dict(draft, version=draft["version"] + 1)
    assert client.get(CABINET).json == saved.json
    tree = client.get(ROOT + "/tree?tree=3").json
    assert tree["status"] == "paused"
    assert client.get(SCENE, headers=HEADERS).json == {
        "scene": saved.json, "season_id": 7, "tree_version": tree["version"], "tree_count": 3,
    }
    draft["widgets"]["tree"]["x"] = 1422 / 1920
    draft["version"] = saved.json["version"]
    assert client.put(CABINET, json=draft).status_code == 422
    assert client.get(SCENE, headers=HEADERS).json["scene"] == saved.json


def test_tree_and_alerts_independent(client):
    moment = now()
    season = Season(id=7, streamer_id=1, starts_at=moment + timedelta(hours=1),
                    ends_at=moment + timedelta(hours=2))
    db.session.add(season)
    db.session.commit()
    assert client.get(SCENE, headers=HEADERS).json["season_id"] is None
    season.starts_at = moment - timedelta(hours=1)
    db.session.commit()
    login(client, 1)
    layout = client.get(CABINET).json
    layout["widgets"]["tree"]["visible"] = True
    saved = client.put(CABINET, json=layout).json
    before = client.get(SCENE, headers=HEADERS).json
    assert before["season_id"] == 7 and before["scene"] == saved
    assert client.get(EVENTS, headers=HEADERS).json == {"latest_id": 0, "events": []}
    login(client, 3)
    assert client.post(ROOT + "/me/placements", json=dict(
        revision=0, item_id=None, slot_id="a1", public_slot_id="a1")).status_code == 200
    db.session.add(StreamAlert(streamer_id=1, title="Win", alert_type="case"))
    db.session.commit()
    after = client.get(SCENE, headers=HEADERS).json
    assert after["tree_version"] == client.get(ROOT + "/tree").json["version"] > before["tree_version"]
    assert after["scene"] == saved
    login(client, 1)
    saved["widgets"]["tree"]["visible"] = False
    assert client.put(CABINET, json=saved).status_code == 200
    hidden = client.get(SCENE, headers=HEADERS).json
    assert hidden["season_id"] == 7 and hidden["tree_version"] == after["tree_version"]
    assert client.get(ROOT + "/tree").json["status"] == "active"
    alerts = client.get(EVENTS + "?after_id=0", headers=HEADERS).json
    assert [event["title"] for event in alerts["events"]] == ["Win"]
    assert client.get(EVENTS + "?replay=1", headers=HEADERS).json == alerts
    season.ends_at = moment
    db.session.commit()
    assert client.get(SCENE, headers=HEADERS).json["season_id"] is None
    assert client.get(EVENTS + f"?after_id={alerts['latest_id']}", headers=HEADERS).json["events"] == []


def test_scene_failure_does_not_break_events(client, monkeypatch):
    def unavailable(slug, token):
        from flask import abort
        abort(503)

    monkeypatch.setattr("app.routes.api.live.live_scene", unavailable)
    db.session.add(StreamAlert(streamer_id=1, title="Still live", alert_type="case"))
    db.session.commit()
    assert client.get(SCENE, headers=HEADERS).status_code == 503
    response = client.get(EVENTS + "?after_id=0", headers=HEADERS)
    assert response.status_code == 200
    assert response.json["events"][0]["title"] == "Still live"
