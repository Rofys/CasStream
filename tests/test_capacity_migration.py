from alembic import command
from flask_migrate import downgrade, upgrade
import pytest
import sqlalchemy as sa

from legacy_channel import insert_legacy_channel, insert_legacy_season

from app import create_app, db
from app.models import Season, TreeBranch, TreeItem, TreeParticipant, TreePlacement, User


def test_capacity_upgrade_preserves_slots_ids_and_guards_downgrade(database_url):
    application = create_app("testing", {"SQLALCHEMY_DATABASE_URI": database_url})
    previous = "f242be76bfc7"
    with application.app_context():
        upgrade(revision=previous)
        users = [User(username=name) for name in ("first", "second")]
        db.session.add_all(users)
        db.session.flush()
        sid = insert_legacy_channel(users[0].id, "winter")
        season_id = insert_legacy_season(sid).id
        second_sid = insert_legacy_channel(users[1].id, "second")
        removed_season = insert_legacy_season(second_sid).id
        db.session.execute(Season.__table__.delete().where(Season.id == removed_season))
        branches = sa.Table("tree_branches", sa.MetaData(), autoload_with=db.session.connection())
        records = []
        for index, user in enumerate(users, 1):
            person = TreeParticipant(season_id=season_id, user_id=user.id, nickname=user.username)
            item = TreeItem(streamer_id=sid, user_id=user.id, design="red", title="Рубин")
            db.session.add_all([person, item])
            db.session.flush()
            placement = TreePlacement(participant_id=person.id, item_id=item.id, slot_id="a1")
            db.session.add(placement)
            db.session.flush()
            fields = dict(season_id=season_id, participant_id=person.id, placement_id=placement.id)
            row_id = db.session.execute(branches.insert().values(**fields, slot_id=f"a{index}")).inserted_primary_key[0]
            records.append((row_id, fields))
        (first, first_fields), (removed, second_fields) = records
        db.session.execute(branches.delete().where(branches.c.id == removed))
        db.session.commit()
        db.session.remove()

        upgrade(revision="abff0ea21137")
        assert db.session.scalar(sa.select(Season.capacity).where(Season.id == season_id)) == 20
        assert db.session.get(TreeBranch, first).tree_number == 1
        assert insert_legacy_season(second_sid).id > removed_season
        db.session.rollback()
        for invalid in (0, 2001):
            with pytest.raises(sa.exc.IntegrityError):
                db.session.execute(sa.update(Season).values(capacity=invalid))
            db.session.rollback()
        for fields, number, slot in [
            (second_fields, 0, "a1"), (second_fields, 101, "a1"),
            (second_fields, 1, "a1"), (first_fields, 2, "a2"),
            ({**second_fields, "placement_id": first_fields["placement_id"]}, 2, "a1"),
        ]:
            with pytest.raises(sa.exc.IntegrityError):
                db.session.add(TreeBranch(**fields, tree_number=number, slot_id=slot))
                db.session.flush()
            db.session.rollback()
        second = TreeBranch(**second_fields, tree_number=2, slot_id="a1")
        db.session.add(second)
        db.session.flush()
        assert second.id > removed
        db.session.commit()
        db.session.remove()
        with pytest.raises(RuntimeError, match="additional trees"):
            command.downgrade(application.extensions["migrate"].migrate.get_config(), previous)
        db.session.execute(sa.delete(TreeBranch).where(TreeBranch.tree_number == 2))
        db.session.execute(sa.update(Season).values(capacity=2000))
        db.session.commit()
        db.session.remove()
        with pytest.raises(RuntimeError, match="capacity"):
            command.downgrade(application.extensions["migrate"].migrate.get_config(), previous)
        db.session.execute(sa.update(Season).values(capacity=20))
        db.session.commit()
        db.session.remove()
        downgrade(revision=previous)
        assert db.session.scalar(sa.select(branches.c.id)) == first
        db.session.remove()
        db.engine.dispose()
