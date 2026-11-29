"""add overlay token and stream alerts

Revision ID: a3d1e8f0c214
Revises: 9c4a7b2e1d03
Create Date: 2026-11-29 22:05:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a3d1e8f0c214'
down_revision = '9c4a7b2e1d03'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('streamers', schema=None) as batch_op:
        batch_op.add_column(sa.Column('overlay_token', sa.String(length=64), nullable=True))

    op.create_table(
        'stream_alerts',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('streamer_id', sa.Integer(), nullable=False),
        sa.Column('alert_type', sa.String(length=30), nullable=False),
        sa.Column('title', sa.String(length=255), nullable=False),
        sa.Column('subtitle', sa.String(length=500), nullable=True),
        sa.Column('rarity', sa.String(length=20), nullable=True),
        sa.Column('amount', sa.BigInteger(), nullable=True),
        sa.Column('actor_name', sa.String(length=100), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['streamer_id'], ['streamers.id']),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('stream_alerts', schema=None) as batch_op:
        batch_op.create_index('ix_stream_alerts_streamer_id', ['streamer_id'], unique=False)


def downgrade():
    with op.batch_alter_table('stream_alerts', schema=None) as batch_op:
        batch_op.drop_index('ix_stream_alerts_streamer_id')
    op.drop_table('stream_alerts')
    with op.batch_alter_table('streamers', schema=None) as batch_op:
        batch_op.drop_column('overlay_token')
