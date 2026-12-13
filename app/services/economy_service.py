from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app import db
from app.models import Wallet, Transaction, Streamer, Currency
from app.utils.validation import INT64_MAX, parse_strict_int


class InsufficientFundsError(ValueError):
    pass


def get_wallet_readonly(user_id, streamer_id):
    """Fetches a wallet without creating a DB row (safe for read-only GET routes)."""
    return Wallet.query.filter_by(user_id=user_id, streamer_id=streamer_id).first()


def get_or_create_wallet(user_id, streamer_id, commit=True):
    wallet = Wallet.query.filter_by(user_id=user_id, streamer_id=streamer_id).first()
    if wallet is None:
        try:
            with db.session.begin_nested():
                wallet = Wallet(user_id=user_id, streamer_id=streamer_id, balance=0)
                db.session.add(wallet)
                db.session.flush()
            if commit:
                db.session.commit()
        except IntegrityError:
            wallet = Wallet.query.filter_by(user_id=user_id, streamer_id=streamer_id).first()
            if wallet is None:
                raise
    return wallet


def change_balance(
    user_id,
    streamer_id,
    amount,
    tx_type,
    actor_id=None,
    reason=None,
    metadata=None,
    commit=True,
):
    amount = parse_strict_int(amount, "Сумма", min_value=-INT64_MAX, max_value=INT64_MAX)
    if amount == 0:
        raise ValueError("Сумма не может быть равна нулю")

    try:
        wallet = (
            Wallet.query.filter_by(user_id=user_id, streamer_id=streamer_id)
            .populate_existing()
            .with_for_update()
            .first()
        )
        if wallet is None:
            get_or_create_wallet(user_id, streamer_id, commit=False)
            wallet = (
                Wallet.query.filter_by(user_id=user_id, streamer_id=streamer_id)
                .populate_existing()
                .with_for_update()
                .first()
            )
        new_balance = wallet.balance + amount
        if new_balance < 0:
            raise InsufficientFundsError("Недостаточно средств")
        if new_balance > INT64_MAX:
            raise ValueError("Превышен максимально допустимый баланс кошелька")

        wallet.balance = new_balance
        db.session.flush()

        transaction = Transaction(
            wallet_id=wallet.id,
            amount=amount,
            balance_after=wallet.balance,
            tx_type=tx_type,
            actor_id=actor_id,
            reason=reason,
            metadata_json=metadata,
        )
        db.session.add(transaction)
        if commit:
            db.session.commit()
        return wallet, transaction
    except Exception:
        if commit:
            db.session.rollback()
        raise


def get_user_wallets(user_id):
    wallets = (
        Wallet.query.options(
            joinedload(Wallet.streamer).joinedload(Streamer.currency)
        )
        .filter_by(user_id=user_id)
        .all()
    )
    result = []
    for wallet in wallets:
        streamer = wallet.streamer
        currency = streamer.currency if streamer is not None else None
        result.append({
            "wallet": wallet,
            "streamer": streamer,
            "currency": currency,
        })
    return result


def get_wallet_transactions(wallet_id, limit=20):
    return (
        Transaction.query.filter_by(wallet_id=wallet_id)
        .order_by(Transaction.created_at.desc(), Transaction.id.desc())
        .limit(limit)
        .all()
    )


def get_wallets_transactions_batch(wallet_ids, per_wallet_limit=50):
    """Fetches up to per_wallet_limit recent transactions per wallet in a single SQL query."""
    if not wallet_ids:
        return {}
    from sqlalchemy import func

    ranked = (
        db.session.query(
            Transaction.id.label("tx_id"),
            func.row_number()
            .over(
                partition_by=Transaction.wallet_id,
                order_by=(Transaction.created_at.desc(), Transaction.id.desc()),
            )
            .label("rn"),
        )
        .filter(Transaction.wallet_id.in_(wallet_ids))
        .subquery()
    )
    txs = (
        Transaction.query.join(ranked, Transaction.id == ranked.c.tx_id)
        .filter(ranked.c.rn <= per_wallet_limit)
        .order_by(Transaction.wallet_id.asc(), Transaction.created_at.desc(), Transaction.id.desc())
        .all()
    )
    grouped = {wid: [] for wid in wallet_ids}
    for tx in txs:
        grouped.setdefault(tx.wallet_id, []).append(tx)
    return grouped
