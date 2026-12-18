from datetime import datetime

from sqlalchemy import BigInteger, String, Boolean, DateTime, ForeignKey, Integer, Text, JSON, UniqueConstraint, Index, true
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app import db
from app.utils.time import utcnow


class Streamer(db.Model):
    __tablename__ = "streamers"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), unique=True, nullable=False)
    slug: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    bio: Mapped[str | None] = mapped_column(Text, nullable=True)
    socials_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    is_live: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    stream_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    last_status_check: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    twitch_access_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    twitch_refresh_token_enc: Mapped[str | None] = mapped_column(Text, nullable=True)
    token_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    custom_bonus_setting: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    banner_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    custom_avatar_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    theme_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    overlay_token: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    purchases_enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    controls_version: Mapped[int] = mapped_column(default=1, server_default="1")
    overlay_widgets: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    overlay_version: Mapped[int] = mapped_column(Integer, default=1, server_default="1", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    user: Mapped["User"] = relationship("User", back_populates="streamer")
    currency: Mapped["Currency | None"] = relationship("Currency", back_populates="streamer", uselist=False)

    @property
    def effective_avatar_url(self) -> str | None:
        if self.custom_avatar_url:
            return self.custom_avatar_url
        if self.user is not None:
            return self.user.avatar_url
        return None


class ChannelModerator(db.Model):
    __tablename__ = "channel_moderators"
    __table_args__ = (
        UniqueConstraint("streamer_id", "user_id", name="uq_channel_moderator_streamer_user"),
        Index("ix_channel_moderators_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    assigned_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class TwitchRewardMapping(db.Model):
    __tablename__ = "twitch_reward_mappings"
    __table_args__ = (
        UniqueConstraint("streamer_id", "twitch_reward_id", name="uq_twitch_reward_streamer_reward"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), nullable=False)
    twitch_reward_id: Mapped[str] = mapped_column(String(100), nullable=False)
    reward_title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    currency_amount: Mapped[int] = mapped_column(Integer, nullable=False)
    twitch_cost: Mapped[int | None] = mapped_column(Integer, nullable=True)
    managed_by_app: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class TwitchRedemptionReceipt(db.Model):
    """One decision per channel purchase, even across distinct EventSub deliveries."""
    __tablename__ = "twitch_redemption_receipts"

    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), primary_key=True)
    redemption_id: Mapped[str] = mapped_column(String(128), primary_key=True)


class TwitchEventLog(db.Model):
    __tablename__ = "twitch_event_logs"
    __table_args__ = (
        Index("ix_twitch_event_logs_created_at", "created_at"),
        Index("ix_twitch_event_logs_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    event_type: Mapped[str] = mapped_column(String(100), nullable=False)
    streamer_id: Mapped[int | None] = mapped_column(ForeignKey("streamers.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    payload_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    retry_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0", nullable=False)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    next_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class StreamAlert(db.Model):
    __tablename__ = "stream_alerts"
    __table_args__ = (
        Index("ix_stream_alerts_created_at", "created_at"),
        Index("ix_stream_alerts_streamer_id_id", "streamer_id", "id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), nullable=False)
    alert_type: Mapped[str] = mapped_column(String(30), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    subtitle: Mapped[str | None] = mapped_column(String(500), nullable=True)
    rarity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    amount: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    actor_name: Mapped[str | None] = mapped_column(String(100), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
