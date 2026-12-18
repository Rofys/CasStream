from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier

import pytest

from app import db
from app.models import (AuditLog, ChannelModerator, Season, Streamer, Transaction,
                        TreeItem, TreeOffer, TreeReceipt, Wallet)
from app.services.winter import now
from test_tree_shop import BUY, SHOP, order, store, viewer

URL = "/api/cabinet/shop"
NEW = dict(design="gold", season_id=7, price=100, enabled=True)
PENGUIN = dict(design="penguin", season_id=7)


@pytest.fixture
def owner(app, store):
    return viewer(app, 1)


def save(owner, *offers, version=None):
    if version is None:
        version = owner.get(URL).json["version"]
    return owner.patch(URL, json=dict(version=version, offers=list(offers)))


def test_owner_and_csrf(app, owner, client):
    db.session.add(ChannelModerator(streamer_id=1, user_id=4))
    db.session.commit()
    assert client.get(URL).status_code == 401
    result = owner.get(URL)
    assert result.cache_control.private and result.cache_control.no_store
    assert result.json["currency"]["symbol"] == "★"
    assert [item["design"] for item in result.json["designs"]] == [
        "blue", "gold", "gingerbread", "penguin", "amethyst"]
    assert len(result.json["offers"]) == 2
    assert result.json["seasons"][0]["season_id"] == 7
    for uid in (3, 4):
        user = viewer(app, uid)
        assert user.get(URL).status_code == 403
        assert save(user, NEW, version=result.json["version"]).status_code == 403
    other = viewer(app, 2)
    assert save(other, NEW).status_code == 404
    assert save(other, NEW, version=result.json["version"]).json["code"] == "catalog_changed"
    app.config["CSRF_ENABLED"] = True
    assert save(owner, NEW).json["code"] == "csrf_failed"
    with owner.session_transaction() as session:
        session["_csrf_token"] = "shop-fixture"
    body = dict(version=result.json["version"], offers=[NEW])
    response = owner.patch(URL, json=body, headers={"X-CSRFToken": "shop-fixture"})
    assert response.status_code == 200
    assert response.json == owner.get(URL).json


def test_price_confirmation_and_existing_receipt(app, owner):
    user = viewer(app, 3)
    assert save(owner, dict(PENGUIN, price=230)).status_code == 200
    assert user.post(BUY, json=order()).json["code"] == "price_changed"
    assert Wallet.query.one().balance == 850
    data = dict(order(), expected_price=230)
    receipt = user.post(BUY, json=data)
    assert receipt.json["balance"] == 620
    disabled = save(owner, dict(PENGUIN, enabled=False, price=300))
    assert disabled.status_code == 200
    assert user.post(BUY, json=order()).json["code"] == "offer_inactive"
    assert user.post(BUY, json=data).json == receipt.json
    assert TreeItem.query.count() == TreeReceipt.query.count() == Transaction.query.count() == 1
    assert save(owner, dict(PENGUIN, enabled=True)).status_code == 200
    row, = user.get(SHOP + "?season_id=7").json["offers"]
    assert row["offer_id"] == 9 and row["owned"] and row["price"] == 300
    logs = AuditLog.query.filter_by(action="tree_catalog_edit").order_by(AuditLog.id).all()
    assert len(logs) == 3 and logs[0].actor_id == 1
    assert logs[0].details_json["before"][0]["price"] == 200
    assert logs[0].details_json["after"][0]["price"] == 230


def test_atomic_edits_and_validation(owner):
    before = owner.get(URL).json
    for bad in (dict(NEW, design="red"), dict(NEW, design="souvenir_7"), dict(NEW, price=True),
                dict(NEW, price=0), dict(NEW, price=1.5), dict(NEW, price=2**31), dict(NEW, enabled=1),
                dict(NEW, streamer_id=2), dict(NEW, design=[]), dict(NEW, season_id=True),
                dict(design="gold", season_id=7, price=100), dict(NEW, offer_id=11)):
        assert save(owner, dict(PENGUIN, price=42), bad).status_code == 422
    assert save(owner, NEW, NEW).status_code == 422
    assert save(owner).status_code == 422
    assert save(owner, dict(PENGUIN, price=42), dict(NEW, season_id=99)).status_code == 404
    duplicate = dict(NEW, season_id=None, design="penguin")
    assert save(owner, NEW, duplicate).json["code"] == "offer_conflict"
    assert owner.get(URL).json == before and AuditLog.query.count() == 0
    result = save(owner, duplicate, dict(PENGUIN, enabled=False))
    assert result.status_code == 200
    assert [r["season_id"] for r in result.json["offers"] if r["available"] and r["design"] == "penguin"] == [None]


