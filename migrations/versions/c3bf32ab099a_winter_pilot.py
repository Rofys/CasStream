"""Opt-in winter pilot and twenty globally unique badge ranks."""
from alembic import op
import sqlalchemy as sa

revision = "c3bf32ab099a"
down_revision = "b781d57a2cf9"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "winter_pilot",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("participant_limit", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.CheckConstraint("id = 1", name="pilot_singleton"),
        sa.CheckConstraint("participant_limit > 0", name="pilot_positive_limit"),
    )
    op.create_table(
        "pilot_seasons",
        sa.Column("season_id", sa.Integer(), sa.ForeignKey("seasons.id"), primary_key=True),
        sa.Column("invite_only", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_table(
        "pilot_invites",
        sa.Column("season_id", sa.Integer(), sa.ForeignKey("seasons.id"), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
    )
    op.create_table(
        "pilot_badges",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("rank", sa.Integer(), nullable=False, unique=True),
        sa.Column("season_id", sa.Integer(), sa.ForeignKey("seasons.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint("rank BETWEEN 1 AND 20", name="pilot_badge_rank"),
    )


def downgrade():
    op.drop_table("pilot_badges")
    op.drop_table("pilot_invites")
    op.drop_table("pilot_seasons")
    op.drop_table("winter_pilot")
