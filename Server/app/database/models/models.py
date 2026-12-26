from sqlalchemy import (
    BigInteger,
    Column,
    Integer,
    String,
    Float,
    ForeignKey,
    DateTime,
    Text,
    UniqueConstraint,
    Boolean,
    JSON,
    Enum,
    Numeric,
    CheckConstraint,
    Index,
    text,
)
from sqlalchemy.orm import relationship
from app.database.base import Base
from app.core.time import utcnow_naive
import enum
from app.database.models.user import User
from app.core.enums import AuctionStatus
from sqlalchemy.orm import Session
from uuid import uuid4
from decimal import Decimal

# Hero class is now only in hero.py

class ItemType(enum.Enum):
    equipment = "equipment"
    artifact = "artifact"
    resource = "resource"
    material = "material"
    consumable = "consumable"
    weapon = "weapon"
    armor = "armor"
    helmet = "helmet"

class SlotType(enum.Enum):
    weapon = "weapon"
    helmet = "helmet"
    spacesuit = "spacesuit"
    boots = "boots"
    artifact = "artifact"
    shield = "shield"
    gadget = "gadget"
    implant = "implant"
    utility_belt = "utility_belt"

class Item(Base):
    __tablename__ = "items"
    property_revision = Column(BigInteger, nullable=False, default=1, server_default="1")

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String, nullable=False)
    description = Column(Text, nullable=True)
    type = Column(Enum(ItemType), nullable=False, default=ItemType.equipment)
    combat_metadata = Column(JSON, nullable=True)
    bonus_strength = Column(Integer, default=0)
    bonus_agility = Column(Integer, default=0)
    bonus_intelligence = Column(Integer, default=0)
    bonus_endurance = Column(Integer, default=0)
    bonus_speed = Column(Integer, default=0)
    bonus_health = Column(Integer, default=0)
    bonus_defense = Column(Integer, default=0)
    bonus_luck = Column(Integer, default=0)
    slot_type = Column(String, nullable=False, default="weapon")

    stash_items = relationship("Stash", back_populates="item")
    auctions = relationship("Auction", back_populates="item")
    equipped_in = relationship("Equipment", back_populates="item")

class Stash(Base):
    __tablename__ = "stash"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("items.id"), nullable=False)
    quantity = Column(Integer, default=1)
    __table_args__ = (UniqueConstraint('user_id', 'item_id', name='_user_item_uc'),)

    owner = relationship("User", back_populates="items")
    item = relationship("Item", back_populates="stash_items")


class ItemInstance(Base):
    """
    Owned item instance.

    This is the canonical unit used by the inventory grid and equipment.
    Stackables store quantity on the instance; non-stackables use qty=1.
    """

    __tablename__ = "item_instances"
    property_revision = Column(BigInteger, nullable=False, default=1, server_default="1")

    id = Column(Integer, primary_key=True, index=True)
    owner_user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    template_item_id = Column(Integer, ForeignKey("items.id"), nullable=False, index=True)
    stack_qty = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)

    owner = relationship("User")
    template = relationship("Item")


class InventorySlot(Base):
    """
    Fixed 100-slot (5x20) inventory grid for a user.
    """

    __tablename__ = "inventory_slots"

    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    slot_index = Column(Integer, nullable=False, index=True)
    item_instance_id = Column(Integer, ForeignKey("item_instances.id"), nullable=True, index=True)
    updated_at = Column(DateTime, default=utcnow_naive, nullable=False)

    __table_args__ = (
        UniqueConstraint("user_id", "slot_index", name="uq_inventory_slot_user_index"),
    )

    owner = relationship("User")
    item_instance = relationship("ItemInstance")


class ItemLocationState(str, enum.Enum):
    """Canonical lifecycle/location for one physical ``ItemInstance``.

    ``QUARANTINED`` is intentionally explicit: legacy rows which reference an
    instance through more than one ownership projection are preserved but are
    unavailable until an operator resolves the audit record.
    """

    WAREHOUSE = "WAREHOUSE"
    EQUIPPED = "EQUIPPED"
    AUCTION_ESCROW = "AUCTION_ESCROW"
    CRAFT_RESERVED = "CRAFT_RESERVED"
    CONSUMED = "CONSUMED"
    DELETED = "DELETED"
    QUARANTINED = "QUARANTINED"


