"""add case_price_snapshot, sync user_inventory FK ondelete, and add missing indexes

Revision ID: f6c3d8e1a209
Revises: e5b2c9a4d112
Create Date: 2026-12-13 15:05:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = "f6c3d8e1a209"
down_revision = "e5b2c9a4d112"
branch_labels = None
depends_on = None


def _find_fk_name(table_name: str, column_name: str) -> str | None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    for fk in inspector.get_foreign_keys(table_name):
        if fk.get("constrained_columns") == [column_name]:
            return fk.get("name")
    return None


def upgrade():
    bind = op.get_bind()
    dialect = bind.dialect.name

    # Deduplicate any accidental duplicate twitch_reward_mappings before adding unique constraint.
    op.execute(
        sa.text(
            """
            DELETE FROM twitch_reward_mappings
            WHERE id NOT IN (
                SELECT max_id FROM (
                    SELECT MAX(id) AS max_id
                    FROM twitch_reward_mappings
                    GROUP BY streamer_id, twitch_reward_id
                ) AS keep_rows
            )
            """
        )
    )

    if dialect == "sqlite":
        naming_convention = {
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        }
        with op.batch_alter_table(
            "user_inventory",
            recreate="always",
            naming_convention=naming_convention,
        ) as batch_op:
            batch_op.add_column(sa.Column("case_price_snapshot", sa.Integer(), nullable=True))
            batch_op.drop_constraint("fk_user_inventory_case_item_id_case_items", type_="foreignkey")
            batch_op.create_foreign_key(
                "fk_user_inventory_case_item_id_case_items",
                "case_items",
                ["case_item_id"],
                ["id"],
                ondelete="SET NULL",
            )
        with op.batch_alter_table("twitch_reward_mappings", recreate="always") as batch_op:
            batch_op.create_unique_constraint(
                "uq_twitch_reward_streamer_reward",
                ["streamer_id", "twitch_reward_id"],
            )
    else:
        op.add_column("user_inventory", sa.Column("case_price_snapshot", sa.Integer(), nullable=True))
        fk_name = _find_fk_name("user_inventory", "case_item_id")
        if fk_name:
            op.drop_constraint(fk_name, "user_inventory", type_="foreignkey")
        op.create_foreign_key(
            "fk_user_inventory_case_item_id_case_items",
            "user_inventory",
            "case_items",
            ["case_item_id"],
            ["id"],
            ondelete="SET NULL",
        )
        op.create_unique_constraint(
            "uq_twitch_reward_streamer_reward",
            "twitch_reward_mappings",
            ["streamer_id", "twitch_reward_id"],
        )

    op.create_index("ix_case_items_case_id", "case_items", ["case_id"], unique=False)
    op.create_index("ix_redemption_requests_user_id", "redemption_requests", ["user_id"], unique=False)
    op.create_index("ix_streamers_overlay_token", "streamers", ["overlay_token"], unique=False)
    op.create_index("ix_channel_moderators_user_id", "channel_moderators", ["user_id"], unique=False)
    op.create_index("ix_wallets_streamer_id", "wallets", ["streamer_id"], unique=False)


def downgrade():
    bind = op.get_bind()
    dialect = bind.dialect.name

    op.drop_index("ix_wallets_streamer_id", table_name="wallets")
    op.drop_index("ix_channel_moderators_user_id", table_name="channel_moderators")
    op.drop_index("ix_streamers_overlay_token", table_name="streamers")
    op.drop_index("ix_redemption_requests_user_id", table_name="redemption_requests")
    op.drop_index("ix_case_items_case_id", table_name="case_items")

    if dialect == "sqlite":
        naming_convention = {
            "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
        }
        with op.batch_alter_table("twitch_reward_mappings", recreate="always") as batch_op:
            batch_op.drop_constraint("uq_twitch_reward_streamer_reward", type_="unique")
        with op.batch_alter_table(
            "user_inventory",
            recreate="always",
            naming_convention=naming_convention,
        ) as batch_op:
            batch_op.drop_constraint("fk_user_inventory_case_item_id_case_items", type_="foreignkey")
            batch_op.create_foreign_key(
                "fk_user_inventory_case_item_id_case_items",
                "case_items",
                ["case_item_id"],
                ["id"],
            )
            batch_op.drop_column("case_price_snapshot")
    else:
        op.drop_constraint("uq_twitch_reward_streamer_reward", "twitch_reward_mappings", type_="unique")
        fk_name = _find_fk_name("user_inventory", "case_item_id")
        if fk_name:
            op.drop_constraint(fk_name, "user_inventory", type_="foreignkey")
        op.create_foreign_key(
            "user_inventory_case_item_id_fkey",
            "user_inventory",
            "case_items",
            ["case_item_id"],
            ["id"],
        )
        op.drop_column("user_inventory", "case_price_snapshot")
