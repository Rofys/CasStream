"""Store global catalog prices and starter membership without changing local offers."""
from alembic import op
import sqlalchemy as sa

revision = "ce59294d7a01"
down_revision = "c3bf32ab099a"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("tree_designs", sa.Column("global_price", sa.Integer(), nullable=True))
    op.add_column("tree_designs", sa.Column("starter", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade():
    op.drop_column("tree_designs", "starter")
    op.drop_column("tree_designs", "global_price")
