from app import db
from app.models import TreeDesign, TreeOffer
from app.services.auth_service import authenticate_dev
from app.services.invite_service import create_invite, redeem_invite
from app.services.tree_catalog import DEFAULT_PRICES


def prices(channel):
    rows = TreeOffer.query.filter_by(streamer_id=channel.id).all()
    assert all(row.enabled and row.season_id is None for row in rows)
    return {row.design: row.price for row in rows}


def test_starter_snapshot_for_dev_and_invited_channels(app):
    owner = authenticate_dev("streamer2")
    assert prices(owner.streamer) == DEFAULT_PRICES
    blue = db.session.get(TreeDesign, "blue")
    blue.global_price = 777
    blue.starter = True
    gold = db.session.get(TreeDesign, "gold")
    gold.global_price = 111
    gold.starter = False
    key = "custom_" + "a" * 32 + ".png"
    db.session.add(TreeDesign(design=key, title="Луна", category="figure", global_price=80, starter=True))
    db.session.commit()

    invite = create_invite(authenticate_dev("admin"))
    new = redeem_invite(authenticate_dev("viewer"), invite.code)
    expected = dict(DEFAULT_PRICES, blue=777)
    del expected["gold"]
    expected[key] = 80
    assert prices(new) == expected
    assert prices(authenticate_dev("streamer2").streamer) == DEFAULT_PRICES
    assert TreeOffer.query.filter_by(streamer_id=owner.streamer.id).count() == len(DEFAULT_PRICES)
