import pytest

from app import db
from app.models import AuditLog, PilotInvite, User, WinterPilot
from test_tree_shop import BUY, COLLECTION, SHOP, order, store
from test_winter import FIRST, P, S, success, viewer

ADMIN = "/api/admin/winter-pilot"
OWNER = "/api/cabinet/season/pilot"
SETTINGS = dict(version=0, enabled=True, participant_limit=1, season_ids=[7])


@pytest.fixture
def admin(app, store):
    db.session.get(User, 4).global_role = "admin"
    db.session.commit()
    return viewer(app, 4)


def test_admin_and_invites(app, admin, client):
    owner, other, guest = [viewer(app, uid) for uid in (1, 2, 3)]
    assert client.get(ADMIN).status_code == 401
    assert owner.put(ADMIN, json=SETTINGS).status_code == 403
    assert success(admin.get(ADMIN))["version"] == 0
    assert not WinterPilot.query.count()
    app.config["CSRF_ENABLED"] = True
    assert admin.put(ADMIN, json=SETTINGS).status_code == 403
    app.config["CSRF_ENABLED"] = False
    for ids in ([], [7, 7], [True], [90]):
        assert admin.put(ADMIN, json=dict(SETTINGS, season_ids=ids)).status_code == 422
    assert success(admin.put(ADMIN, json=SETTINGS))["version"] == 1
    assert admin.put(ADMIN, json=SETTINGS).status_code == 409
    assert other.get(OWNER + "?season_id=7").status_code == 404
    assert guest.get(OWNER + "?season_id=7").status_code == 403
    assert success(owner.get(OWNER + "?season_id=7"))["invite_only"]
    data = dict(season_id=7, version=1, add_logins=["User3"])
    assert owner.patch(OWNER, json=dict(data, add_logins=["user3", "missing"])).status_code == 422
    assert not PilotInvite.query.count()
    assert success(owner.patch(OWNER, json=data))["invites"] == [dict(user_id=3, login="user3")]
    assert owner.patch(OWNER, json=data).status_code == 409
    assert AuditLog.query.filter_by(action="pilot_access").count() == 1
    success(guest.post(P, json=FIRST))
    assert success(guest.get(COLLECTION))["badges"][-1]["rank"] == 1
    stats = success(admin.get(ADMIN))
    assert stats["participants"] == stats["badges"] == 1
    success(admin.put(ADMIN, json=dict(SETTINGS, version=stats["version"], enabled=False, season_ids=[])))
    assert not PilotInvite.query.count()
    assert "first_tester" in success(guest.get(S + "/me"))["achievements"]


def test_purchase_and_visit_gate(app, admin):
    owner, guest = viewer(app, 1), viewer(app, 3)
    success(admin.put(ADMIN, json=SETTINGS))
    assert guest.post(S + "/visit").status_code == 403
    state = success(guest.get(S + "/me"))
    assert state["actions"] == [] and state["pilot"]["code"] == "pilot_restricted"
    data = order()
    assert guest.post(BUY, json=data).status_code == 403
    catalog = success(guest.get(SHOP))
    assert catalog["balance"] == 850 and [o["offer_id"] for o in catalog["offers"]] == [10]
    updated = success(owner.patch(OWNER, json=dict(season_id=7, version=1, add_logins=["user3"])))
    success(guest.post(S + "/visit"))
    receipt = success(guest.post(BUY, json=data))
    success(owner.patch(OWNER, json=dict(season_id=7, version=updated["version"], remove_ids=[3])))
    assert guest.post(P, json=FIRST).status_code == 403
    assert success(guest.post(BUY, json=data)) == receipt
    assert success(guest.post(BUY, json=dict(order(), offer_id=10, expected_price=50)))["balance"] == 600
