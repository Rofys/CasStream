"""Record daily season visits and distinguish early closure from drafts."""
from alembic import op
import sqlalchemy as sa

revision = "b781d57a2cf9"
down_revision = "abff0ea21137"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("seasons", sa.Column("ended_early", sa.Boolean(), nullable=False, server_default=sa.false()))
    # Earlier versions had no close event. A disabled season with no
    # participants cannot be distinguished from an unpublished draft.
    op.execute("""
        UPDATE seasons SET ended_early = TRUE
        WHERE NOT enabled AND EXISTS (
            SELECT 1 FROM tree_participants WHERE season_id = seasons.id
        )
    """)
    op.create_table(
        "season_visits",
        sa.Column("season_id", sa.Integer(), sa.ForeignKey("seasons.id"), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("day", sa.Date(), primary_key=True),
    )
    op.create_index("ix_season_visits_season_day", "season_visits", ["season_id", "day"])


def downgrade():
    op.drop_table("season_visits")
    op.drop_column("seasons", "ended_early")
