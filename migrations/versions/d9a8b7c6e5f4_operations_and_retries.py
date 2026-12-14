"""Game receipts and Twitch retry scheduling."""
from alembic import op
import sqlalchemy as sa

revision = "d9a8b7c6e5f4"
down_revision = "c3d4e5f6a7b8"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "game_operations",
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("streamer_id", sa.Integer(), sa.ForeignKey("streamers.id"), primary_key=True),
        sa.Column("request_id", sa.String(64), primary_key=True),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("result", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.add_column("twitch_event_logs", sa.Column("retry_count", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("twitch_event_logs", sa.Column("last_attempt_at", sa.DateTime(timezone=True)))
    op.add_column("twitch_event_logs", sa.Column("next_retry_at", sa.DateTime(timezone=True)))
    op.add_column("twitch_event_logs", sa.Column("last_error", sa.String(100)))


def downgrade():
    with op.batch_alter_table("twitch_event_logs") as batch:
        for column in ("retry_count", "last_attempt_at", "next_retry_at", "last_error"):
            batch.drop_column(column)
    op.drop_table("game_operations")
