from flask_migrate import downgrade, upgrade
import pytest
import sqlalchemy as sa

from legacy_channel import insert_legacy_channel, insert_legacy_season

from app import create_app, db
from app.models import PilotBadge, PilotInvite, PilotSeason, Season, User, WinterPilot


def test_pilot_defaults_and_global_constraints(database_url):
    app = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    previous = "b781d57a2cf9"
    with app.app_context():
        upgrade(revision=previous)
        keys = []
        for slug in ("pine", "oak"):
            owner = User(username=slug)
            db.session.add(owner)
            db.session.flush()
            streamer_id = insert_legacy_channel(owner.id, slug)
            keys.append((owner.id, insert_legacy_season(streamer_id).id))
        db.session.commit()
        db.session.remove()
        upgrade(revision="c3bf32ab099a")
        assert WinterPilot.query.count() == PilotSeason.query.count() == 0
        (uid, sid), (other_uid, other_sid) = keys
        db.session.add_all([WinterPilot(), PilotSeason(season_id=sid),
                            PilotInvite(user_id=uid, season_id=sid),
                            PilotBadge(user_id=uid, season_id=sid, rank=20)])
        db.session.commit()
        state = WinterPilot.query.one()
        assert (state.id, state.enabled, state.version, state.participant_limit) == (1, False, 1, 100)
        assert PilotSeason.query.one().invite_only
        assert PilotBadge.query.one().created_at.tzinfo is None
        for invalid in (
            WinterPilot(id=2),
            PilotInvite(user_id=uid, season_id=sid),
            PilotBadge(user_id=uid, season_id=other_sid, rank=1),
            PilotBadge(user_id=other_uid, season_id=other_sid, rank=20),
            PilotBadge(user_id=other_uid, season_id=other_sid, rank=0),
            PilotBadge(user_id=other_uid, season_id=other_sid, rank=21),
        ):
            with pytest.raises(sa.exc.IntegrityError):
                db.session.add(invalid)
                db.session.flush()
            db.session.rollback()
        db.session.remove()
        downgrade(revision=previous)
        assert not sa.inspect(db.engine).has_table("pilot_badges")
        assert Season.query.count() == User.query.count() == 2
        db.session.remove()
        db.engine.dispose()
