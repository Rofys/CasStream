from datetime import timedelta

from app import db
from app.models import Season, SeasonVisit, Transaction, Wallet
from app.utils.time import ensure_utc
from app.services.winter import now
from test_tree_shop import BUY, ROOT, order, store, viewer

PATH = "/api/cabinet/season/analytics?season_id=7"


def test_analytics_periods_visits_and_purchases(app, store):
    user, owner = viewer(app), viewer(app, 1)
    season = db.session.get(Season, 7)
    first_day = now().date() - timedelta(days=1)
    db.session.add(SeasonVisit(season_id=7, user_id=3, day=first_day))
    db.session.add(Wallet(user_id=3, streamer_id=2, balance=200))
    db.session.commit()
    for uid in (3, 4):
        client = viewer(app, uid)
        assert client.post(ROOT + "/seasons/7/visit").status_code == 200
        data = dict(revision=0, item_id=None, slot_id="a1", public_slot_id=f"a{uid}")
        assert client.post(ROOT + "/seasons/7/me/placements", json=data).status_code == 200
    body = order()
    for _ in range(2):
        assert user.post(BUY, json=body).status_code == 200
    assert user.post(BUY, json=dict(order(), offer_id=10, expected_price=50)).status_code == 200
    w = Wallet.query.filter_by(streamer_id=1).one()
    other = Wallet.query.filter_by(streamer_id=2).one()
    stamp = ensure_utc(season.starts_at)
    for wallet, value, offset in ((w, 100, -1), (w, 200, 0), (w, 400, 1), (w, -100, 2), (other, 900, 1)):
        db.session.add(Transaction(wallet_id=wallet.id, amount=value, balance_after=0,
                                   tx_type="case_open" if value < 0 else "twitch_redeem",
                                   created_at=stamp + timedelta(seconds=offset)))
    db.session.commit()
    response = owner.get(PATH)
    assert response.cache_control.private and response.cache_control.no_store
    report = response.json
    assert (report["participants"], report["visitors"], report["returning_visitors"]) == (2, 2, 1)
    assert report["participant_buyers"] == 1 and report["conversion_pct"] == 50
    assert report["previous"]["credits"] == 100
    assert report["current"]["credits"] == 600 and report["current"]["avg_credit"] == 300
    assert report["current"]["median_twitch_credit_per_recipient"] == 600
    assert report["current"]["case_spend"] == 100 and report["current"]["debits"] == 350
    assert report["current"]["toy_spend"] == 250 and report["current"]["buyers"] == 1
    assert sum(day["purchases"] for day in report["daily"]) == 2
    assert all(day["buyers"] == int(day["purchases"] > 0) for day in report["daily"])
    assert sum(day["participants"] for day in report["daily"]) == 2
    assert sum(day["visitors"] for day in report["daily"]) == 3
    assert {d["design"]: d["coins"] for d in report["top_designs"]} == {"blue": 50, "penguin": 200}


def test_no_activity_and_future(app, store):
    owner = viewer(app, 1)
    season = db.session.get(Season, 7)
    season.starts_at = now() + timedelta(hours=1)
    db.session.commit()
    report = owner.get(PATH).json
    assert report["status"] == "scheduled"
    assert report["daily"] == [] and report["conversion_pct"] is None
    assert report["current"]["starts_at"] == report["current"]["ends_at"]
    assert report["current"]["avg_credit"] is None