class ItemOwnership(Base):
    """Database-enforced canonical location for one physical item instance.

    Legacy ``InventorySlot``, ``Equipment`` and ``Auction`` rows remain as
    compatibility/projection records.  New movement code locks this row first;
    partial unique indexes and state checks make duplicate live ownership
    impossible even when two requests race.
    """

    __tablename__ = "item_ownership"

    id = Column(Integer, primary_key=True, index=True)
    item_instance_id = Column(
        Integer,
        ForeignKey("item_instances.id", ondelete="RESTRICT"),
        nullable=False,
        unique=True,
        index=True,
    )
    owner_user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    location_type = Column(String(32), nullable=False, default=ItemLocationState.WAREHOUSE.value, index=True)
    hero_id = Column(Integer, ForeignKey("heroes.id", ondelete="RESTRICT"), nullable=True, index=True)
    equipment_slot = Column(String(64), nullable=True)
    warehouse_x = Column(Integer, nullable=True)
    warehouse_y = Column(Integer, nullable=True)
    auction_id = Column(Integer, ForeignKey("auctions.id", ondelete="RESTRICT"), nullable=True, index=True)
    auction_lot_id = Column(Integer, ForeignKey("auction_lots.id", ondelete="RESTRICT"), nullable=True, index=True)
    craft_job_id = Column(Integer, ForeignKey("craft_queue.id", ondelete="RESTRICT"), nullable=True, index=True)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False)
    # Immutable source provenance for canonical physical grants (raid reward,
    # crafting output and future audited producers). Legacy rows retain {}.
    provenance_snapshot = Column(JSON, nullable=False, default=dict)

    __table_args__ = (
        CheckConstraint(
            "location_type IN ('WAREHOUSE','EQUIPPED','AUCTION_ESCROW','CRAFT_RESERVED','CONSUMED','DELETED','QUARANTINED')",
            name="ck_item_ownership_location_type",
        ),
        CheckConstraint("version >= 1", name="ck_item_ownership_version_positive"),
        CheckConstraint("(warehouse_x IS NULL AND warehouse_y IS NULL) OR (warehouse_x >= 0 AND warehouse_y >= 0)", name="ck_item_ownership_grid_nonnegative"),
        CheckConstraint(
            "(location_type <> 'WAREHOUSE' OR (hero_id IS NULL AND equipment_slot IS NULL AND auction_id IS NULL AND auction_lot_id IS NULL AND craft_job_id IS NULL))",
            name="ck_item_ownership_warehouse_exclusive",
        ),
        CheckConstraint(
            "(location_type <> 'EQUIPPED' OR (hero_id IS NOT NULL AND equipment_slot IS NOT NULL AND warehouse_x IS NULL AND warehouse_y IS NULL AND auction_id IS NULL AND auction_lot_id IS NULL AND craft_job_id IS NULL))",
            name="ck_item_ownership_equipped_exclusive",
        ),
        CheckConstraint(
            "(location_type <> 'AUCTION_ESCROW' OR (hero_id IS NULL AND equipment_slot IS NULL AND warehouse_x IS NULL AND warehouse_y IS NULL AND craft_job_id IS NULL AND ((auction_id IS NOT NULL) <> (auction_lot_id IS NOT NULL))))",
            name="ck_item_ownership_auction_exclusive",
        ),
        CheckConstraint(
            "(location_type <> 'CRAFT_RESERVED' OR (hero_id IS NULL AND equipment_slot IS NULL AND warehouse_x IS NULL AND warehouse_y IS NULL AND auction_id IS NULL AND auction_lot_id IS NULL AND craft_job_id IS NOT NULL))",
            name="ck_item_ownership_craft_exclusive",
        ),
        CheckConstraint(
            "(location_type NOT IN ('CONSUMED','DELETED','QUARANTINED') OR (hero_id IS NULL AND equipment_slot IS NULL AND warehouse_x IS NULL AND warehouse_y IS NULL AND auction_id IS NULL AND auction_lot_id IS NULL AND craft_job_id IS NULL))",
            name="ck_item_ownership_terminal_exclusive",
        ),
        Index(
            "uq_item_ownership_warehouse_cell",
            "owner_user_id", "warehouse_x", "warehouse_y",
            unique=True,
            postgresql_where=text("location_type = 'WAREHOUSE' AND warehouse_x IS NOT NULL AND warehouse_y IS NOT NULL"),
            sqlite_where=text("location_type = 'WAREHOUSE' AND warehouse_x IS NOT NULL AND warehouse_y IS NOT NULL"),
        ),
        Index(
            "uq_item_ownership_equipment_slot",
            "hero_id", "equipment_slot",
            unique=True,
            postgresql_where=text("location_type = 'EQUIPPED'"),
            sqlite_where=text("location_type = 'EQUIPPED'"),
        ),
        Index(
            "uq_item_ownership_active_auction_id",
            "auction_id",
            unique=True,
            postgresql_where=text("location_type = 'AUCTION_ESCROW' AND auction_id IS NOT NULL"),
            sqlite_where=text("location_type = 'AUCTION_ESCROW' AND auction_id IS NOT NULL"),
        ),
        Index(
            "uq_item_ownership_active_auction_lot",
            "auction_lot_id",
            unique=True,
            postgresql_where=text("location_type = 'AUCTION_ESCROW' AND auction_lot_id IS NOT NULL"),
            sqlite_where=text("location_type = 'AUCTION_ESCROW' AND auction_lot_id IS NOT NULL"),
        ),
        # A craft job may reserve multiple physical inputs.  Exclusivity is
        # per item instance/job pair; the relation table carries the stronger
        # active-item uniqueness invariant.
        Index(
            "ix_item_ownership_active_craft_job",
            "craft_job_id",
            unique=False,
            postgresql_where=text("location_type = 'CRAFT_RESERVED'"),
            sqlite_where=text("location_type = 'CRAFT_RESERVED'"),
        ),
    )