def test_draft_pause_emergency_and_closed(app, owner):
    guest = viewer(app)
    assert save(owner, dict(NEW, enabled=False)).status_code == 200
    assert not any(o["design"] == "gold" for o in guest.get(SHOP).json["offers"])
    season = db.session.get(Season, 7)
    season.paused = True
    db.session.get(Streamer, 1).purchases_enabled = False
    db.session.commit()
    result = save(owner, dict(NEW, price=150))
    assert result.status_code == 200 and not result.json["purchases_enabled"]
    assert not any(o["available"] for o in result.json["offers"])
    season.ends_at = now() - timedelta(seconds=10)
    db.session.commit()
    assert save(owner, NEW).json["code"] == "season_closed"
    assert not owner.get(URL).json["seasons"][0]["editable"]
    assert save(owner, dict(NEW, season_id=None)).status_code == 200


def test_cli_and_cabinet_conflict(app, owner):
    version = owner.get(URL).json["version"]
    result = app.test_cli_runner().invoke(args=["tree-offer", "pine", "blue", "--price", "65"])
    assert result.exit_code == 0
    assert save(owner, NEW, version=version).json["code"] == "catalog_changed"
    assert db.session.get(TreeOffer, 10).price == 65
    assert AuditLog.query.one().details_json["source"] == "cli"


def test_racing_updates(app, owner):
    version = owner.get(URL).json["version"]
    gate = Barrier(2)

    def submit(price):
        user = viewer(app, 1)
        gate.wait(timeout=10)
        return save(user, dict(NEW, price=price), version=version)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, (100, 120)))
    assert sorted(r.status_code for r in results) == [200, 409]
    assert TreeOffer.query.filter_by(design="gold").count() == 1
    assert AuditLog.query.count() == 1


def test_concurrent_sale_and_repricing(app, owner):
    version = owner.get(URL).json["version"]
    gate = Barrier(2)

    def run(uid):
        client = viewer(app, uid)
        gate.wait(timeout=10)
        if uid == 1:
            return save(client, dict(PENGUIN, price=250), version=version)
        return client.post(BUY, json=order())

    with ThreadPoolExecutor(max_workers=2) as pool:
        changed, sale = pool.map(run, (1, 3))
    assert changed.status_code == 200
    assert db.session.get(TreeOffer, 9).price == 250
    if sale.status_code == 200:
        assert sale.json["balance"] == Wallet.query.one().balance == 650
        assert TreeReceipt.query.one().expected_price == 200
    else:
        assert sale.status_code == 409 and sale.json["code"] == "price_changed"
        assert Wallet.query.one().balance == 850 and TreeReceipt.query.count() == 0


def test_first_publication_on_two_channels(app, owner):
    gate = Barrier(2)

    def publish(uid):
        client = viewer(app, uid)
        version = client.get(URL).json["version"]
        gate.wait(timeout=10)
        return save(client, dict(NEW, season_id=None, price=uid * 100), version=version)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, [1, 2]))
    assert all(response.status_code == 200 for response in results)
    offers = TreeOffer.query.filter_by(design="gold").order_by(TreeOffer.streamer_id).all()
    assert [(o.streamer_id, o.price) for o in offers] == [(1, 100), (2, 200)]


def test_scheduled_offer_becomes_available(app, owner):
    season = db.session.get(Season, 7)
    season.starts_at = now() + timedelta(hours=1)
    db.session.commit()
    result = save(owner, NEW)
    row = next(o for o in result.json["offers"] if o["design"] == "gold")
    assert row["enabled"] and not row["available"]
    user = viewer(app)
    body = dict(order(), offer_id=row["offer_id"], expected_price=100)
    assert user.post(BUY, json=body).json["code"] == "offer_inactive"
    season.starts_at = now() - timedelta(minutes=1)
    db.session.commit()
    assert user.post(BUY, json=body).json["balance"] == 750
