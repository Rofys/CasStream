"""add production indexes

Revision ID: c8f2a9d1e410
Revises: b7e4c1d2f908
Create Date: 2026-12-13 03:55:00.000000

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = "c8f2a9d1e410"
down_revision = "b7e4c1d2f908"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index("ix_transactions_wallet_created", "transactions", ["wallet_id", "created_at"], unique=False)
    op.create_index("ix_cases_streamer_active", "cases", ["streamer_id", "is_active"], unique=False)
    op.create_index("ix_user_inventory_user_created", "user_inventory", ["user_id", "created_at"], unique=False)
    op.create_index("ix_user_inventory_streamer_id", "user_inventory", ["streamer_id"], unique=False)
    op.create_index(
        "ix_redemption_requests_streamer_status",
        "redemption_requests",
        ["streamer_id", "status"],
        unique=False,
    )
    op.create_index("ix_audit_logs_streamer_created", "audit_logs", ["streamer_id", "created_at"], unique=False)
    op.create_index("ix_audit_logs_action_created", "audit_logs", ["action", "created_at"], unique=False)
    op.create_index(
        "ix_blackjack_sessions_user_streamer_status",
        "blackjack_sessions",
        ["user_id", "streamer_id", "status"],
        unique=False,
    )
    op.create_index(
        "ix_twitch_reward_mappings_streamer_reward",
        "twitch_reward_mappings",
        ["streamer_id", "twitch_reward_id"],
        unique=False,
    )
    op.create_index("ix_stream_alerts_created_at", "stream_alerts", ["created_at"], unique=False)


def downgrade():
    op.drop_index("ix_stream_alerts_created_at", table_name="stream_alerts")
    op.drop_index("ix_twitch_reward_mappings_streamer_reward", table_name="twitch_reward_mappings")
    op.drop_index("ix_blackjack_sessions_user_streamer_status", table_name="blackjack_sessions")
    op.drop_index("ix_audit_logs_action_created", table_name="audit_logs")
    op.drop_index("ix_audit_logs_streamer_created", table_name="audit_logs")
    op.drop_index("ix_redemption_requests_streamer_status", table_name="redemption_requests")
    op.drop_index("ix_user_inventory_streamer_id", table_name="user_inventory")
    op.drop_index("ix_user_inventory_user_created", table_name="user_inventory")
    op.drop_index("ix_cases_streamer_active", table_name="cases")
    op.drop_index("ix_transactions_wallet_created", table_name="transactions")
