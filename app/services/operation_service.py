import re

from sqlalchemy.exc import IntegrityError

from app import db
from app.models.economy import GameOperation


class OperationConflict(ValueError):
    pass


def begin_sqlite_write():
    """Reserve the SQLite writer before reading state used by a later write."""
    conn = db.session.connection()
    if conn.dialect.name == "sqlite" and not conn.connection.driver_connection.in_transaction:
        conn.exec_driver_sql("BEGIN IMMEDIATE")


def run_operation(user_id, streamer_id, request_id, action, execute):
    """Commit the receipt and all game effects together. Legacy callers may omit the key."""
    if request_id is not None and (
        not isinstance(request_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", request_id)
    ):
        raise ValueError("Некорректный request_id")

    try:
        begin_sqlite_write()
        receipt = None
        if request_id is not None:
            key = (user_id, streamer_id, request_id)
            previous = db.session.get(GameOperation, key)
            if previous is None:
                receipt = GameOperation(
                    user_id=user_id, streamer_id=streamer_id, request_id=request_id, action=action
                )
                db.session.add(receipt)
                try:
                    db.session.flush()
                except IntegrityError:
                    # Another database writer may have won the unique key after our read.
                    db.session.rollback()
                    previous = db.session.get(GameOperation, key)
                    if previous is None:
                        raise
            if previous is not None:
                if previous.action != action:
                    raise OperationConflict("Этот request_id уже использован для другой операции")
                result = previous.result
                db.session.commit()
                return result

        result = execute()
        if receipt is not None:
            receipt.result = result
        db.session.commit()
        return result
    except Exception:
        db.session.rollback()
        raise
