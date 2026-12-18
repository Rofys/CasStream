from app import db
from app.models import TreeItem, TreeParticipant, TreePlacement, User
from test_winter import FIRST, P, S, success, viewer, winter

URL = S + "/participants"


def test_public_participants(app, client, winter):
    assert success(client.get(URL)) == dict(participants=[], total=0, page=1, pages=1)
    assert client.get(URL.replace("pine", "other")).status_code == 404
    for invalid in ("page=-1", "page=0", "page=3.0", "query=%00", "page=2147483648",
                    "query=a&query=b", "page=1&page=2", "query=" + "a"*101, "foo=1"):
        assert client.get(URL + "?" + invalid).status_code == 422
    for i in range(10, 43):
        db.session.add(User(id=i, username=f"user{i}"))
    db.session.flush()
    for i in range(10, 43):
        db.session.add(TreeParticipant(season_id=7, user_id=i, hidden=i == 42,
                                       nickname="Ёлка_%ЛЕД" if i == 10 else f"Ёлка{i}"))
    db.session.commit()
    first = client.get(URL + "?query=ёлКА")
    assert not first.cache_control.private and first.cache_control.no_cache
    assert first.json["total"] == 32 and first.json["pages"] == 2
    assert len(first.json["participants"]) == 30
    assert first.json["participants"][0] == dict(nickname="Ёлка_%ЛЕД", participant_id=1,
        public_tree_number=None, public_slot_id=None, design=None, title=None)
    page2 = success(client.get(URL + "?page=2"))
    assert [row["nickname"] for row in page2["participants"]] == ["Ёлка40", "Ёлка41"]
    assert success(client.get(URL + "?page=3"))["total"] == 32
    assert success(client.get(URL, query_string={"query": "_%лед"}))["total"] == 1
    assert client.get(URL, headers={"If-None-Match":first.headers["ETag"]}).status_code == 304


def test_public_changes_and_private_edits(app, client, winter):
    user = viewer(app, 2)
    state = success(user.post(P, json=FIRST))["me"]
    key = state["main_placement_id"]
    path = P + f"/{key}"
    before = client.get(URL)
    headers = {"If-None-Match": before.headers["ETag"]}
    success(user.patch(path, json=dict(revision=1, slot_id="a3")))
    assert client.get(URL, headers=headers).status_code == 304
    success(user.put(S+"/me/main", json=dict(placement_id=key, revision=2, public_slot_id="a4")))
    assert success(client.get(URL, headers=headers))["participants"][0]["public_slot_id"] == "a4"
    toy = TreeItem(user_id=2, streamer_id=1, design="gold", title="Золото")
    db.session.add(toy)
    db.session.commit()
    success(user.patch(path, json=dict(revision=3, item_id=toy.id)))
    assert success(client.get(URL))["participants"][0]["design"] == "gold"
    success(user.delete(path + "?revision=4"))
    assert success(client.get(URL))["participants"][0]["design"] is None


def test_shared_public_limit(app, client, winter):
    app.config["WINTER_RATE_LIMITS"] = {"public": (1, 60)}
    assert client.get(URL).status_code == 200
    assert client.get(S + "/tree").status_code == 429


def test_unplaced_moderation_and_rejoin(app, client, winter):
    from app.models import AuditLog

    user = viewer(app, 2)
    mod = viewer(app, 4)
    state = success(user.post(P, json=FIRST))["me"]
    key = state["participant_id"]
    path = f"{URL}/{key}"
    reason = {"reason": " test "}
    listing = URL + "/unplaced"
    assert client.get(listing).status_code == 401
    assert user.get(listing).status_code == 403
    assert success(mod.get(listing))["participants"] == []
    assert mod.post(path + "/hide", json=reason).status_code == 409
    success(user.delete(f"{P}/{state['main_placement_id']}?revision=1"))
    response = mod.get(listing)
    assert response.cache_control.no_store and response.cache_control.private
    assert success(response)["participants"] == [dict(participant_id=key, nickname="user2")]
    assert user.post(path + "/hide", json=reason).status_code == 403
    assert mod.post(path + "/hide", json=dict(reason=" ")).status_code == 422
    app.config["CSRF_ENABLED"] = True
    assert mod.post(path + "/hide", json=reason).status_code == 403
    app.config["CSRF_ENABLED"] = False
    success(mod.post(path + "/hide", json=reason))
    assert success(client.get(URL))["total"] == 0
    assert success(mod.get(listing))["participants"] == []
    assert client.get(path + "/tree").status_code == 404
    assert user.post(P, json=dict(FIRST, revision=3)).status_code == 403
    assert AuditLog.query.filter_by(action="tree_hide").one().actor_id == 4
    result = success(viewer(app, 1).post(path + "/restore", json=dict(reason, public_slot_id=None, public_tree_number=1)))
    assert result["branch_id"] is None and result["public_slot_id"] is None
    assert success(client.get(URL))["total"] == 1
    assert success(client.get(S + "/tree"))["placements"] == []
    item = success(user.get(S + "/me"))["items"][0]
    success(user.post(P, json=dict(FIRST, revision=result["revision"], item_id=item["item_id"])))
    assert mod.post(path + "/hide", json=reason).json["code"] == "placement_exists"


def test_public_views_skip_mismatched_items(app, client, winter):
    state = success(viewer(app, 2).post(P, json=FIRST))["me"]
    placement = db.session.get(TreePlacement, state["main_placement_id"])
    for channel, owner in [(2, 2), (1, 3)]:
        item = TreeItem(streamer_id=channel, user_id=owner, design="private", title="Private")
        db.session.add(item)
        db.session.flush()
        placement.item_id = item.id
        db.session.commit()
        row, = success(client.get(URL))["participants"]
        assert row["design"] is None and row["title"] is None
        assert success(client.get(S + "/tree"))["placements"] == []
        assert success(client.get(f"{URL}/{row['participant_id']}/tree"))["placements"] == []
