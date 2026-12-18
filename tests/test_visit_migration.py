from datetime import date

from flask_migrate import downgrade, upgrade
import pytest
import sqlalchemy as sa

from legacy_channel import insert_legacy_channel, insert_legacy_season

from app import create_app, db
from app.models import Season, SeasonVisit, TreeParticipant, User


def test_visits_backfill_and_daily_uniqueness(database_url):
    application = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    previous = "abff0ea21137"
    with application.app_context():
        upgrade(revision=previous)
        ids = []
        for name in ("active", "draft", "closed"):
            owner = User(username=name)
            db.session.add(owner)
            db.session.flush()
            streamer_id = insert_legacy_channel(owner.id, name)
            sid = insert_legacy_season(streamer_id, enabled=name == "active").id
            if name != "draft":
                db.session.add(TreeParticipant(season_id=sid, user_id=owner.id, nickname=name))
            ids.append((sid, owner.id))
        db.session.commit()
        db.session.remove()

        upgrade(revision="b781d57a2cf9")
        assert [db.session.get(Season, sid).ended_early for sid, _ in ids] == [False, False, True]
        assert SeasonVisit.query.count() == 0
        assert any(index["column_names"] == ["season_id", "day"]
                   for index in sa.inspect(db.engine).get_indexes("season_visits"))
        (active, first), (_, second), (closed, _) = ids
        for sid, uid, day in ((active, first, 1), (active, second, 1),
                              (active, first, 2), (closed, first, 1)):
            db.session.add(SeasonVisit(season_id=sid, user_id=uid, day=date(2026, 12, day)))
        db.session.commit()
        with pytest.raises(sa.exc.IntegrityError):
            db.session.add(SeasonVisit(season_id=active, user_id=first, day=date(2026, 12, 1)))
            db.session.flush()
        db.session.rollback()
        assert SeasonVisit.query.count() == 4
        db.session.remove()

        downgrade(revision=previous)
        assert not sa.inspect(db.engine).has_table("season_visits")
        assert not db.session.scalar(sa.select(Season.enabled).where(Season.id == closed))
        assert TreeParticipant.query.count() == 2
        db.session.remove()
        db.engine.dispose()
