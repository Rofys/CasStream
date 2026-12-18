from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest

from app import db
from app.models import (PilotBadge, PilotInvite, PilotSeason, Season, TreeBranch,
                        TreeItem, TreeParticipant, User, WinterPilot)
from app.services.winter import now
from test_winter import FIRST, P, S, conflict, success, viewer, winter

OTHER = "/api/channels/other/seasons/8/me/placements"


@pytest.fixture
def pilot(winter):
    db.session.add(Season(id=8, streamer_id=2, starts_at=now() - timedelta(days=1),
                          ends_at=now() + timedelta(days=1)))
    db.session.add(WinterPilot(id=1, enabled=True, participant_limit=100))
    db.session.flush()
    db.session.add_all([PilotSeason(season_id=7, invite_only=False),
                        PilotSeason(season_id=8, invite_only=False)])
    db.session.commit()


def race(app, accounts):
    gate = Barrier(2)

    def join(pair):
        uid, url = pair
        client = viewer(app, uid)
        gate.wait(timeout=10)
        return client.post(url, json=dict(FIRST, public_slot_id="a20"))

    with ThreadPoolExecutor(max_workers=2) as pool:
        return list(pool.map(join, zip(accounts, [P, OTHER])))


def assert_busy(response, code):
    assert response.status_code == 429 and response.json["code"] == code
    assert int(response.headers["Retry-After"]) > 0


def test_invite_scope_and_owner(app, client, pilot):
    db.session.get(PilotSeason, 7).invite_only = True
    db.session.get(PilotSeason, 8).invite_only = True
    db.session.add(PilotInvite(season_id=7, user_id=2))
    db.session.commit()
    assert client.get(S + "/tree").status_code == 200
    assert client.post(P, json=FIRST).status_code == 401
    for uid, path in [(3, P), (2, OTHER)]:
        rejected = viewer(app, uid).post(path, json=FIRST)
        assert rejected.status_code == 403 and rejected.json["code"] == "pilot_restricted"
    assert TreeParticipant.query.count() == PilotBadge.query.count() == 0
    app.config["CSRF_ENABLED"] = True
    assert viewer(app, 2).post(P, json=FIRST).status_code == 403
    app.config["CSRF_ENABLED"] = False
    success(viewer(app, 2).post(P, json=FIRST))
    success(viewer(app, 1).post(P, json=dict(FIRST, public_slot_id="a2")))


def test_unlisted_season_and_pilot_off(app, pilot):
    PilotSeason.query.filter_by(season_id=8).delete()
    db.session.commit()
    client = viewer(app, 3)
    denied = client.post(OTHER, json=FIRST)
    assert denied.status_code == 403 and denied.json["code"] == "pilot_restricted"
    db.session.get(WinterPilot, 1).enabled = False
    db.session.commit()
    success(client.post(OTHER, json=FIRST))
    success(client.post(P, json=FIRST))
    assert PilotBadge.query.count() == 0


def test_global_capacity_and_expiry(app, pilot):
    db.session.get(WinterPilot, 1).participant_limit = 1
    db.session.commit()
    results = race(app, [2, 3])
    ok, full = sorted(results, key=lambda result: result.status_code)
    success(ok)
    assert_busy(full, "pilot_full")
    assert TreeParticipant.query.count() == TreeItem.query.count() == PilotBadge.query.count() == 1
    winner = TreeParticipant.query.one()
    season = db.session.get(Season, winner.season_id)
    season.ends_at = now() - timedelta(minutes=1)
    db.session.commit()
    success(viewer(app, 5 - winner.user_id).post(OTHER if winner.season_id == 7 else P, json=FIRST))
    assert PilotBadge.query.count() == 2


def test_one_user_two_channels_one_badge_and_place(app, pilot):
    db.session.get(WinterPilot, 1).participant_limit = 1
    db.session.commit()
    for response in race(app, [2, 2]):
        success(response)
    assert TreeParticipant.query.count() == 2
    assert PilotBadge.query.one().rank == 1
    assert_busy(viewer(app, 3).post(P, json=FIRST), "pilot_full")


def test_twentieth_badge_and_retry(app, pilot):
    db.session.add_all(User(id=i, username=f"tester{i}") for i in range(10, 29))
    db.session.commit()
    for i in range(1, 20):
        success(viewer(app, i + 9).post(P, json=dict(FIRST, public_slot_id=f"a{i}")))
    for response in race(app, [2, 3]):
        success(response)
    badges = PilotBadge.query.order_by(PilotBadge.rank).all()
    assert [b.rank for b in badges] == list(range(1, 21))
    assert TreeParticipant.query.count() == 21
    for uid, path in [(2, P), (3, OTHER)]:
        client = viewer(app, uid)
        state = success(client.get(path.removesuffix("/placements")))
        assert ("first_tester" in state["achievements"]) == (uid == badges[-1].user_id)
        conflict(client.post(path, json=FIRST), "revision_changed")
    assert PilotBadge.query.count() == 20


def test_overload_protects_new_admissions(app, pilot, monkeypatch):
    user = viewer(app)
    state = success(user.post(P, json=FIRST))["me"]
    with monkeypatch.context() as patch:
        patch.setitem(app.extensions, "winter_monitor", lambda slug: {"overloaded": True})
        assert_busy(viewer(app, 3).post(P, json=dict(FIRST, public_slot_id="a2")), "pilot_overloaded")
        assert TreeBranch.query.count() == TreeParticipant.query.count() == TreeItem.query.count() == 1
        assert PilotBadge.query.count() == 1
        success(user.patch(f"{P}/{state['main_placement_id']}", json=dict(revision=1, slot_id="a3")))
        assert user.get(S + "/tree").status_code == 200
    success(viewer(app, 3).post(P, json=dict(FIRST, public_slot_id="a2")))


def test_rollback_does_not_consume_rank_or_capacity(app, pilot):
    db.session.get(WinterPilot, 1).participant_limit = 2
    db.session.commit()
    success(viewer(app, 2).post(P, json=FIRST))
    conflict(viewer(app, 3).post(P, json=FIRST), "slot_taken")
    assert PilotBadge.query.count() == TreeParticipant.query.count() == 1
    success(viewer(app, 4).post(OTHER, json=FIRST))
    assert PilotBadge.query.filter_by(rank=2).one().user_id == 4


def test_failure_after_badge_insert_is_atomic(app, pilot, monkeypatch):
    from app.routes import winter as routes
    from app.services.winter import WinterError

    def interrupt(person):
        assert PilotBadge.query.one().rank == 1
        raise WinterError(503, "unavailable", "Повторите позже.")

    user = viewer(app, 2)
    with monkeypatch.context() as patch:
        patch.setattr(routes, "viewer_state", interrupt)
        assert user.post(P, json=FIRST).status_code == 503
    assert PilotBadge.query.count() == TreeParticipant.query.count() == TreeBranch.query.count() == 0
    assert TreeItem.query.count() == 0
    success(user.post(P, json=FIRST))
    assert PilotBadge.query.one().rank == 1
