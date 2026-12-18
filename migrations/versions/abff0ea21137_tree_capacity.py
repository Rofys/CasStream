"""Allow multiple public trees per season without recycling branch IDs."""
from contextlib import contextmanager

from alembic import op
import sqlalchemy as sa

revision = "abff0ea21137"
down_revision = "f242be76bfc7"
branch_labels = None
depends_on = None


@contextmanager
def _batch(table):
    conn = op.get_bind()
    sqlite = conn.dialect.name == "sqlite"
    options = {}
    if sqlite:
        seq = conn.scalar(sa.text("SELECT seq FROM sqlite_sequence WHERE name=:name"), {"name": table})
        # Name the former anonymous SQLite UNIQUE for batch.drop_constraint.
        options = {
            "naming_convention": {"uq": "uq_%(table_name)s_%(column_0_N_name)s"},
            "table_kwargs": {"sqlite_autoincrement": True},
            "recreate": "always",
        }
    with op.batch_alter_table(table, **options) as batch:
        yield batch
    if sqlite and seq:
        conn.execute(sa.text("UPDATE sqlite_sequence SET seq=:seq WHERE name=:name AND seq < :seq"),
                     {"name": table, "seq": seq})


def upgrade():
    conn = op.get_bind()
    old_key = next(
        key["name"] for key in sa.inspect(conn).get_unique_constraints("tree_branches")
        if key["column_names"] == ["season_id", "slot_id"]
    )
    with _batch("seasons") as batch:
        batch.add_column(sa.Column("capacity", sa.Integer(), nullable=False, server_default="20"))
        batch.create_check_constraint("season_capacity", "capacity BETWEEN 1 AND 2000")
    with _batch("tree_branches") as batch:
        batch.drop_constraint(old_key or "uq_tree_branches_season_id_slot_id", type_="unique")
        batch.add_column(sa.Column("tree_number", sa.Integer(), nullable=False, server_default="1"))
        batch.create_check_constraint("branch_tree_number", "tree_number BETWEEN 1 AND 100")
        batch.create_unique_constraint("uq_branch_tree_slot", ["season_id", "tree_number", "slot_id"])


def downgrade():
    conn = op.get_bind()
    if conn.dialect.name == "postgresql":
        conn.execute(sa.text("LOCK TABLE seasons, tree_branches IN ACCESS EXCLUSIVE MODE"))
    if conn.scalar(sa.text("SELECT 1 FROM seasons WHERE capacity <> 20 LIMIT 1")):
        raise RuntimeError("Cannot downgrade seasons with non-default capacity")
    if conn.scalar(sa.text("SELECT 1 FROM tree_branches WHERE tree_number <> 1 LIMIT 1")):
        raise RuntimeError("Cannot downgrade placements on additional trees")
    with _batch("tree_branches") as batch:
        batch.drop_constraint("uq_branch_tree_slot", type_="unique")
        batch.drop_constraint("branch_tree_number", type_="check")
        batch.drop_column("tree_number")
        batch.create_unique_constraint("uq_tree_branches_season_id_slot_id", ["season_id", "slot_id"])
    with _batch("seasons") as batch:
        batch.drop_constraint("season_capacity", type_="check")
        batch.drop_column("capacity")
