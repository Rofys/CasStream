from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest

from app import db
from app.models import AuditLog, ChannelModerator, Season, Streamer, TreeItem, TreeParticipant, User
from app.utils.time import utcnow


S = "/api/channels/pine/seasons/7"
P = S + "/me/placements"
FIRST = {"revision": 0, "item_id": None, "slot_id": "a1", "public_slot_id": "a1"}


@pytest.fixture(autouse=True)
def winter(app):
    now = utcnow().replace(tzinfo=None)
    db.session.add_all(User(id=i, username=f"user{i}") for i in range(1, 6))
    db.session.flush()
    db.session.add_all([Streamer(id=1, user_id=1, slug="pine"),
                        Streamer(id=2, user_id=5, slug="other")])
    db.session.flush()
    db.session.add(ChannelModerator(streamer_id=1, user_id=4))
    db.session.add(Season(id=7, streamer_id=1, starts_at=now - timedelta(days=1),
                          ends_at=now + timedelta(days=1)))
    db.session.commit()


def viewer(app, uid=2):
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(user_id=uid, sv=1, login_at=int(utcnow().timestamp()))
    return client


def success(response):
    assert response.status_code == 200, response.get_data(as_text=True)
    return response.get_json()


def conflict(response, code):
    assert response.status_code == 409
    assert response.json["code"] == code


def test_public_and_personal_access(app, client):
    assert client.get(S + "/me").status_code == 401
    assert client.get(S.replace("pine", "other") + "/tree").status_code == 404
    initial = client.get(S + "/tree")
    assert len(success(initial)["slots"]) == 20
    headers = {"If-None-Match": initial.headers["ETag"]}
    assert client.get(S + "/tree", headers=headers).status_code == 304
    user = viewer(app)
    me = user.get(S + "/me")
    assert success(me)["revision"] == 0
    assert me.cache_control.private and me.cache_control.no_store
    app.config["CSRF_ENABLED"] = True
    assert user.post(P, json=FIRST).status_code == 403
    with user.session_transaction() as session:
        session["_csrf_token"] = "winter-test"
    result = success(user.post(P, json=FIRST, headers={"X-CSRFToken": "winter-test"}))
    public = success(client.get(S + "/tree", headers=headers))
    branch, = public["placements"]
    assert branch["design"] == "red"
    assert branch["participant_id"] == result["me"]["participant_id"]
    personal = success(client.get(f"{S}/participants/{branch['participant_id']}/tree"))
    placement, = personal["placements"]
    assert set(placement) == {"id", "slot_id", "design", "title"}
    assert placement["id"] == branch["main_placement_id"]
    for obj in [public, branch, personal]:
        assert not {"user_id", "wallet", "items", "item_id"}.intersection(obj)


def test_competing_for_branch(app):
    barrier = Barrier(2)

    def place(uid):
        user = viewer(app, uid)
        barrier.wait(timeout=10)
        return uid, user.post(P, json=FIRST)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = sorted(pool.map(place, (2, 3)), key=lambda pair: pair[1].status_code)
    (winner, ok), (loser, busy) = results
    success(ok)
    conflict(busy, "slot_taken")
    assert busy.json["scope"] == "public"
    assert TreeItem.query.count() == TreeParticipant.query.count() == 1
    conflict(viewer(app, winner).post(P, json=FIRST), "revision_changed")
    second = viewer(app, loser)
    assert success(second.get(S + "/me"))["free_available"]
    success(second.post(P, json=dict(FIRST, public_slot_id="a2")))
    tree = success(second.get(S + "/tree"))
    assert tree["participants"] == len(tree["placements"]) == 2
    assert TreeItem.query.count() == 2


