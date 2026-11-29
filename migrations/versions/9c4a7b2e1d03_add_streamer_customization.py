"""add streamer customization

Revision ID: 9c4a7b2e1d03
Revises: fcc3ff4de654
Create Date: 2026-11-29 11:32:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '9c4a7b2e1d03'
down_revision = 'fcc3ff4de654'
branch_labels = None
depends_on = None


def upgrade():
    with op.batch_alter_table('streamers', schema=None) as batch_op:
        batch_op.add_column(sa.Column('banner_url', sa.String(length=500), nullable=True))
        batch_op.add_column(sa.Column('custom_avatar_url', sa.String(length=500), nullable=True))
        batch_op.add_column(sa.Column('theme_json', sa.JSON(), nullable=True))


def downgrade():
    with op.batch_alter_table('streamers', schema=None) as batch_op:
        batch_op.drop_column('theme_json')
        batch_op.drop_column('custom_avatar_url')
        batch_op.drop_column('banner_url')
