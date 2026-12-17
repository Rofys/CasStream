"""Keep Twitch purchase keys independently of the short-lived delivery log."""
from alembic import op
import sqlalchemy as sa

revision = "e6b04c3912fa"
down_revision = "d9a8b7c6e5f4"
branch_labels = None
depends_on = None


def upgrade():
    receipts = op.create_table(
        "twitch_redemption_receipts",
        sa.Column("streamer_id", sa.Integer(), sa.ForeignKey("streamers.id"), primary_key=True),
        sa.Column("redemption_id", sa.String(128), primary_key=True),
    )
    # Older delivery logs may have expired. Recover paid purchases from the ledger too.
    tx = sa.table("transactions", sa.column("wallet_id"), sa.column("tx_type"),
                  sa.column("metadata_json", sa.JSON))
    wallets = sa.table("wallets", sa.column("id"), sa.column("streamer_id"))
    logs = sa.table("twitch_event_logs", sa.column("streamer_id"), sa.column("status"),
                    sa.column("payload_json", sa.JSON))
    paid = sa.select(
        wallets.c.streamer_id, tx.c.metadata_json["redemption_id"].as_string().label("rid")
    ).select_from(tx.join(wallets, tx.c.wallet_id == wallets.c.id)).where(tx.c.tx_type == "twitch_redeem")
    handled = sa.select(
        logs.c.streamer_id, logs.c.payload_json["event"]["id"].as_string().label("rid")
    ).where(logs.c.status.in_(["processed", "fulfill_pending", "refunding", "refund_failed",
                              "refunded", "refund_skipped", "sync_abandoned"]))
    keys = paid.union_all(handled).subquery()
    rid = sa.func.trim(keys.c.rid)
    unique_keys = sa.select(keys.c.streamer_id, rid).where(
        keys.c.streamer_id.is_not(None), rid != ""
    ).distinct()
    op.execute(receipts.insert().from_select(["streamer_id", "redemption_id"], unique_keys))


def downgrade():
    op.drop_table("twitch_redemption_receipts")
