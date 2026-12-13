from datetime import datetime, timezone

from sqlalchemy import String, Boolean, DateTime, ForeignKey, Integer, BigInteger, JSON, Index, text
from sqlalchemy.orm import Mapped, mapped_column

from app import db


def utcnow():
    return datetime.now(timezone.utc)


class GameConfig(db.Model):
    __tablename__ = "game_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    game_key: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    min_bet: Mapped[int] = mapped_column(Integer, nullable=False)
    max_bet: Mapped[int] = mapped_column(Integer, nullable=False)
    config_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
    updated_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class BlackjackSession(db.Model):
    __tablename__ = "blackjack_sessions"
    __table_args__ = (
        Index("ix_blackjack_sessions_user_streamer_status", "user_id", "streamer_id", "status"),
        Index(
            "uq_blackjack_active_user_streamer",
            "user_id",
            "streamer_id",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), nullable=False)
    bet_amount: Mapped[int] = mapped_column(BigInteger, nullable=False)
    deck_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    player_hand_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    dealer_hand_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)
