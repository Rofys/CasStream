"""Initial channel inventory, created in the channel registration transaction."""
from app import db
from app.models import TreeOffer
from app.services.tree_catalog import DESIGNS, _add_designs, global_designs


def seed_channel_shop(channel):
    """Call only for a newly inserted channel, never on a later login."""
    starter = {item["design"]: item["price"] for item in global_designs() if item["starter"]}
    _add_designs(starter.keys() & DESIGNS.keys())
    db.session.add_all(
        TreeOffer(streamer_id=channel.id, design=key, price=price, enabled=True)
        for key, price in starter.items()
    )
