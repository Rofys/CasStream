from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from uuid import uuid4

import pytest

from app import db
from app.models import (Currency, Season, Streamer, Transaction, TreeDesign, TreeItem,
                        TreeOffer, TreeParticipant, TreeReceipt, User, Wallet)
from app.services.winter import now

ROOT = "/api/channels/pine"
BUY = ROOT + "/purchases"
SHOP = ROOT + "/shop"
COLLECTION = ROOT + "/collection"


@pytest.fixture(autouse=True)
def store(app):
    db.session.add_all(User(id=i, username=f"user{i}") for i in range(1, 5))
    db.session.flush()
    db.session.add_all([Streamer(id=1, user_id=1, slug="pine"), Streamer(id=2, user_id=2, slug="oak")])
    db.session.flush()
    db.session.add_all([
        Season(id=7, streamer_id=1, starts_at=now() - timedelta(days=1), ends_at=now() + timedelta(days=1)),
        Currency(streamer_id=1, name="Монеты", symbol="★"),
        Wallet(user_id=3, streamer_id=1, balance=850),
        TreeDesign(design="penguin", title="Пингвин", category="figure"),
        TreeDesign(design="blue", title="Сапфир", category="ball"),
    ])
    db.session.flush()
    db.session.add_all([
        TreeOffer(id=9, streamer_id=1, season_id=7, design="penguin", price=200),
        TreeOffer(id=10, streamer_id=1, design="blue", price=50),
        TreeOffer(id=11, streamer_id=2, design="penguin", price=10),
    ])
    # Explicit fixture IDs do not advance PostgreSQL's sequence.
    if db.engine.dialect.name == "postgresql":
        db.session.flush()
        db.session.execute(db.text(
            "SELECT setval(pg_get_serial_sequence('tree_offers', 'id'), max(id)) FROM tree_offers"
        ))
    db.session.commit()


def viewer(app, uid=3):
    client = app.test_client()
    with client.session_transaction() as session:
        session.update(user_id=uid, sv=1)
    return client


def order():
    return dict(offer_id=9, expected_price=200, request_id=str(uuid4()))


def test_catalog_purchase_and_receipt_after_close(app, client):
    assert client.get(SHOP).status_code == 401
    user = viewer(app)
    catalog = user.get(SHOP + "?season_id=7&category=figure")
    assert catalog.cache_control.private and catalog.cache_control.no_store
    assert catalog.json == dict(purchases_enabled=True, balance=850, currency=dict(code="channel", symbol="★"),
                                offers=[dict(offer_id=9, season_id=7, design="penguin", title="Пингвин",
                                             category="figure", price=200, owned=False)])
    data = order()
    result = user.post(BUY, json=data)
    assert result.status_code == 200 and result.json["balance"] == 650
    assert user.get(SHOP + "?category=figure").json["offers"][0]["owned"]
    item, = user.get(COLLECTION + "?season_id=7").json["items"]
    assert item["source"] == "purchase" and item["acquired_at"].endswith("Z")
    assert result.json["item"]["item_id"] == item["item_id"]
    assert viewer(app, 4).get(COLLECTION).json["items"] == []
    assert TreeParticipant.query.count() == 0
    db.session.get(Season, 7).enabled = False
    db.session.commit()
    assert [o["design"] for o in user.get(SHOP).json["offers"]] == ["blue"]
    assert user.post(BUY, json=order()).json["code"] == "offer_inactive"
    assert user.post(BUY, json=dict(order(), offer_id=10, expected_price=50)).json["balance"] == 600
    assert user.post(BUY, json=data).json == result.json
    assert user.post(BUY, json=dict(data, expected_price=100)).json["code"] == "request_conflict"
    assert Wallet.query.one().balance == 600


@pytest.mark.parametrize("same_key", [True, False])
def test_parallel_purchase(app, same_key):
    data = order()
    barrier = Barrier(2)

    def buy(body):
        client = viewer(app)
        barrier.wait(timeout=10)
        return client.post(BUY, json=body)

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = sorted(pool.map(buy, [data, data if same_key else order()]), key=lambda r: r.status_code)
    assert first.status_code == 200 and first.json["balance"] == 650
    if same_key:
        assert first.json == second.json
    else:
        assert second.status_code == 409 and second.json["code"] == "already_owned"
    assert Wallet.query.one().balance == 650
    assert TreeItem.query.count() == TreeReceipt.query.count() == 1
    assert Transaction.query.one().amount == -200


def test_invalid_order_and_insufficient_funds(app):
    user = viewer(app)
    for fields in ({"request_id": "bad"}, {"offer_id": True}, {"expected_price": 200.0}, {"user_id": 1}):
        assert user.post(BUY, json=dict(order(), **fields)).status_code == 422
    assert user.post(BUY, json=dict(order(), offer_id=11)).status_code == 404
    assert user.post(BUY, json=dict(order(), expected_price=1)).json["code"] == "price_changed"
    assert viewer(app, 4).post(BUY, json=order()).json["code"] == "insufficient_funds"
    Wallet.query.one().balance = 199
    db.session.commit()
    assert user.post(BUY, json=order()).json["code"] == "insufficient_funds"
    db.session.get(TreeOffer, 9).enabled = False
    db.session.commit()
    assert user.post(BUY, json=order()).json["code"] == "offer_inactive"
    app.config["CSRF_ENABLED"] = True
    assert user.post(BUY, json=order()).status_code == 403
    assert Wallet.query.one().balance == 199
    assert TreeItem.query.count() == TreeReceipt.query.count() == Transaction.query.count() == 0


def test_failure_after_debit_rolls_back(app, monkeypatch):
    from app.services import tree_shop

    debit = tree_shop.change_balance

    def fail(*args, **kwargs):
        wallet, _ = debit(*args, **kwargs)
        assert wallet.balance == 650
        raise RuntimeError("interrupted grant")

    monkeypatch.setattr(tree_shop, "change_balance", fail)
    with pytest.raises(RuntimeError, match="interrupted grant"):
        tree_shop.purchase(db.session.get(Streamer, 1), db.session.get(User, 3), order())
    assert Wallet.query.one().balance == 850
    assert TreeItem.query.count() == TreeReceipt.query.count() == Transaction.query.count() == 0
