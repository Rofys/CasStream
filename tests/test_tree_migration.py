from flask_migrate import downgrade, upgrade
import sqlalchemy as sa

from legacy_channel import insert_legacy_channel, insert_legacy_season

from app import create_app, db
from app.models import Streamer, TreePlacement, User


def test_tree_migration_preserves_channel_and_ids(database_url):
    application = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    previous = "e6b04c3912fa"
    with application.app_context():
        upgrade(revision=previous)
        user = User(username="winter")
        db.session.add(user)
        db.session.flush()
        user_id = user.id
        streamer_id = insert_legacy_channel(user_id, "winter")
        db.session.commit()
        db.session.remove()

        upgrade(revision="aa41cb102dc1")
        season = insert_legacy_season(streamer_id)
        assert season.enabled and season.version == 1 and season.goals == []
        metadata = sa.MetaData()
        people = sa.Table("tree_participants", metadata, autoload_with=db.session.connection())
        items = sa.Table("tree_items", metadata, autoload_with=db.session.connection())
        player_id = db.session.execute(people.insert().values(
            season_id=season.id, user_id=user_id, nickname="winter"
        )).inserted_primary_key[0]
        item_id = db.session.execute(items.insert().values(
            streamer_id=streamer_id, user_id=user_id, design="red", title="Рубин"
        )).inserted_primary_key[0]
        placement = TreePlacement(participant_id=player_id, item_id=item_id, slot_id="a1")
        db.session.add(placement)
        db.session.flush()
        fields = dict(season_id=season.id, participant_id=player_id,
                      placement_id=placement.id, slot_id="a1")
        branches = sa.Table("tree_branches", metadata, autoload_with=db.session.connection())
        old_id = db.session.execute(branches.insert().values(**fields)).inserted_primary_key[0]
        db.session.execute(branches.delete().where(branches.c.id == old_id))
        new_id = db.session.execute(branches.insert().values(**fields)).inserted_primary_key[0]
        assert new_id > old_id
        db.session.commit()
        db.session.remove()

        downgrade(revision=previous)
        assert not sa.inspect(db.engine).has_table("seasons")
        assert db.session.scalar(sa.select(Streamer.slug).where(Streamer.id == streamer_id)) == "winter"
        db.session.remove()
        db.engine.dispose()
