from flask_migrate import downgrade, upgrade
import sqlalchemy as sa

from legacy_channel import insert_legacy_channel, insert_legacy_season

from app import create_app, db
from app.models import (
    TreeDesign, TreeItem, TreeOffer,
    TreeParticipant, TreePlacement, TreeReceipt, User,
)


def test_shop_upgrade_preserves_tree_without_starting_sales(database_url):
    application = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    previous = "c401f28ba752"
    with application.app_context():
        upgrade(revision=previous)
        user = User(username="winter")
        db.session.add(user)
        db.session.flush()
        streamer_id = insert_legacy_channel(user.id, "winter")
        season = insert_legacy_season(streamer_id)
        metadata = sa.MetaData()
        people = sa.Table("tree_participants", metadata, autoload_with=db.session.connection())
        items = sa.Table("tree_items", metadata, autoload_with=db.session.connection())
        player_id = db.session.execute(people.insert().values(
            season_id=season.id, user_id=user.id, nickname="winter", free_claimed=True
        )).inserted_primary_key[0]
        fields = dict(user_id=user.id, streamer_id=streamer_id)
        item_id = db.session.execute(items.insert().values(
            **fields, design="red", title="Рубин"
        )).inserted_primary_key[0]
        removed_id = db.session.execute(items.insert().values(
            **fields, design="removed", title="Removed"
        )).inserted_primary_key[0]
        db.session.execute(items.delete().where(items.c.id == removed_id))
        placement = TreePlacement(participant_id=player_id, item_id=item_id, slot_id="a1")
        db.session.add(placement)
        db.session.flush()
        season_id = season.id
        branches = sa.Table("tree_branches", metadata, autoload_with=db.session.connection())
        db.session.execute(branches.insert().values(
            participant_id=player_id, placement_id=placement.id, season_id=season_id, slot_id="a1"
        ))
        db.session.commit()
        db.session.remove()

        upgrade(revision="d91ffae3577e")
        assert TreeOffer.query.count() == TreeReceipt.query.count() == 0
        assert db.session.scalar(sa.select(sa.func.count()).select_from(TreeDesign)) == 0
        assert db.session.get(TreeParticipant, player_id).created_at
        item = db.session.get(TreeItem, item_id)
        assert item.acquired_at and item.source == "free" and item.season_id == season_id
        assert db.session.scalar(sa.select(branches.c.placement_id)) == TreePlacement.query.one().id
        new_item = TreeItem(**fields, design="other", title="Other")
        db.session.add(new_item)
        db.session.flush()
        assert new_item.id > removed_id
        db.session.rollback()
        db.session.remove()

        downgrade(revision=previous)
        assert not sa.inspect(db.engine).has_table("tree_offers")
        assert db.session.scalar(sa.select(items.c.id)) == item_id
        assert db.session.scalar(sa.select(branches.c.placement_id)) == TreePlacement.query.one().id
        db.session.remove()
        db.engine.dispose()