class Auction(Base):
    """
    Item template auction (stash stack OR unique instance).

    - ``item_instance_id`` NULL: legacy stash-backed lot (``item_id`` + ``quantity`` from ``Stash``).
    - ``item_instance_id`` set: unique equipment/artifact; ``quantity`` must be 1; instance is
      held in escrow (not on grid / not equipped) while active.
    """

    __tablename__ = "auctions"

    id = Column(Integer, primary_key=True, index=True)
    item_id = Column(Integer, ForeignKey("items.id"), nullable=False)
    item_instance_id = Column(Integer, ForeignKey("item_instances.id"), nullable=True, index=True)
    seller_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)  # user
    start_price = Column(Numeric(12, 2), nullable=False)
    current_price = Column(Numeric(12, 2), nullable=False)
    buyout_price = Column(Numeric(12, 2), nullable=True)
    end_time = Column(DateTime, nullable=False, index=True)
    winner_id = Column(Integer, ForeignKey("users.id"))  # user
    quantity = Column(Integer, default=1)  # кількість предметів у лоті
    status = Column(String(32), nullable=False, default=AuctionStatus.ACTIVE.value, index=True)
    version = Column(Integer, nullable=False, default=1)
    listing_request_id = Column(String(128), nullable=True)
    settlement_reason = Column(String(64), nullable=True)
    fee_amount = Column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    fee_policy = Column(String(64), nullable=True)
    terminal_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    __table_args__ = (
        Index("ix_auctions_listing_request_id", "seller_id", "listing_request_id", unique=True),
        CheckConstraint("start_price > 0", name="ck_auction_start_price_positive"),
        CheckConstraint("current_price > 0", name="ck_auction_current_price_positive"),
        CheckConstraint(
            "buyout_price IS NULL OR buyout_price >= start_price",
            name="ck_auction_buyout_vs_start",
        ),
        CheckConstraint(
            "(item_instance_id IS NULL) OR (quantity = 1)",
            name="ck_auction_instance_qty_one",
        ),
        CheckConstraint("version >= 1", name="ck_auction_version_positive"),
        CheckConstraint("fee_amount >= 0", name="ck_auction_fee_non_negative"),
    )

    seller = relationship("User", foreign_keys=[seller_id], backref="auctions")
    item = relationship("Item", back_populates="auctions")
    item_instance = relationship("ItemInstance", foreign_keys=[item_instance_id])
    bids = relationship("Bid", back_populates="auction")
    winner = relationship("User", foreign_keys=[winner_id])

