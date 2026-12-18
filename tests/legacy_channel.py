"""Seed test data using only columns present at the tested revision."""
from datetime import datetime

import sqlalchemy as sa

from app import db
from app.utils.time import utcnow


def insert_legacy_channel(user_id, slug, **fields):
    table = sa.Table("streamers", sa.MetaData(), autoload_with=db.session.connection())
    result = db.session.execute(table.insert().values(
        user_id=user_id, slug=slug, is_live=False, is_active=True, created_at=utcnow(), **fields
    ))
    return result.inserted_primary_key[0]

def insert_legacy_season(streamer_id, **fields):
    table = sa.Table("seasons", sa.MetaData(), autoload_with=db.session.connection())
    result = db.session.execute(table.insert().values(
        streamer_id=streamer_id, starts_at=datetime(2026, 12, 1),
        ends_at=datetime(2027, 1, 1), **fields
    ))
    return db.session.execute(sa.select(table).where(table.c.id == result.inserted_primary_key[0])).one()
