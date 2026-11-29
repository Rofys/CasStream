"""add twitch reward cost and managed flag

Revision ID: b7e4c1d2f908
Revises: a3d1e8f0c214
Create Date: 2026-11-29 23:25:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b7e4c1d2f908'
down_revision = 'a3d1e8f0c214'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('twitch_reward_mappings', schema=None) as batch_op:
        batch_op.add_column(sa.Column('twitch_cost', sa.Integer(), nullable=True))
        batch_op.add_column(
            sa.Column('managed_by_app', sa.Boolean(), nullable=False, server_default=sa.false())
        )


def downgrade():
    with op.batch_alter_table('twitch_reward_mappings', schema=None) as batch_op:
        batch_op.drop_column('managed_by_app')
        batch_op.drop_column('twitch_cost')