def test_main_move_replace_limit_and_remove(app):
    user = viewer(app)
    for i, design in enumerate(["penguin", "gingerbread", "amethyst", "blue", "green"], 10):
        db.session.add(TreeItem(id=i, streamer_id=1, user_id=2, design=design, title=design))
    db.session.commit()
    first = success(user.post(P, json=FIRST))["me"]
    main = first["main_placement_id"]
    branch, = success(user.get(S + "/tree"))["placements"]
    for i in range(1, 5):
        me = success(user.post(P, json={"revision": i, "item_id": i + 9,
                                        "slot_id": f"a{i+1}"}))["me"]
    conflict(user.post(P, json={"revision": 5, "item_id": 14, "slot_id": "a6"}), "placement_limit")
    second = next(p["id"] for p in me["placements"] if p["item_id"] == 10)
    path = f"{P}/{second}"
    before = success(user.get(S + "/tree"))
    conflict(user.patch(path, json={"revision": 5, "slot_id": "a1"}), "slot_taken")
    success(user.patch(path, json={"revision": 5, "slot_id": "a6"}))
    success(user.patch(path, json={"revision": 6, "item_id": 14}))
    assert success(user.get(S + "/tree"))["version"] == before["version"]
    success(user.put(S + "/me/main", json={"revision": 7, "placement_id": second}))
    updated, = success(user.get(S + "/tree"))["placements"]
    assert updated["id"] == branch["id"]
    assert updated["design"] == "green"
    me = success(user.delete(path + "?revision=8"))["me"]
    assert me["main_placement_id"] == main
    for p in list(me["placements"]):
        me = success(user.delete(f"{P}/{p['id']}?revision={me['revision']}"))["me"]
    assert me["public_slot_id"] is None and not me["free_available"]
    assert len(me["items"]) == 6
    public = success(user.get(S + "/tree"))
    assert public["participants"] == 1 and not public["placements"]
    success(user.post(P, json=dict(FIRST, revision=me["revision"], item_id=14)))


@pytest.mark.parametrize("moderator", [1, 4])
def test_hide_and_reuse(app, moderator):
    user, stranger = viewer(app), viewer(app, 3)
    me = success(user.post(P, json=FIRST))["me"]
    branch, = success(user.get(S + "/tree"))["placements"]
    hide = f"{S}/placements/{branch['id']}/hide"
    reason = {"reason": "Нарушение правил"}
    assert stranger.post(hide, json=reason).status_code == 403
    owner = viewer(app, moderator)
    assert owner.post(hide, json={"reason": " "}).status_code in (400, 422)
    assert success(owner.post(hide, json=reason))["hidden"]
    audit = AuditLog.query.filter_by(action="tree_hide").one()
    assert audit.actor_id == moderator and audit.details_json["reason"] == reason["reason"]
    assert stranger.get(f"{S}/participants/{me['participant_id']}/tree").status_code == 404
    assert user.post(P, json=dict(FIRST, revision=1)).status_code == 403
    success(stranger.post(P, json=FIRST))


def test_archive_and_next_season(app):
    user = viewer(app)
    me = success(user.post(P, json=FIRST))["me"]
    tree = user.get(S + "/tree")
    now = utcnow().replace(tzinfo=None)
    db.session.get(Season, 7).ends_at = now - timedelta(minutes=1)
    db.session.add(Season(id=8, streamer_id=1, starts_at=now, ends_at=now + timedelta(days=1)))
    db.session.commit()
    archived = success(user.get(S + "/tree", headers={"If-None-Match": tree.headers["ETag"]}))
    assert archived["status"] == "closed" and archived["version"] > tree.json["version"]
    conflict(user.delete(f"{P}/{me['main_placement_id']}?revision=1"), "season_closed")
    success(user.post(P.replace("/7/", "/8/"), json=FIRST))
    assert TreeItem.query.count() == 1
    assert success(user.get(S + "/tree")) == archived


def test_cannot_use_foreign_item_or_placement(app):
    user, other = viewer(app), viewer(app, 3)
    first = success(user.post(P, json=FIRST))["me"]
    second = success(other.post(P, json=dict(FIRST, public_slot_id="a2")))["me"]
    path = f"{P}/{first['main_placement_id']}"
    assert other.delete(path + "?revision=1").status_code in (403, 404)
    assert other.patch(path, json={"revision": 1, "slot_id": "a3"}).status_code in (403, 404)
    item = first["placements"][0]["item_id"]
    assert other.post(P, json={"revision": 1, "slot_id": "a3", "item_id": item}).status_code in (403, 404)
    conflict(user.put(S + "/me/main", json={
        "placement_id": first["main_placement_id"], "revision": 1, "public_slot_id": "a2",
    }), "slot_taken")
    assert success(user.get(S + "/me")) == first
    assert success(other.get(S + "/me")) == second


