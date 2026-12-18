"""Seasonal trees and persistent channel collections."""
from alembic import op
import sqlalchemy as sa

revision = "aa41cb102dc1"
down_revision = "e6b04c3912fa"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('seasons',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('streamer_id', sa.Integer(), nullable=False),
        sa.Column('starts_at', sa.DateTime(), nullable=False),
        sa.Column('ends_at', sa.DateTime(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("goals", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column('version', sa.Integer(), server_default='1', nullable=False),
        sa.CheckConstraint('starts_at < ends_at', name='season_interval'),
        sa.ForeignKeyConstraint(['streamer_id'], ['streamers.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('streamer_id', 'starts_at'),
        sqlite_autoincrement=True
    )
    op.create_table('tree_items',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('streamer_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('design', sa.String(length=64), nullable=False),
        sa.Column('title', sa.String(length=100), nullable=False),
        sa.ForeignKeyConstraint(['streamer_id'], ['streamers.id'], ),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('streamer_id', 'user_id', 'design'),
        sqlite_autoincrement=True
    )
    op.create_table('tree_participants',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('season_id', sa.Integer(), nullable=False),
        sa.Column('user_id', sa.Integer(), nullable=False),
        sa.Column('nickname', sa.String(length=100), nullable=False),
        sa.Column('revision', sa.Integer(), server_default='0', nullable=False),
        sa.Column('hidden', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column('free_claimed', sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.ForeignKeyConstraint(['season_id'], ['seasons.id'], ),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('season_id', 'id'),
        sa.UniqueConstraint('season_id', 'user_id'),
        sqlite_autoincrement=True
    )
    op.create_table('tree_placements',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('participant_id', sa.Integer(), nullable=False),
        sa.Column('item_id', sa.Integer(), nullable=False),
        sa.Column('slot_id', sa.String(length=32), nullable=False),
        sa.ForeignKeyConstraint(['item_id'], ['tree_items.id'], ),
        sa.ForeignKeyConstraint(['participant_id'], ['tree_participants.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('participant_id', 'id'),
        sa.UniqueConstraint('participant_id', 'item_id'),
        sa.UniqueConstraint('participant_id', 'slot_id'),
        sqlite_autoincrement=True
    )
    op.create_table('tree_branches',
        sa.Column('id', sa.Integer(), nullable=False),
        sa.Column('season_id', sa.Integer(), nullable=False),
        sa.Column('participant_id', sa.Integer(), nullable=False),
        sa.Column('slot_id', sa.String(length=32), nullable=False),
        sa.Column('placement_id', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['participant_id', 'placement_id'], ['tree_placements.participant_id', 'tree_placements.id'], ),
        sa.ForeignKeyConstraint(['season_id', 'participant_id'], ['tree_participants.season_id', 'tree_participants.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('participant_id'),
        sa.UniqueConstraint('season_id', 'slot_id'),
        sqlite_autoincrement=True
    )


def downgrade():
    op.drop_table('tree_branches')
    op.drop_table('tree_placements')
    op.drop_table('tree_participants')
    op.drop_table('tree_items')
    op.drop_table('seasons')
