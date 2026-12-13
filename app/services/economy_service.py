from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload

from app import db
from app.models import Wallet, Transaction, Streamer, Currency


class InsufficientFundsError(ValueError):
    pass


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
    if isinstance(amount, bool):
        raise ValueError("Сумма должна быть целым числом")
    if not isinstance(amount, int):
        if isinstance(amount, float) and not amount.is_integer():
            raise ValueError("Сумма должна быть целым числом")
        try:
            amount = int(amount)
        except (TypeError, ValueError):
            raise ValueError("Сумма должна быть целым числом")
    if amount == 0:
        raise ValueError("Сумма не может быть равна нулю")

    try:
        wallet = (
            Wallet.query.filter_by(user_id=user_id, streamer_id=streamer_id)
            .with_for_update()
            .first()
        )
        if wallet is None:
            get_or_create_wallet(user_id, streamer_id, commit=False)
            wallet = (
                Wallet.query.filter_by(user_id=user_id, streamer_id=streamer_id)
                .with_for_update()
                .first()
            )
        if wallet.balance + amount < 0:
            raise InsufficientFundsError("Недостаточно средств")

        wallet.balance += amount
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
        .order_by(Transaction.created_at.desc())
        .limit(limit)
        .all()
    )