class Bid(Base):
    __tablename__ = "bids"

    id = Column(Integer, primary_key=True, index=True)
    request_id = Column(String, nullable=True)  # Idempotency key (UUID)
    auction_id = Column(Integer, ForeignKey("auctions.id"), nullable=True, index=True)
    lot_id = Column(Integer, ForeignKey("auction_lots.id"), nullable=True, index=True)
    bidder_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)  # user
    amount = Column(Numeric(12, 2), nullable=False)
    reserved_amount = Column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    is_winning = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, default=utcnow_naive)
    __table_args__ = (
        Index("uq_item_bid_intent", "bidder_id", "request_id", unique=True,
              postgresql_where=text("auction_id IS NOT NULL"), sqlite_where=text("auction_id IS NOT NULL")),
        Index("uq_hero_bid_intent", "bidder_id", "request_id", unique=True,
              postgresql_where=text("lot_id IS NOT NULL"), sqlite_where=text("lot_id IS NOT NULL")),
        CheckConstraint('amount > 0', name='ck_bid_amount_positive'),
    )

    auction = relationship("Auction", back_populates="bids")
    auction_lot = relationship("AuctionLot", back_populates="bids")
    bidder = relationship("User")

class Announcement(Base):
    __tablename__ = "announcements"

    id = Column(Integer, primary_key=True, index=True)
    message = Column(Text, nullable=False)
    author_id = Column(Integer, ForeignKey("users.id"))
    created_at = Column(DateTime, default=utcnow_naive)

    author = relationship("User")

class Equipment(Base):
    __tablename__ = "equipment"
    id = Column(Integer, primary_key=True, index=True)
    hero_id = Column(Integer, ForeignKey("heroes.id"), nullable=False)
    item_id = Column(Integer, ForeignKey("items.id"), nullable=False)
    # New authoritative path: equipped item instance (owned unit from inventory grid).
    # Kept nullable for backward compatibility with legacy stash-based equip.
    item_instance_id = Column(Integer, ForeignKey("item_instances.id"), nullable=True, index=True)
    slot   = Column(String, nullable=False)
    __table_args__ = (UniqueConstraint('hero_id', 'slot', name='_hero_slot_uc'),)

    hero = relationship("Hero", back_populates="equipment_items")
    item = relationship("Item", back_populates="equipped_in")
    item_instance = relationship("ItemInstance")

class AuctionLot(Base):
    __tablename__ = "auction_lots"

    id = Column(Integer, primary_key=True, index=True)
    hero_id = Column(Integer, ForeignKey("heroes.id"), nullable=False, index=True)
    seller_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    starting_price = Column(Numeric(12, 2), nullable=False)
    current_price = Column(Numeric(12, 2), nullable=False)
    buyout_price = Column(Numeric(12, 2), nullable=True)
    end_time = Column(DateTime, nullable=False, index=True)
    winner_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    status = Column(String(32), nullable=False, default=AuctionStatus.ACTIVE.value, index=True)
    created_at = Column(DateTime, default=utcnow_naive)
    listing_request_id = Column(String(128), nullable=True)
    listing_payload_checksum = Column(String(64), nullable=True)
    settlement_reason = Column(String(64), nullable=True)
    __table_args__ = (
        Index("ix_auction_lots_listing_request_id", "seller_id", "listing_request_id", unique=True),
        CheckConstraint('starting_price > 0', name='ck_lot_starting_price_positive'),
        CheckConstraint('current_price > 0', name='ck_lot_current_price_positive'),
        CheckConstraint('buyout_price IS NULL OR buyout_price > 0', name='ck_lot_buyout_price_positive'),
        # One *active* listing per hero; historical finished/cancelled/expired lots may coexist.
        Index(
            'uq_auction_lots_one_active_hero',
            'hero_id',
            unique=True,
            postgresql_where=text("status = 'active'"),
            sqlite_where=text("status = 'active'"),
        ),
    )

    hero = relationship("app.database.models.hero.Hero")
    seller = relationship("User", foreign_keys=[seller_id])
    winner = relationship("User", foreign_keys=[winner_id])
    bids = relationship("Bid", back_populates="auction_lot")

