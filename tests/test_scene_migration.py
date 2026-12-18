from flask_migrate import downgrade, upgrade
import sqlalchemy as sa

from legacy_channel import insert_legacy_channel

from app import create_app, db
from app.models import Streamer, User


def test_scene_migration_preserves_overlay_link(database_url):
    application = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    previous = "aa41cb102dc1"
    with application.app_context():
        upgrade(revision=previous)
        owner = User(username="scene")
        db.session.add(owner)
        db.session.flush()
        sid = insert_legacy_channel(owner.id, "scene", overlay_token="fixture")
        db.session.commit()
        db.session.remove()

        upgrade(revision="c401f28ba752")
        table = sa.Table("streamers", sa.MetaData(), autoload_with=db.session.connection())
        query = sa.select(table).where(table.c.id == sid)
        channel = db.session.execute(query).one()
        assert channel.overlay_token == "fixture"
        assert channel.overlay_version == 1
        assert channel.overlay_widgets is None
        db.session.execute(table.update().where(table.c.id == sid).values(
            overlay_widgets={"tree": {"visible": True}}, overlay_version=channel.overlay_version + 1
        ))
        db.session.commit()
        db.session.remove()
        channel = db.session.execute(query).one()
        assert channel.overlay_widgets == {"tree": {"visible": True}}
        assert channel.overlay_version == 2
        db.session.remove()

        downgrade(revision=previous)
        columns = {c["name"] for c in sa.inspect(db.engine).get_columns("streamers")}
        assert not columns.intersection({"overlay_version", "overlay_widgets"})
        assert db.session.scalar(sa.select(Streamer.overlay_token).where(Streamer.id == sid)) == "fixture"
        db.session.remove()
        db.engine.dispose()
