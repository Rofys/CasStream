"""optimize indexes for overlay polling, cleanup jobs, and rate limiting

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-12-13 15:35:00.000000

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = "b2c3d4e5f6a7"
down_revision = "a1b2c3d4e5f6"
branch_labels = None
depends_on = None


def upgrade():
    # Drop redundant non-unique index already covered by uq_twitch_reward_streamer_reward.
    op.drop_index("ix_twitch_reward_mappings_streamer_reward", table_name="twitch_reward_mappings")
    # Replace single-column streamer_id index on stream_alerts with composite (streamer_id, id).
    op.drop_index("ix_stream_alerts_streamer_id", table_name="stream_alerts")
    op.create_index("ix_stream_alerts_streamer_id_id", "stream_alerts", ["streamer_id", "id"], unique=False)
    # Index created_at on twitch_event_logs for retention cleanup.
    op.create_index("ix_twitch_event_logs_created_at", "twitch_event_logs", ["created_at"], unique=False)
    # Index (username, created_at) on admin_login_attempts for global per-username rate limiting.
    op.create_index(
        "ix_admin_login_attempts_user_created",
        "admin_login_attempts",
        ["username", "created_at"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_admin_login_attempts_user_created", table_name="admin_login_attempts")
    op.drop_index("ix_twitch_event_logs_created_at", table_name="twitch_event_logs")
    op.drop_index("ix_stream_alerts_streamer_id_id", table_name="stream_alerts")
    op.create_index("ix_stream_alerts_streamer_id", "stream_alerts", ["streamer_id"], unique=False)
    op.create_index(
        "ix_twitch_reward_mappings_streamer_reward",
        "twitch_reward_mappings",
        ["streamer_id", "twitch_reward_id"],
        unique=False,
    )
