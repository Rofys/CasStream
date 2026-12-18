"""Channel shop, purchase receipts and acquisition history."""
from contextlib import contextmanager
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa

revision = "d91ffae3577e"
down_revision = "c401f28ba752"
branch_labels = None
depends_on = None


@contextmanager
def _batch(table):
    # SQLite batch recreation must retain the high water mark of deleted IDs.
    conn = op.get_bind()
    sqlite = conn.dialect.name == "sqlite"
    if sqlite:
        seq = conn.scalar(sa.text("SELECT seq FROM sqlite_sequence WHERE name=:name"), {"name": table})
    with op.batch_alter_table(table, table_kwargs={"sqlite_autoincrement": True}) as batch:
        yield batch
    if sqlite and seq:
        conn.execute(sa.text("UPDATE sqlite_sequence SET seq=:seq WHERE name=:name"),
                     {"name": table, "seq": seq})


def upgrade():
    op.create_table(
        "tree_designs",
        sa.Column("design", sa.String(64), primary_key=True),
        sa.Column("title", sa.String(100), nullable=False),
        sa.Column("category", sa.String(32), nullable=False),
    )
    op.create_table(
        "tree_offers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("streamer_id", sa.Integer(), sa.ForeignKey("streamers.id"), nullable=False),
        sa.Column("season_id", sa.Integer(), sa.ForeignKey("seasons.id")),
        sa.Column("design", sa.String(64), sa.ForeignKey("tree_designs.design"), nullable=False),
        sa.Column("price", sa.BigInteger(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.CheckConstraint("price > 0", name="positive_tree_offer_price"),
        sqlite_autoincrement=True,
    )
    op.create_index("ix_tree_offers_catalog", "tree_offers", ["streamer_id", "enabled", "season_id"])
    op.create_table(
        "tree_receipts",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("streamer_id", sa.Integer(), sa.ForeignKey("streamers.id"), primary_key=True),
        sa.Column("request_id", sa.String(36), primary_key=True),
        sa.Column("offer_id", sa.Integer(), sa.ForeignKey("tree_offers.id"), nullable=False),
        sa.Column("expected_price", sa.BigInteger(), nullable=False),
        sa.Column("result", sa.JSON(), nullable=False),
    )
    op.add_column("tree_items", sa.Column("source", sa.String(32), nullable=False, server_default="free"))
    op.add_column("tree_items", sa.Column("season_id", sa.Integer()))
    op.add_column("tree_items", sa.Column("acquired_at", sa.DateTime()))
    op.add_column("tree_participants", sa.Column("created_at", sa.DateTime()))

    # Prior revisions recorded claims but no timestamps. Use import time.
    imported_at = datetime.now(timezone.utc).replace(tzinfo=None)
    conn = op.get_bind()
    for table, column in [("tree_items", "acquired_at"), ("tree_participants", "created_at")]:
        target = sa.table(table, sa.column(column, sa.DateTime()))
        conn.execute(target.update().values({column: imported_at}))
    op.execute("""
        UPDATE tree_items SET season_id = (
            SELECT p.season_id FROM tree_participants p JOIN seasons s ON s.id = p.season_id
            WHERE p.user_id = tree_items.user_id AND s.streamer_id = tree_items.streamer_id
              AND p.free_claimed
            ORDER BY p.id LIMIT 1
        ) WHERE design = 'red'
    """)
    with _batch("tree_items") as batch:
        batch.alter_column("acquired_at", existing_type=sa.DateTime(), nullable=False)
        batch.create_foreign_key("fk_tree_items_season", "seasons", ["season_id"], ["id"])
    with _batch("tree_participants") as batch:
        batch.alter_column("created_at", existing_type=sa.DateTime(), nullable=False)


def downgrade():
    op.drop_table("tree_receipts")
    op.drop_table("tree_offers")
    op.drop_table("tree_designs")
    op.drop_column("tree_participants", "created_at")
    with _batch("tree_items") as batch:
        batch.drop_constraint("fk_tree_items_season", type_="foreignkey")
        batch.drop_column("acquired_at")
        batch.drop_column("season_id")
        batch.drop_column("source")
