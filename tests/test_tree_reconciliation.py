import pytest

from app import db
from app.models import Streamer, Transaction, TreeItem, TreeOffer, TreeReceipt, Wallet
from app.services.economy_service import change_balance
from app.services.tree_reconciliation import reconcile
from test_tree_shop import BUY, order, store, viewer


@pytest.fixture
def bought(app, store):
    assert viewer(app).post(BUY, json=order()).status_code == 200
    return db.session.get(Streamer, 1)


def test_snapshot_uses_receipt_price_and_historical_balance(bought, app):
    assert viewer(app).post(BUY, json=dict(order(), offer_id=10, expected_price=50)).status_code == 200
    db.session.get(TreeOffer, 9).price = 999
    change_balance(3, 1, 10, "other")
    assert reconcile(bought) == dict(receipts=2, debits=2, items=2, issues=[])
    assert reconcile(db.session.get(Streamer, 2)) == dict(receipts=0, debits=0, items=0, issues=[])


@pytest.mark.parametrize("model,codes", [
    (TreeReceipt, {"debit_without_receipt", "item_without_receipt"}),
    (TreeItem, {"missing_item"}),
    (Transaction, {"missing_debit"}),
])
def test_missing_rows_and_rollback(bought, model, codes):
    model.query.delete()
    assert {i["code"] for i in reconcile(bought)["issues"]} == codes
    db.session.rollback()
    assert not reconcile(bought)["issues"]


def test_duplicate_and_mismatches(bought):
    tx = Transaction.query.one()
    db.session.add(Transaction(wallet_id=tx.wallet_id, tx_type=tx.tx_type, amount=-3,
                               balance_after=100, metadata_json=tx.metadata_json))
    TreeItem.query.one().design = "wrong"
    db.session.flush()
    assert {i["code"] for i in reconcile(bought)["issues"]} == {
        "duplicate_debit", "debit_mismatch", "wallet_mismatch", "item_mismatch", "item_without_receipt"}
    assert Wallet.query.one().balance == 650


def test_malformed_private_data(bought):
    Transaction.query.one().metadata_json = {"request_id": ["secret"]}
    TreeReceipt.query.one().result = {"item": {"item_id": ["secret"]}}
    db.session.flush()
    report = reconcile(bought)
    assert "secret" not in str(report)
    assert {i["code"] for i in report["issues"]} == {
        "missing_item", "missing_debit", "item_without_receipt", "debit_without_receipt"}