class AutoBid(Base):
    __tablename__ = "auto_bids"

    id = Column(Integer, primary_key=True, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id"), nullable=True)
    lot_id = Column(Integer, ForeignKey("auction_lots.id"), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    max_amount = Column(Numeric(12, 2), nullable=False)
    # Only the part not already covered by this bidder's active principal.
    reserved_amount = Column(Numeric(12, 2), nullable=False, default=Decimal("0"), server_default="0")
    created_at = Column(DateTime, default=utcnow_naive)
    __table_args__ = (
        CheckConstraint('max_amount > 0', name='ck_autobid_max_amount_positive'),
        CheckConstraint("reserved_amount >= 0 AND reserved_amount <= max_amount", name="ck_proxy_excess"),
        Index("uq_wallet_auto_item", "auction_id", "user_id", unique=True,
              postgresql_where=text("auction_id IS NOT NULL"), sqlite_where=text("auction_id IS NOT NULL")),
        Index("uq_wallet_auto_hero", "lot_id", "user_id", unique=True,
              postgresql_where=text("lot_id IS NOT NULL"), sqlite_where=text("lot_id IS NOT NULL")),
    )

    auction = relationship("Auction")
    lot = relationship("AuctionLot")
    user = relationship("User")


class AuctionBidReservation(Base):
    """One mutable reservation per bidder and canonical item auction."""

    __tablename__ = "auction_bid_reservations"

    id = Column(Integer, primary_key=True, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id", ondelete="RESTRICT"), nullable=False, index=True)
    bidder_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False, index=True)
    amount = Column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    status = Column(String(16), nullable=False, default="active", index=True)
    idempotency_key = Column(String(128), nullable=True, unique=True, index=True)
    version = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=utcnow_naive, onupdate=utcnow_naive, nullable=False)

    __table_args__ = (
        UniqueConstraint("auction_id", "bidder_id", name="uq_auction_bid_reservation_bidder"),
        CheckConstraint("amount >= 0", name="ck_auction_bid_reservation_non_negative"),
        CheckConstraint("status IN ('active','released','consumed')", name="ck_auction_bid_reservation_status"),
        CheckConstraint("version >= 1", name="ck_auction_bid_reservation_version_positive"),
    )

    auction = relationship("Auction")
    bidder = relationship("User")


class AuctionSettlement(Base):
    """Durable exactly-once terminal settlement journal for item auctions."""

    __tablename__ = "auction_settlements"

    id = Column(Integer, primary_key=True, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id", ondelete="RESTRICT"), nullable=False, unique=True, index=True)
    idempotency_key = Column(String(128), nullable=False)
    status = Column(String(24), nullable=False, default="pending", index=True)
    reason = Column(String(64), nullable=False)
    seller_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    buyer_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True)
    item_instance_id = Column(Integer, ForeignKey("item_instances.id", ondelete="RESTRICT"), nullable=False)
    winning_bid_id = Column(Integer, ForeignKey("bids.id", ondelete="RESTRICT"), nullable=True)
    gross_amount = Column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    fee_amount = Column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    seller_net_amount = Column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    policy_code = Column(String(64), nullable=False, default="fixed_zero_v1")
    attempt_count = Column(Integer, nullable=False, default=0)
    failure_code = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    settled_at = Column(DateTime, nullable=True)

    __table_args__ = (
        CheckConstraint("gross_amount >= 0", name="ck_auction_settlement_gross_non_negative"),
        CheckConstraint("fee_amount >= 0", name="ck_auction_settlement_fee_non_negative"),
        CheckConstraint("seller_net_amount >= 0", name="ck_auction_settlement_net_non_negative"),
        CheckConstraint("status IN ('pending','succeeded','failed','quarantined')", name="ck_auction_settlement_status"),
    )

    auction = relationship("Auction")
    seller = relationship("User", foreign_keys=[seller_id])
    buyer = relationship("User", foreign_keys=[buyer_id])
    item_instance = relationship("ItemInstance")


class AuctionLedgerEntry(Base):
    """Immutable financial effect journal; effect_key is the idempotency fence."""

    __tablename__ = "auction_ledger_entries"

    id = Column(Integer, primary_key=True, index=True)
    settlement_id = Column(Integer, ForeignKey("auction_settlements.id", ondelete="RESTRICT"), nullable=True, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id", ondelete="RESTRICT"), nullable=False, index=True)
    effect_key = Column(String(192), nullable=False, unique=True, index=True)
    effect_type = Column(String(48), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id", ondelete="RESTRICT"), nullable=True, index=True)
    amount = Column(Numeric(12, 2), nullable=False, default=Decimal("0.00"))
    balance_field = Column(String(16), nullable=False, default="balance")
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)
    metadata_json = Column(JSON, nullable=False, default=dict)

    __table_args__ = (
        CheckConstraint("amount >= 0", name="ck_auction_ledger_amount_non_negative"),
        CheckConstraint("balance_field IN ('balance','reserved','none')", name="ck_auction_ledger_balance_field"),
    )


class AuctionOutbox(Base):
    """Transactional notification/outbox record, delivered outside financial locks."""

    __tablename__ = "auction_outbox"

    id = Column(Integer, primary_key=True, index=True)
    auction_id = Column(Integer, ForeignKey("auctions.id", ondelete="RESTRICT"), nullable=False, index=True)
    settlement_id = Column(Integer, ForeignKey("auction_settlements.id", ondelete="RESTRICT"), nullable=True, index=True)
    event_type = Column(String(48), nullable=False)
    business_key = Column(String(192), nullable=False, unique=True, index=True)
    payload = Column(JSON, nullable=False, default=dict)
    attempts = Column(Integer, nullable=False, default=0)
    available_at = Column(DateTime, default=utcnow_naive, nullable=False, index=True)
    delivered_at = Column(DateTime, nullable=True)
    last_error = Column(String(512), nullable=True)
    created_at = Column(DateTime, default=utcnow_naive, nullable=False)

class ChatMessage(Base):
    __tablename__ = "chat_messages"
    id = Column(Integer, primary_key=True, index=True)
    sender_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    recipient_id = Column(Integer, ForeignKey("users.id"), nullable=True)  # None для публічних каналів
    text = Column(String, nullable=False)
    event_key = Column(String(160), nullable=True, unique=True)
    system_metadata = Column(JSON, nullable=True)
    channel = Column(String(20), nullable=False, default="general")  # general, trade, private
    created_at = Column(DateTime, default=utcnow_naive)
    sender = relationship("User", foreign_keys=[sender_id])
    recipient = relationship("User", foreign_keys=[recipient_id])

class OfflineMessage(Base):
    __tablename__ = "offline_messages"
    id = Column(Integer, primary_key=True, index=True)
    sender_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    recipient_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    text = Column(String, nullable=False)
    created_at = Column(DateTime, default=utcnow_naive)
    delivered = Column(Boolean, default=False)
    system_metadata = Column(JSON, nullable=True)
    chat_message_id = Column(Integer, ForeignKey("chat_messages.id", name="fk_offline_chat_message", ondelete="CASCADE"), nullable=True)
    __table_args__ = (
        Index("uq_offline_chat_message", "chat_message_id", unique=True),
        Index("ix_offline_recipient_unread", "recipient_id", "delivered", "id"),
    )
    sender = relationship("User", foreign_keys=[sender_id])
    recipient = relationship("User", foreign_keys=[recipient_id])

class PvPMatch(Base):
    __tablename__ = "pvp_matches"
    id = Column(Integer, primary_key=True)
    player1_id = Column(Integer, ForeignKey("users.id"))
    player2_id = Column(Integer, ForeignKey("users.id"))
    winner_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=utcnow_naive)
    finished_at = Column(DateTime, nullable=True)
    logs = relationship("PvPBattleLog", back_populates="match")

class PvPBattleLog(Base):
    __tablename__ = "pvp_battle_logs"
    id = Column(Integer, primary_key=True)
    match_id = Column(Integer, ForeignKey("pvp_matches.id"))
    events = Column(JSON)
    outcome = Column(String)  # e.g. "player1_win", "draw"
    match = relationship("PvPMatch", back_populates="logs")

class LeaderboardEntry(Base):
    __tablename__ = "leaderboard"
    user_id = Column(Integer, ForeignKey("users.id"), primary_key=True)
    rating = Column(Numeric(8, 2), default=Decimal('1000.00'))
    wins = Column(Integer, default=0)
    losses = Column(Integer, default=0)
