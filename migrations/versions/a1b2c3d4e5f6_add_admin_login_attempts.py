"""add admin_login_attempts table for multi-worker rate limiting

Revision ID: a1b2c3d4e5f6
Revises: f6c3d8e1a209
Create Date: 2026-12-13 15:18:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "a1b2c3d4e5f6"
down_revision = "f6c3d8e1a209"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "admin_login_attempts",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("ip_address", sa.String(length=64), nullable=False),
        sa.Column("username", sa.String(length=100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_admin_login_attempts_ip_created",
        "admin_login_attempts",
        ["ip_address", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_admin_login_attempts_ip_user_created",
        "admin_login_attempts",
        ["ip_address", "username", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_admin_login_attempts_created_at",
        "admin_login_attempts",
        ["created_at"],
        unique=False,
    )


def downgrade():
    op.drop_index("ix_admin_login_attempts_created_at", table_name="admin_login_attempts")
    op.drop_index("ix_admin_login_attempts_ip_user_created", table_name="admin_login_attempts")
    op.drop_index("ix_admin_login_attempts_ip_created", table_name="admin_login_attempts")
    op.drop_table("admin_login_attempts")
