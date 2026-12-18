from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest

from app import db
from app.models import Season, Streamer, TreeBranch, TreeItem, User
from app.services.winter import now
from test_winter import FIRST, P, S, conflict, success, viewer, winter

CONTROL = "/api/cabinet/season/controls"
TREE = S + "/tree"


@pytest.fixture
def owner(app, winter):
    return viewer(app, 1)


def controls(owner):
    return success(owner.get(CONTROL + "?season_id=7"))


def resize(owner, capacity, version=None, **fields):
    if version is None:
        version = controls(owner)["version"]
    return owner.patch(CONTROL, json=dict(version=version, season_id=7, capacity=capacity, **fields))


def test_capacity_bounds_and_archive(owner):
    before = controls(owner)
    assert before["capacity"] == 20
    for invalid in (True, 0, 2001, None, 5.5, "21"):
        assert resize(owner, invalid).status_code == 422
    assert controls(owner) == before
    initial = owner.get(TREE)
    assert success(resize(owner, 2000))["capacity"] == 2000
    changed = success(owner.get(TREE, headers={"If-None-Match": initial.headers["ETag"]}))
    assert changed["version"] > initial.json["version"]
    assert changed["tree_count"] == len(changed["trees"]) == 100
    assert len(success(owner.get(TREE + "?tree=100"))["slots"]) == 20
    conflict(resize(owner, 30, before["version"]), "controls_changed")
    assert success(resize(owner, 1))["capacity"] == 1
    db.session.get(Season, 7).ends_at = now() - timedelta(minutes=1)
    db.session.commit()
    conflict(resize(owner, 2), "season_closed")
    assert controls(owner)["capacity"] == 1


def test_pages_legacy_and_move(app, owner):
    success(resize(owner, 41))
    for page in (0, -1, "1.5", "abc", "1&tree=2"):
        assert owner.get(f"{TREE}?tree={page}").status_code == 422
    for page in (4, 100):
        assert owner.get(f"{TREE}?tree={page}").status_code == 404
    user = viewer(app)
    me = success(user.post(P, json=FIRST))["me"]
    assert me["public_tree_number"] == 1
    first = success(owner.get(TREE))
    assert first == success(owner.get(TREE + "?tree=1"))
    assert first["capacity"] == 41 and first["tree_number"] == 1 and first["tree_count"] == 3
    assert first["trees"] == [
        dict(tree_number=1, capacity=20, occupied=1),
        dict(tree_number=2, capacity=20, occupied=0),
        dict(tree_number=3, capacity=1, occupied=0),
    ]
    branch, = first["placements"]
    move = dict(revision=me["revision"], placement_id=me["main_placement_id"],
                public_tree_number=3, public_slot_id="a1")
    moved = success(user.put(S + "/me/main", json=move))["me"]
    assert moved["public_tree_number"] == 3 and moved["public_slot_id"] == "a1"
    assert not success(owner.get(TREE))["placements"]
    last = success(owner.get(TREE + "?tree=3"))
    assert last["tree_number"] == 3 and len(last["slots"]) == 1
    assert last["placements"][0]["id"] == branch["id"]
    assert TreeBranch.query.count() == last["participants"] == 1
    before = controls(owner)
    conflict(resize(owner, 40, paused=True), "capacity_in_use")
    assert controls(owner) == before
    assert success(owner.get(TREE + "?tree=3")) == last
    assert success(viewer(app, 3).post(P, json=FIRST))["me"]["public_tree_number"] == 1


def test_suggestion_auto_and_full(app, owner):
    success(resize(owner, 21))
    db.session.add_all(User(id=i, username=f"guest{i}") for i in range(10, 30))
    db.session.commit()
    for slot in range(1, 21):
        success(viewer(app, slot + 9).post(P, json=dict(FIRST, public_slot_id=f"a{slot}")))
    user = viewer(app)
    busy = user.post(P, json=FIRST)
    conflict(busy, "slot_taken")
    assert busy.json["suggested_tree_number"] == 2 and busy.json["suggested_slot_id"] == "a1"
    me = success(user.post(P, json=dict(FIRST, public_slot_id=None)))["me"]
    assert me["public_tree_number"] == 2 and me["public_slot_id"] == "a1"
    other = viewer(app, 3)
    conflict(other.post(P, json=FIRST), "tree_full")
    conflict(other.post(P, json=dict(FIRST, public_slot_id=None)), "tree_full")
    assert success(other.get(S + "/me"))["free_available"]


