from datetime import datetime

from sqlalchemy import String, DateTime, ForeignKey, BigInteger, Integer, Text, JSON, CheckConstraint, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app import db
from app.utils.time import utcnow


class Currency(db.Model):
    __tablename__ = "currencies"

    id: Mapped[int] = mapped_column(primary_key=True)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), unique=True, nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    symbol: Mapped[str] = mapped_column(String(20), nullable=False)
    icon_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    streamer: Mapped["Streamer"] = relationship("Streamer", back_populates="currency")


class Wallet(db.Model):
    __tablename__ = "wallets"
    __table_args__ = (
        UniqueConstraint("user_id", "streamer_id", name="uq_wallet_user_streamer"),
        CheckConstraint("balance >= 0", name="ck_wallet_balance_nonnegative"),
        Index("ix_wallets_streamer_id", "streamer_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), nullable=False)
    balance: Mapped[int] = mapped_column(BigInteger, default=0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    streamer: Mapped["Streamer"] = relationship("Streamer")


class Transaction(db.Model):
    __tablename__ = "transactions"
    __table_args__ = (
        Index("ix_transactions_wallet_created", "wallet_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    wallet_id: Mapped[int] = mapped_column(ForeignKey("wallets.id"), nullable=False)
    amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    balance_after: Mapped[int] = mapped_column(BigInteger, nullable=False)
    tx_type: Mapped[str] = mapped_column(String(50), nullable=False)
    actor_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class GameOperation(db.Model):
    __tablename__ = "game_operations"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    result: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
