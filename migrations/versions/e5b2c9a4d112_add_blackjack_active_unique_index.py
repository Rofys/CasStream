"""add unique partial index for active blackjack sessions

Revision ID: e5b2c9a4d112
Revises: d4a9e3b7c201
Create Date: 2026-12-13 10:36:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "e5b2c9a4d112"
down_revision = "d4a9e3b7c201"
branch_labels = None
depends_on = None


def upgrade():
    # Close any duplicate older active sessions so the partial unique index
    # can be applied cleanly on existing production databases.
    op.execute(
        sa.text(
            """
            UPDATE blackjack_sessions
            SET status = 'expired'
            WHERE status = 'active'
              AND id NOT IN (
                  SELECT max_id FROM (
                      SELECT MAX(id) AS max_id
                      FROM blackjack_sessions
                      WHERE status = 'active'
                      GROUP BY user_id, streamer_id
                  ) AS latest_active
              )
            """
        )
    )
    op.create_index(
        "uq_blackjack_active_user_streamer",
        "blackjack_sessions",
        ["user_id", "streamer_id"],
        unique=True,
        sqlite_where=sa.text("status = 'active'"),
        postgresql_where=sa.text("status = 'active'"),
    )


def downgrade():
    op.drop_index("uq_blackjack_active_user_streamer", table_name="blackjack_sessions")
