"""Read a single SQL snapshot of channel purchases, including permanent offers."""
from collections import defaultdict

from sqlalchemy import and_, null, select, union_all
from sqlalchemy.orm import aliased

from app import db
from app.models import Transaction, TreeItem, TreeOffer, TreeReceipt, Wallet


def _snapshot(channel_id):
    # A purchase can commit between separate reads even inside READ COMMITTED.
    receipts = (select(TreeReceipt.user_id, TreeReceipt.request_id, TreeReceipt.offer_id,
                       TreeReceipt.expected_price, TreeReceipt.result, TreeOffer.design,
                       TreeOffer.season_id, null().label("tx_id"), null().label("balance_after"),
                       null().label("wallet_balance"), db.cast(null(), db.Integer).label("item_id"))
                .outerjoin(TreeOffer, and_(TreeOffer.id == TreeReceipt.offer_id,
                                           TreeOffer.streamer_id == channel_id))
                .where(TreeReceipt.streamer_id == channel_id))
    later = aliased(Transaction)
    latest = ~select(later.id).where(later.wallet_id == Wallet.id, later.id > Transaction.id).exists()
    debits = (select(Wallet.user_id, null(), null(), Transaction.amount, Transaction.metadata_json,
                     null(), null(), Transaction.id, Transaction.balance_after,
                     db.case((latest, Wallet.balance)), null())
              .join(Transaction, Transaction.wallet_id == Wallet.id)
              .where(Wallet.streamer_id == channel_id, Transaction.tx_type == "tree_purchase"))
    items = (select(TreeItem.user_id, null(), null(), null(), null(), TreeItem.design,
                    TreeItem.season_id, null(), null(), null(), TreeItem.id)
             .where(TreeItem.streamer_id == channel_id, TreeItem.source == "purchase"))
    return db.session.execute(union_all(receipts, debits, items))


def reconcile(channel):
    receipts, items, debits = [], {}, defaultdict(list)
    issues = []
    count = 0
    for row in _snapshot(channel.id):
        if row.item_id is not None:
            items[row.item_id] = row
        elif row.tx_id is not None:
            count += 1
            meta = row.result if isinstance(row.result, dict) else {}
            request_id = meta.get("request_id")
            if isinstance(request_id, str):
                debits[row.user_id, request_id].append(row)
            else:
                issues.append(dict(code="debit_without_receipt", transaction_id=row.tx_id))
            if row.wallet_balance is not None and row.wallet_balance != row.balance_after:
                issues.append(dict(code="wallet_mismatch", transaction_id=row.tx_id))
        else:
            receipts.append(row)

    claimed = set()
    for receipt in sorted(receipts, key=lambda r: (r.user_id, r.request_id)):
        uid = receipt.user_id
        ref = dict(user_id=uid, offer_id=receipt.offer_id)
        result = receipt.result if isinstance(receipt.result, dict) else {}
        matched = debits.pop((uid, receipt.request_id), [])
        if not matched:
            issues.append(dict(code="missing_debit", **ref))
        if len(matched) > 1:
            issues.append(dict(code="duplicate_debit", **ref))
        for tx in matched:
            # The first SELECT names the amount column expected_price for all rows.
            if (receipt.expected_price <= 0 or tx.expected_price != -receipt.expected_price
                    or type(tx.result.get("offer_id")) is not int or tx.result["offer_id"] != receipt.offer_id
                    or type(result.get("balance")) is not int or result["balance"] != tx.balance_after
                    or tx.balance_after < 0):
                issues.append(dict(code="debit_mismatch", transaction_id=tx.tx_id, **ref))
        if receipt.design is None:
            issues.append(dict(code="invalid_offer", **ref))
        payload = result.get("item")
        item_id = payload.get("item_id") if isinstance(payload, dict) else None
        item = items.get(item_id) if type(item_id) is int else None
        if item is None:
            issues.append(dict(code="missing_item", **ref))
        elif (item.user_id != uid or item.design != receipt.design
              or item.season_id != receipt.season_id or item.design != payload.get("design")):
            issues.append(dict(code="item_mismatch", **ref))
        elif item_id in claimed:
            issues.append(dict(code="duplicate_receipt", item_id=item_id, **ref))
        else:
            claimed.add(item_id)

    for group in debits.values():
        issues.extend(dict(code="debit_without_receipt", transaction_id=tx.tx_id) for tx in group)
    issues.extend(dict(code="item_without_receipt", item_id=i) for i in items.keys() - claimed)
    issues.sort(key=lambda issue: tuple(sorted(issue.items())))
    return dict(receipts=len(receipts), debits=count, items=len(items), issues=issues)