def test_hide_restore_and_shrink(app, owner):
    success(resize(owner, 22))
    user = viewer(app)
    data = dict(FIRST, public_tree_number=2, public_slot_id="a2")
    me = success(user.post(P, json=data))["me"]
    conflict(resize(owner, 21), "capacity_in_use")
    branch, = success(owner.get(TREE + "?tree=2"))["placements"]
    success(owner.post(f"{S}/placements/{branch['id']}/hide", json={"reason": "test"}))
    success(resize(owner, 21))
    success(viewer(app, 3).post(P, json=dict(FIRST, public_tree_number=2)))
    restore = f"{S}/participants/{me['participant_id']}/restore"
    body = dict(public_tree_number=2, public_slot_id="a1", reason="ok")
    conflict(owner.post(restore, json=body), "slot_taken")
    assert user.get(restore.removesuffix("restore") + "tree").status_code == 404
    success(resize(owner, 22))
    success(owner.post(restore, json=dict(body, public_slot_id="a2")))
    restored = success(user.get(S + "/me"))
    assert restored["public_tree_number"] == 2 and restored["public_slot_id"] == "a2"
    assert success(owner.get(TREE + "?tree=2"))["trees"][1]["occupied"] == 2


@pytest.mark.parametrize("automatic", [True, False])
def test_parallel_claims(app, owner, automatic):
    success(resize(owner, 1 if automatic else 21))
    data = dict(FIRST, public_slot_id=None) if automatic else dict(FIRST, public_tree_number=2)
    barrier = Barrier(2)

    def submit(uid):
        user = viewer(app, uid)
        barrier.wait(timeout=10)
        return user.post(P, json=data)

    with ThreadPoolExecutor(max_workers=2) as pool:
        ok, busy = sorted(pool.map(submit, [2, 3]), key=lambda r: r.status_code)
    success(ok)
    conflict(busy, "tree_full" if automatic else "slot_taken")
    assert TreeBranch.query.count() == TreeItem.query.count() == 1


def test_resize_serializes_with_last_tree_claim(app, owner):
    state = success(resize(owner, 21))
    barrier = Barrier(2)

    def submit(uid):
        client = viewer(app, uid)
        barrier.wait(timeout=10)
        if uid == 1:
            return resize(client, 20, state["version"])
        return client.post(P, json=dict(FIRST, public_tree_number=2))

    with ThreadPoolExecutor(max_workers=2) as pool:
        shrink, claim = pool.map(submit, [1, 2])
    db.session.remove()
    if shrink.status_code == 200:
        assert claim.status_code == 422
        assert controls(owner)["capacity"] == 20
        assert TreeBranch.query.count() == TreeItem.query.count() == 0
    else:
        conflict(shrink, "capacity_in_use")
        assert success(claim)["me"]["public_tree_number"] == 2
        assert controls(owner)["capacity"] == 21
        assert TreeBranch.query.count() == TreeItem.query.count() == 1


def test_invalid_tree_and_partial_last_page_leave_no_grant(app, owner):
    success(resize(owner, 21))
    user = viewer(app)
    for tree, slot in [(True, "a1"), (0, "a1"), (3, None), (2, "a2")]:
        data = dict(FIRST, public_tree_number=tree, public_slot_id=slot)
        assert user.post(P, json=data).status_code == 422
    assert TreeBranch.query.count() == TreeItem.query.count() == 0
    me = success(user.get(S + "/me"))
    assert me["public_tree_number"] is None and me["free_available"]


def test_obs_and_stats_follow_grove(app, owner):
    db.session.get(Streamer, 1).overlay_token = "grove-fixture"
    db.session.commit()
    scene = "/api/overlay/pine/scene"
    headers = {"X-Overlay-Token": "grove-fixture"}
    before = success(owner.get(scene, headers=headers))
    assert before["tree_count"] == 1
    success(resize(owner, 21))
    success(viewer(app).post(P, json=FIRST))
    success(viewer(app, 3).post(P, json=dict(FIRST, public_tree_number=2)))
    tree = success(owner.get(TREE + "?tree=2"))
    obs = success(owner.get(scene, headers=headers))
    stats = success(owner.get("/api/cabinet/season/stats?season_id=7"))
    assert obs["tree_count"] == stats["tree_count"] == 2
    assert obs["tree_version"] == stats["tree_version"] == tree["version"] > before["tree_version"]
    assert stats["capacity"] == 21 and stats["occupied"] == 2
    assert stats["trees"] == tree["trees"]
    assert [t["occupied"] for t in tree["trees"]] == [1, 1]
