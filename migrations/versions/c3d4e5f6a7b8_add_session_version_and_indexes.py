"""add user session_version and indexes for inventory, audit_logs, and twitch_event_logs

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-12-13 17:15:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "c3d4e5f6a7b8"
down_revision = "b2c3d4e5f6a7"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users",
        sa.Column("session_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_index("ix_user_inventory_created_at", "user_inventory", ["created_at"], unique=False)
    op.create_index("ix_audit_logs_created_at", "audit_logs", ["created_at"], unique=False)
    op.create_index(
        "ix_twitch_event_logs_status_created",
        "twitch_event_logs",
        ["status", "created_at"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_twitch_event_logs_status_created", table_name="twitch_event_logs")
    op.drop_index("ix_audit_logs_created_at", table_name="audit_logs")
    op.drop_index("ix_user_inventory_created_at", table_name="user_inventory")
    op.drop_column("users", "session_version")