def test_full_tree_keeps_personal_moves_available(app):
    db.session.add_all(User(id=i, username=f"user{i}") for i in range(10, 31))
    db.session.commit()
    for i in range(20):
        success(viewer(app, i + 10).post(P, json=dict(FIRST, public_slot_id=f"a{i+1}")))
    last = viewer(app, 30)
    conflict(last.post(P, json=FIRST), "tree_full")
    assert success(last.get(S + "/me"))["free_available"]
    user = viewer(app, 10)
    me = success(user.get(S + "/me"))
    path = f"{P}/{me['main_placement_id']}"
    success(user.patch(path, json={"revision": 1, "slot_id": "a2"}))
    assert success(user.get(S + "/tree"))["participants"] == 20


def test_same_revision_has_one_winner(app):
    barrier = Barrier(2)

    def place(slot):
        user = viewer(app)
        barrier.wait(timeout=10)
        return user.post(P, json=dict(FIRST, public_slot_id=slot))

    with ThreadPoolExecutor(max_workers=2) as pool:
        ok, stale = sorted(pool.map(place, ("a1", "a2")), key=lambda r: r.status_code)
    success(ok)
    conflict(stale, "revision_changed")
    assert TreeItem.query.count() == TreeParticipant.query.count() == 1
    assert success(viewer(app).get(S + "/me"))["revision"] == 1


def test_invalid_input_leaves_no_grant(app):
    user = viewer(app)
    for values in [{"revision": False}, {"slot_id": "a21"}, {"public_slot_id": []},
                   {"item_id": True}, {"user_id": 3}]:
        assert user.post(P, json=dict(FIRST, **values)).status_code == 422
    assert TreeItem.query.count() == TreeParticipant.query.count() == 0
    assert success(user.get(S + "/me"))["revision"] == 0


def test_goals_and_hidden_participation(app):
    season = db.session.get(Season, 7)
    season.goals = [{"threshold": 1, "reward": "lights"}]
    db.session.commit()
    user = viewer(app)
    assert not success(user.get(S + "/tree"))["goals"][0]["reached"]
    success(user.post(P, json=FIRST))
    tree = success(user.get(S + "/tree"))
    assert tree["goals"][0]["reached"]
    key = tree["placements"][0]["id"]
    success(viewer(app, 1).post(f"{S}/placements/{key}/hide", json={"reason": "spam"}))
    after = success(user.get(S + "/tree"))
    assert after["goals"] == tree["goals"]
    assert after["placements"] == [] and after["participants"] == 1


def test_large_ids_and_csrf_errors(app):
    user = viewer(app)
    oversized = 10**30
    assert user.get(f"{S}/participants/{oversized}/tree").status_code == 404
    assert user.post(f"{S}/placements/{oversized}/hide").status_code == 404
    app.config["CSRF_ENABLED"] = True
    assert user.post(P, json=FIRST).json["code"] == "csrf_failed"


