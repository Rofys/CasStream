"""add user password hash for local admin login

Revision ID: d4a9e3b7c201
Revises: c8f2a9d1e410
Create Date: 2026-12-13 05:50:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "d4a9e3b7c201"
down_revision = "c8f2a9d1e410"
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.add_column(sa.Column("password_hash", sa.String(length=255), nullable=True))


def downgrade():
    with op.batch_alter_table("users", schema=None) as batch_op:
        batch_op.drop_column("password_hash")
