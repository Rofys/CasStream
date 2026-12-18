from flask_migrate import downgrade, upgrade
import sqlalchemy as sa

from legacy_channel import insert_legacy_channel, insert_legacy_season

from app import create_app, db
from app.models import Season, Streamer, User


def test_controls_preserve_previous_channel_and_season_settings(database_url):
    application = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    previous = "d91ffae3577e"
    with application.app_context():
        upgrade(revision=previous)
        user = User(username="controls")
        db.session.add(user)
        db.session.flush()
        sid = insert_legacy_channel(user.id, "controls", overlay_version=5)
        season_id = insert_legacy_season(sid, enabled=False, version=7).id
        db.session.commit()
        db.session.remove()

        upgrade(revision="f242be76bfc7")
        channel = db.session.get(Streamer, sid)
        table = sa.Table("seasons", sa.MetaData(), autoload_with=db.session.connection())
        season = db.session.execute(sa.select(table).where(table.c.id == season_id)).one()
        assert channel.controls_version == 1 and channel.purchases_enabled
        assert not season.paused and season.placements_enabled
        assert not season.enabled and season.version == 7 and channel.overlay_version == 5
        db.session.execute(table.update().where(table.c.id == season_id).values(paused=True, placements_enabled=False))
        channel.purchases_enabled = False
        channel.controls_version += 1
        db.session.commit()
        db.session.remove()

        downgrade(revision=previous)
        assert db.session.scalar(sa.select(Streamer.overlay_version).where(Streamer.id == sid)) == 5
        assert db.session.execute(sa.select(Season.version, Season.enabled).where(Season.id == season_id)).one() == (7, False)
        db.session.remove()
        db.engine.dispose()
