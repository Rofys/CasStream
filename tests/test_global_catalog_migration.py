import sqlalchemy as sa
from flask_migrate import downgrade, upgrade

from app import create_app, db
from app.models import TreeDesign, TreeItem, TreeOffer, TreeReceipt, User
from legacy_channel import insert_legacy_channel


def test_catalog_upgrade_keeps_channel_sales(database_url):
    previous = "c3bf32ab099a"
    application = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    with application.app_context():
        upgrade(revision=previous)
        user = User(username="winter")
        db.session.add(user)
        db.session.flush()
        channel = insert_legacy_channel(user.id, "winter")
        fields = dict(streamer_id=channel, user_id=user.id)
        key = "custom_" + "a" * 32 + ".png"
        db.session.execute(sa.text(
            "INSERT INTO tree_designs (design, title, category) VALUES (:key, 'Star', 'figure')"
        ), {"key": key})
        offer = TreeOffer(streamer_id=channel, design=key, price=81, enabled=False)
        item = TreeItem(**fields, design=key, title="Star", source="purchase")
        db.session.add_all([offer, item])
        db.session.flush()
        result = {"item_id": item.id}
        db.session.add(TreeReceipt(**fields, request_id="ticket", offer_id=offer.id,
                                   expected_price=81, result=result))
        db.session.commit()
        db.session.remove()

        upgrade(revision="ce59294d7a01")
        design = TreeDesign.query.one()
        assert design.design == key and design.global_price is None and not design.starter
        assert not TreeOffer.query.one().enabled
        assert TreeItem.query.one().id == result["item_id"]
        assert TreeReceipt.query.one().result == result
        db.session.remove()

        downgrade(revision=previous)
        assert TreeOffer.query.one().price == 81
        assert TreeReceipt.query.one().result == result
        db.session.remove()

        # The previous schema must remain usable and permit a clean retry.
        columns = {c["name"] for c in sa.inspect(db.engine).get_columns("tree_designs")}
        assert columns.isdisjoint({"starter", "global_price"})
        upgrade(revision="ce59294d7a01")
        assert TreeDesign.query.one().global_price is None
        assert not TreeDesign.query.one().starter
        assert TreeOffer.query.one().price == 81
        assert TreeItem.query.one().id == result["item_id"]
        assert TreeReceipt.query.one().result == result
        db.session.remove()
