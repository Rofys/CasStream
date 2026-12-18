"""Season pause, placement and channel purchase controls."""
from alembic import op
import sqlalchemy as sa

revision = "f242be76bfc7"
down_revision = "d91ffae3577e"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("seasons", sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("seasons", sa.Column("placements_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("streamers", sa.Column("purchases_enabled", sa.Boolean(), nullable=False, server_default=sa.true()))
    op.add_column("streamers", sa.Column("controls_version", sa.Integer(), nullable=False, server_default="1"))


def downgrade():
    op.drop_column("streamers", "controls_version")
    op.drop_column("streamers", "purchases_enabled")
    op.drop_column("seasons", "placements_enabled")
    op.drop_column("seasons", "paused")
