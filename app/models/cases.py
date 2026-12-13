from datetime import datetime

from sqlalchemy import String, Boolean, DateTime, ForeignKey, Integer, Text, JSON, CheckConstraint, UniqueConstraint, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app import db
from app.utils.time import utcnow


class PrizeTemplate(db.Model):
    __tablename__ = "prize_templates"

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    default_rarity: Mapped[str | None] = mapped_column(String(20), nullable=True)
    icon_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Case(db.Model):
    __tablename__ = "cases"
    __table_args__ = (
        Index("ix_cases_streamer_active", "streamer_id", "is_active"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    image_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    price: Mapped[int] = mapped_column(Integer, nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class CaseItem(db.Model):
    __tablename__ = "case_items"

    id: Mapped[int] = mapped_column(primary_key=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("cases.id"), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    icon_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    rarity: Mapped[str] = mapped_column(String(20), nullable=False)
    item_type: Mapped[str] = mapped_column(String(20), nullable=False)
    currency_amount: Mapped[int | None] = mapped_column(Integer, nullable=True)
    weight: Mapped[int] = mapped_column(Integer, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    case: Mapped["Case"] = relationship("Case")

    __table_args__ = (
        CheckConstraint("weight > 0", name="ck_case_item_weight_positive"),
        Index("ix_case_items_case_id", "case_id"),
    )


class UserInventory(db.Model):
    __tablename__ = "user_inventory"
    __table_args__ = (
        Index("ix_user_inventory_user_created", "user_id", "created_at"),
        Index("ix_user_inventory_streamer_id", "streamer_id"),
        Index("ix_user_inventory_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), nullable=False)
    case_item_id: Mapped[int | None] = mapped_column(
        ForeignKey("case_items.id", ondelete="SET NULL"), nullable=True
    )
    item_title_snapshot: Mapped[str] = mapped_column(String(255), nullable=False)
    item_rarity_snapshot: Mapped[str] = mapped_column(String(20), nullable=False)
    case_price_snapshot: Mapped[int | None] = mapped_column(Integer, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="in_inventory", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    case_item: Mapped["CaseItem | None"] = relationship("CaseItem")


class RedemptionRequest(db.Model):
    __tablename__ = "redemption_requests"
    __table_args__ = (
        UniqueConstraint("inventory_id", name="uq_redemption_inventory"),
        Index("ix_redemption_requests_streamer_status", "streamer_id", "status"),
        Index("ix_redemption_requests_user_id", "user_id"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    inventory_id: Mapped[int] = mapped_column(ForeignKey("user_inventory.id"), nullable=False)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), nullable=False)
    user_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", nullable=False)
    processed_by_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    processor_comment: Mapped[str | None] = mapped_column(Text, nullable=True)
    refunded: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    inventory_item: Mapped["UserInventory"] = relationship("UserInventory")
