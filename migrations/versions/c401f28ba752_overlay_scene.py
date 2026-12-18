"""Persist OBS widget settings without changing existing overlay links."""
from alembic import op
import sqlalchemy as sa

revision = "c401f28ba752"
down_revision = "aa41cb102dc1"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("streamers", sa.Column("overlay_widgets", sa.JSON(), nullable=True))
    op.add_column("streamers", sa.Column("overlay_version", sa.Integer(), nullable=False, server_default="1"))


def downgrade():
    op.drop_column("streamers", "overlay_version")
    op.drop_column("streamers", "overlay_widgets")