def test_concurrent_souvenirs_badges_and_late_join(app):
    season = db.session.get(Season, 7)
    season.goals = [{"threshold": 1, "reward": "lights"}, {"threshold": 2, "reward": "souvenir"}]
    db.session.commit()
    barrier = Barrier(2)

    def enter(uid):
        user = viewer(app, uid)
        barrier.wait(timeout=10)
        return user.post(P, json=dict(FIRST, public_slot_id=f"a{uid}"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        for response in pool.map(enter, (2, 3)):
            assert success(response)["me"]["achievements"] == ["participant"]
    assert TreeItem.query.filter_by(source="reward").count() == 2
    late = viewer(app, 4)
    conflict(late.post(P, json=dict(FIRST, public_slot_id="a2")), "slot_taken")
    collection = "/api/channels/pine/collection"
    assert success(late.get(collection)) == {"badges": [], "items": []}
    state = success(late.post(P, json=FIRST))["me"]
    reward = next(i for i in state["items"] if i["design"] == "souvenir_7")
    placement = state["main_placement_id"]
    success(late.delete(f"{P}/{placement}?revision=1"))
    success(late.post(P, json=dict(FIRST, item_id=reward["item_id"], revision=2)))
    for uid in (2, 3, 4):
        result = success(viewer(app, uid).get(collection + "?season_id=7"))
        assert sorted(i["source"] for i in result["items"]) == ["free", "reward"]
        badge, = result["badges"]
        assert badge["channel"] == "pine" and badge["season_id"] == 7
        assert badge["acquired_at"].endswith("Z")
    assert late.get(collection + "?season_id=999").status_code == 404
    assert not success(late.get("/api/channels/other/collection"))["badges"]
    TreeItem.query.filter_by(source="reward", user_id=2).delete()
    db.session.commit()
    for expected in (1, 0):
        result = app.test_cli_runner().invoke(args=["tree-rewards", "7"])
        assert result.exit_code == 0 and result.output.strip().endswith(str(expected))
    assert TreeItem.query.filter_by(source="reward").count() == 3


def test_explicit_shop_pricing(app):
    user = viewer(app)
    shop = "/api/channels/pine/shop"
    runner = app.test_cli_runner()
    args = ["tree-offer", "pine", "penguin", "--season-id", "7"]
    assert not success(user.get(shop))["offers"]
    assert runner.invoke(args=args).exit_code != 0
    assert runner.invoke(args=["tree-offer", "other", "penguin", "--season-id", "7",
                               "--price", "200"]).exit_code != 0
    for price in (200, 225):
        assert runner.invoke(args=args + ["--price", str(price)]).exit_code == 0
        offer, = success(user.get(shop))["offers"]
        assert offer["price"] == price and offer["design"] == "penguin"
    assert runner.invoke(args=args + ["--disable"]).exit_code == 0
    assert not success(user.get(shop))["offers"]


def test_reward_failure_keeps_placement_retryable(app, monkeypatch):
    from app.services import winter

    season = db.session.get(Season, 7)
    season.goals = [{"threshold": 1, "reward": "souvenir"}]
    db.session.commit()
    grant = winter.grant_souvenirs

    def fail_after_grant(locked, newcomer_id):
        assert grant(locked, newcomer_id) == 1
        raise winter.WinterError(503, "unavailable", "Повторите позже.")

    user = viewer(app)
    with monkeypatch.context() as patch:
        patch.setattr(winter, "grant_souvenirs", fail_after_grant)
        assert user.post(P, json=FIRST).status_code == 503
    assert TreeItem.query.count() == TreeParticipant.query.count() == 0
    assert success(user.get(S + "/tree"))["placements"] == []
    assert len(success(user.post(P, json=FIRST))["me"]["items"]) == 2


def test_purchase_to_placement(app):
    from app.models import Wallet

    db.session.add(Wallet(streamer_id=1, user_id=2, balance=850))
    db.session.commit()
    runner = app.test_cli_runner()
    assert runner.invoke(args=["tree-offer", "pine", "penguin", "--price", "200"]).exit_code == 0
    user = viewer(app)
    root = "/api/channels/pine"
    assert "buy" in success(user.get(S + "/me"))["actions"]
    offer, = success(user.get(root + "/shop"))["offers"]
    order = dict(offer_id=offer["offer_id"], expected_price=200, request_id="6ff30b9b-0339-4ef9-95cc-6c1ac772cbfb")
    app.config["CSRF_ENABLED"] = True
    assert user.post(root + "/purchases", json=order).json["code"] == "csrf_failed"
    with user.session_transaction() as session:
        session["_csrf_token"] = "shop-test"
    headers = {"X-CSRFToken": "shop-test"}
    bought = success(user.post(root + "/purchases", json=order, headers=headers))
    assert bought["balance"] == 650
    assert not success(user.get(S + "/tree"))["participants"]
    body = dict(FIRST, item_id=bought["item"]["item_id"])
    me = success(user.post(P, json=body, headers=headers))["me"]
    assert me["free_available"] and "buy" not in me["actions"]
    assert success(user.get(S + "/tree"))["placements"][0]["design"] == "penguin"
    assert Wallet.query.one().balance == 650
