from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest

from app import db
from app.models import AuditLog, ChannelModerator, Season, TreeItem, User
from app.services.winter import now
from test_winter import FIRST, P, S, success, viewer, winter

HIDDEN = S + "/participants/hidden"
BODY = dict(reason=" Проверка завершена ", public_slot_id="a2")


@pytest.fixture
def hidden(app, winter):
    user = viewer(app, 2)
    first = success(user.post(P, json=FIRST))["me"]
    db.session.add(TreeItem(user_id=2, streamer_id=1, design="blue", title="Сапфир"))
    db.session.commit()
    blue = TreeItem.query.filter_by(design="blue").one()
    second = success(user.post(P, json=dict(slot_id="a2", item_id=blue.id, revision=1)))["me"]
    main = second["placements"][-1]["id"]
    success(user.put(S + "/me/main", json=dict(revision=2, placement_id=main)))
    branch, = success(user.get(S + "/tree"))["placements"]
    owner = viewer(app, 1)
    success(owner.post(S + f"/placements/{branch['id']}/hide", json={"reason": "проверка"}))
    return first["participant_id"], first["main_placement_id"]


def test_moderator_panel_follows_selected_channel(app, winter):
    db.session.add(ChannelModerator(streamer_id=2, user_id=4))
    db.session.commit()
    mod = viewer(app, 4)
    path = "/cabinet?tab=moderator&streamer_id="
    active = mod.get(path + "1")
    assert active.status_code == 200
    assert b'data-season="7" data-channel="pine"' in active.data
    assert b'id="winter-search"' in active.data
    assert b'id="studio-reports"' not in active.data
    other = mod.get(path + "2")
    assert other.status_code == 200
    assert b'id="winter-search"' not in other.data


def test_search_permissions(app, client, hidden):
    path = S + "/participants/search"
    assert success(viewer(app, 2).get(S + "/me"))["hidden"]
    assert client.get(path).status_code == 401
    assert viewer(app, 5).get(path + "?q=user").status_code == 403
    mod = viewer(app, 4)
    for q in (" ", "x" * 81, "\x00"):
        assert mod.get(path, query_string={"q": q}).status_code == 422
    assert success(mod.get(path, query_string={"q": "%"}))["participants"] == []
    response = mod.get(path + "?q=USER2")
    assert response.cache_control.private and response.cache_control.no_store
    assert response.json == dict(has_more=False, participants=[
        dict(participant_id=hidden[0], username="user2", display_name=None,
             nickname="user2", hidden=True, branch_id=None)])
    owner = viewer(app, 1)
    success(owner.post(f"{S}/participants/{hidden[0]}/restore", json=BODY))
    assert not success(viewer(app, 2).get(S + "/me"))["hidden"]
    row, = success(owner.get(path + "?q=user"))["participants"]
    assert row["branch_id"] and not row["hidden"]


def test_search_prioritizes_exact_login(app, hidden):
    db.session.get(User, 2).display_name = "user3 fan"
    db.session.commit()
    success(viewer(app, 3).post(P, json=FIRST))
    result = success(viewer(app, 4).get(S + "/participants/search?q=USER3"))
    assert [row["username"] for row in result["participants"]] == ["user3", "user2"]


def test_restore_permissions(app, client, hidden):
    key, original = hidden
    path = f"{S}/participants/{key}/restore"
    outsider = viewer(app, 5)
    assert client.get(HIDDEN).status_code == 401
    assert outsider.get(HIDDEN).status_code == outsider.post(path, json=BODY).status_code == 403
    moderator = viewer(app, 4)
    response = moderator.get(HIDDEN)
    assert response.cache_control.private and response.cache_control.no_store
    assert success(response) == {"participants": [{"participant_id": key, "nickname": "user2"}]}
    for data in (dict(BODY, reason=" "), dict(BODY, public_slot_id="a21"), dict(BODY, user_id=2)):
        assert moderator.post(path, json=data).status_code == 422
    assert client.get(f"{S}/participants/{key}/tree").status_code == 404
    app.config["CSRF_ENABLED"] = True
    assert moderator.post(path, json=BODY).status_code == 403
    with moderator.session_transaction() as session:
        session["_csrf_token"] = "test"
    result = success(moderator.post(path, json=BODY, headers={"X-CSRFToken": "test"}))
    assert result["revision"] == 5 and result["main_placement_id"] == original
    assert success(moderator.get(HIDDEN))["participants"] == []
    tree = success(client.get(S + "/tree"))
    assert tree["participants"] == 1 and tree["version"] == result["version"]
    assert tree["placements"][0]["design"] == "red"
    assert TreeItem.query.count() == 2
    log = AuditLog.query.filter_by(action="tree_restore").one()
    assert log.actor_id == 4 and log.details_json["reason"] == BODY["reason"].strip()


def test_restore_races_for_slot(app, hidden):
    key, _ = hidden
    path = f"{S}/participants/{key}/restore"
    gate = Barrier(2)

    def submit(uid):
        client = viewer(app, uid)
        gate.wait(timeout=10)
        return client.post(path, json=BODY) if uid == 1 else client.post(P, json=dict(FIRST, public_slot_id="a2"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        restored, joined = pool.map(submit, (1, 3))
    assert sorted([restored.status_code, joined.status_code]) == [200, 409]
    owner = viewer(app, 1)
    if restored.status_code == 409:
        assert restored.json["code"] == "slot_taken"
        assert success(owner.get(HIDDEN))["participants"]
        success(owner.post(path, json=dict(BODY, public_slot_id="a1")))
    assert owner.post(path, json=BODY).status_code == 404
    assert AuditLog.query.filter_by(action="tree_restore").count() == 1


def test_restore_closed_and_foreign(app, hidden):
    key, _ = hidden
    db.session.add(Season(id=8, streamer_id=2, starts_at=now() - timedelta(days=1), ends_at=now() + timedelta(days=1)))
    db.session.get(Season, 7).ends_at = now() - timedelta(minutes=1)
    db.session.commit()
    path = f"{S}/participants/{key}/restore"
    assert viewer(app, 5).post(path.replace("pine/seasons/7", "other/seasons/8"), json=BODY).status_code == 404
    assert viewer(app, 1).post(path, json=BODY).json["code"] == "season_closed"


def test_restore_during_pause(app, hidden):
    key, _ = hidden
    season = db.session.get(Season, 7)
    season.paused = True
    season.placements_enabled = False
    db.session.commit()
    owner = viewer(app, 1)
    result = success(owner.post(f"{S}/participants/{key}/restore", json=BODY))
    tree = success(owner.get(S + "/tree"))
    assert tree["status"] == "paused" and not tree["placements_enabled"]
    assert tree["version"] == result["version"]


def test_moderator_search_cyrillic(app, hidden):
    db.session.get(User, 2).display_name = "Ёлка_%ЛЕД"
    db.session.commit()
    mod = viewer(app, 4)
    path = S + "/participants/search"
    result = success(mod.get(path, query_string={"q": "ёлКА_%лед"}))
    assert [p["participant_id"] for p in result["participants"]] == [hidden[0]]
    assert success(mod.get(path, query_string={"q": "ёлка%лед"}))["participants"] == []
