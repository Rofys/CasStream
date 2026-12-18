from datetime import date, datetime

from sqlalchemy import (
    JSON, BigInteger, CheckConstraint, ForeignKey, ForeignKeyConstraint,
    Index, String, UniqueConstraint, false, true,
)
from sqlalchemy.orm import Mapped, mapped_column

from app import db
from app.utils.time import utcnow


def _naive_utcnow() -> datetime:
    return utcnow().replace(tzinfo=None)


class Season(db.Model):
    __tablename__ = "seasons"
    __table_args__ = (
        CheckConstraint("starts_at < ends_at", name="season_interval"),
        CheckConstraint("capacity BETWEEN 1 AND 2000", name="season_capacity"),
        UniqueConstraint("streamer_id", "starts_at"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"))
    starts_at: Mapped[datetime]
    ends_at: Mapped[datetime]
    enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    ended_early: Mapped[bool] = mapped_column(default=False, server_default=false())
    capacity: Mapped[int] = mapped_column(default=20, server_default="20")
    paused: Mapped[bool] = mapped_column(default=False, server_default=false())
    placements_enabled: Mapped[bool] = mapped_column(default=True, server_default=true())
    goals: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    version: Mapped[int] = mapped_column(default=1, server_default="1")


class SeasonVisit(db.Model):
    __tablename__ = "season_visits"
    __table_args__ = (Index("ix_season_visits_season_day", "season_id", "day"),)

    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    day: Mapped[date] = mapped_column(primary_key=True)


class TreeParticipant(db.Model):
    __tablename__ = "tree_participants"
    __table_args__ = (
        UniqueConstraint("season_id", "user_id"),
        UniqueConstraint("season_id", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    nickname: Mapped[str] = mapped_column(String(100))
    revision: Mapped[int] = mapped_column(default=0, server_default="0")
    hidden: Mapped[bool] = mapped_column(default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(default=_naive_utcnow)
    free_claimed: Mapped[bool] = mapped_column(default=False, server_default=false())


class TreeItem(db.Model):
    __tablename__ = "tree_items"
    __table_args__ = (
        UniqueConstraint("streamer_id", "user_id", "design"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"))
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    design: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(100))
    source: Mapped[str] = mapped_column(String(32), default="free", server_default="free")
    acquired_at: Mapped[datetime] = mapped_column(default=_naive_utcnow)
    season_id: Mapped[int | None] = mapped_column(ForeignKey("seasons.id", name="fk_tree_items_season"))


class TreeDesign(db.Model):
    __tablename__ = "tree_designs"

    design: Mapped[str] = mapped_column(String(64), primary_key=True)
    title: Mapped[str] = mapped_column(String(100))
    category: Mapped[str] = mapped_column(String(32))
    global_price: Mapped[int | None] = mapped_column()
    starter: Mapped[bool] = mapped_column(default=False, server_default=false())


class TreeOffer(db.Model):
    __tablename__ = "tree_offers"
    __table_args__ = (
        CheckConstraint("price > 0", name="positive_tree_offer_price"),
        Index("ix_tree_offers_catalog", "streamer_id", "enabled", "season_id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"))
    season_id: Mapped[int | None] = mapped_column(ForeignKey("seasons.id"))
    design: Mapped[str] = mapped_column(ForeignKey("tree_designs.design"))
    price: Mapped[int] = mapped_column(BigInteger)
    enabled: Mapped[bool] = mapped_column(default=True, server_default=true())


class TreeReceipt(db.Model):
    __tablename__ = "tree_receipts"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    streamer_id: Mapped[int] = mapped_column(ForeignKey("streamers.id"), primary_key=True)
    request_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    offer_id: Mapped[int] = mapped_column(ForeignKey("tree_offers.id"))
    expected_price: Mapped[int] = mapped_column(BigInteger)
    result: Mapped[dict] = mapped_column(JSON)


class TreePlacement(db.Model):
    __tablename__ = "tree_placements"
    __table_args__ = (
        UniqueConstraint("participant_id", "slot_id"),
        UniqueConstraint("participant_id", "item_id"),
        UniqueConstraint("participant_id", "id"),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    participant_id: Mapped[int] = mapped_column(ForeignKey("tree_participants.id"))
    item_id: Mapped[int] = mapped_column(ForeignKey("tree_items.id"))
    slot_id: Mapped[str] = mapped_column(String(32))


class TreeBranch(db.Model):
    __tablename__ = "tree_branches"
    __table_args__ = (
        CheckConstraint("tree_number BETWEEN 1 AND 100", name="branch_tree_number"),
        UniqueConstraint("season_id", "tree_number", "slot_id", name="uq_branch_tree_slot"),
        UniqueConstraint("participant_id"),
        ForeignKeyConstraint(["season_id", "participant_id"], ["tree_participants.season_id", "tree_participants.id"]),
        ForeignKeyConstraint(["participant_id", "placement_id"], ["tree_placements.participant_id", "tree_placements.id"]),
        {"sqlite_autoincrement": True},
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    season_id: Mapped[int]
    tree_number: Mapped[int] = mapped_column(default=1, server_default="1")
    participant_id: Mapped[int]
    slot_id: Mapped[str] = mapped_column(String(32))
    placement_id: Mapped[int]


class WinterPilot(db.Model):
    __tablename__ = "winter_pilot"
    __table_args__ = (
        CheckConstraint("id = 1", name="pilot_singleton"),
        CheckConstraint("participant_limit > 0", name="pilot_positive_limit"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False, default=1)
    enabled: Mapped[bool] = mapped_column(default=False, server_default=false())
    participant_limit: Mapped[int] = mapped_column(default=100, server_default="100")
    version: Mapped[int] = mapped_column(default=1, server_default="1")


class PilotSeason(db.Model):
    __tablename__ = "pilot_seasons"

    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id"), primary_key=True)
    invite_only: Mapped[bool] = mapped_column(default=True, server_default=true())
    version: Mapped[int] = mapped_column(default=1, server_default="1")


class PilotInvite(db.Model):
    __tablename__ = "pilot_invites"

    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id"), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)


class PilotBadge(db.Model):
    __tablename__ = "pilot_badges"
    __table_args__ = (CheckConstraint("rank BETWEEN 1 AND 20", name="pilot_badge_rank"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    rank: Mapped[int] = mapped_column(unique=True)
    season_id: Mapped[int] = mapped_column(ForeignKey("seasons.id"))
    created_at: Mapped[datetime] = mapped_column(default=_naive_utcnow)
