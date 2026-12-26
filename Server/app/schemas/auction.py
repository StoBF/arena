from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator, ConfigDict, computed_field
from datetime import datetime
from typing import Optional, Any, Literal
from decimal import Decimal
from app.core.enums import AuctionStatus
from app.schemas.hero import HeroRead
from app.schemas.tactical_market_profile import TacticalMarketProfileCompactOut
from app.schemas.inventory_grid import ItemInstanceOut, ItemTemplateOut

class AuctionCreate(BaseModel):
    model_config = ConfigDict(json_schema_extra={"required": ["item_instance_id", "expected_version"]})
    item_id: Optional[int] = Field(default=None, deprecated=True, description="Retired catalog template identifier; cannot select a physical item")
    start_price: Decimal = Field(..., decimal_places=2, max_digits=12, gt=0)
    duration: int = Field(..., description="у годинах (max 24)")
    quantity: int = Field(1, ge=1)
    """Stackable stash lots: quantity > 1 allowed. Unique instance lots: must be 1."""
    item_instance_id: Optional[int] = Field(
        None,
        description="Concrete ItemInstance id for unique equipment/artifacts (from inventory grid).",
    )
    expected_version: Optional[int] = Field(
        None,
        ge=1,
        description="Required canonical ownership version for listing.",
    )
    idempotency_key: Optional[str] = Field(
        None,
        min_length=1,
        max_length=128,
        description="Stable command key; repeated listing requests return the same auction.",
    )
    buyout_price: Optional[Decimal] = Field(
        None,
        decimal_places=2, max_digits=12, gt=0,
        description="Optional instant purchase price (>= start_price). Same semantics as hero lots.",
    )

    @field_validator("duration")
    def max_24h(cls, v):
        if v < 1 or v > 24:
            raise ValueError("duration must be between 1 and 24 hours")
        return v

    @model_validator(mode="after")
    def unique_instance_qty_and_buyout(self):
        if self.item_instance_id is not None and int(self.item_instance_id) > 0 and int(self.quantity) != 1:
            raise ValueError("quantity must be 1 when listing a unique item instance")
        if self.buyout_price is not None and self.buyout_price < self.start_price:
            raise ValueError("buyout_price must be greater than or equal to start_price")
        return self


class AuctionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(...)
    item_id: int = Field(...)
    item_instance_id: Optional[int] = Field(
        None,
        description="Set for unique-instance lots; null for stash stack listings.",
    )
    seller_id: int = Field(...)
    start_price: Decimal = Field(...)
    current_price: Decimal = Field(...)
    buyout_price: Optional[Decimal] = Field(
        None,
        description="Instant buyout price when set (>= start_price).",
    )
    end_time: datetime = Field(...)
    status: AuctionStatus = Field(...)
    winner_id: Optional[int] = Field(None)
    quantity: int = Field(...)
    created_at: datetime = Field(...)
    version: int = Field(1, ge=1)
    fee_amount: Decimal = Field(Decimal("0.00"), ge=0)
    fee_policy: Optional[str] = Field(None)
    settlement_reason: Optional[str] = Field(None)
    terminal_at: Optional[datetime] = Field(None)
    item: Optional[ItemTemplateOut] = Field(
        None,
        description="Catalog template (bonuses/name) for list and detail rows.",
    )
    item_instance: Optional[ItemInstanceOut] = Field(
        None,
        description="Concrete instance for unique-instance lots (identity + template + stack_qty).",
    )

    @computed_field
    @property
    def lot_kind(self) -> Literal["stash_stack", "unique_instance"]:
        return "unique_instance" if self.item_instance_id else "stash_stack"

    @computed_field
    @property
    def list_title(self) -> str:
        if self.item_instance_id:
            if self.item_instance and self.item_instance.template:
                return f"{self.item_instance.template.name} (unique · #{self.item_instance_id})"
            return f"Unique item (instance #{self.item_instance_id})"
        if self.item:
            return f"{self.item.name} ×{self.quantity}"
        return f"Item #{self.item_id} ×{self.quantity}"


class AuctionListOut(AuctionOut):
    pass

class AuctionLotCreate(BaseModel):
    expected_owner_epoch: Optional[int] = Field(None, strict=True, ge=1)
    idempotency_key: Optional[str] = Field(None, min_length=1, max_length=128)
    hero_id: int = Field(..., gt=0)
    starting_price: Decimal = Field(..., decimal_places=2, max_digits=12, gt=0)
    buyout_price: Optional[Decimal] = Field(None, decimal_places=2, max_digits=12, gt=0)
    duration: int = Field(..., description="in hours, max 24")

    @field_validator('duration')
    def max_24h(cls, v):
        if v < 1 or v > 24:
            raise ValueError('duration must be between 1 and 24 hours')
        return v

    @model_validator(mode="after")
    def buyout_vs_starting(self):
        if self.buyout_price is not None and self.buyout_price < self.starting_price:
            raise ValueError("buyout_price must be greater than or equal to starting_price")
        return self


class AuctionLotOut(BaseModel):
    listing_request_id: Optional[str] = None
    settlement_reason: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(...)
    hero_id: int = Field(...)
    seller_id: int = Field(...)
    starting_price: Decimal = Field(...)
    current_price: Decimal = Field(...)
    buyout_price: Optional[Decimal] = Field(None)
    end_time: datetime = Field(...)
    winner_id: Optional[int] = Field(None)
    status: AuctionStatus = Field(...)
    created_at: datetime = Field(...)


class HeroLotSummaryOut(BaseModel):
    """Slim hero payload for auction lot list/detail (popup cards)."""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    hero_generation_level: int = 1
    primary_role: Optional[str] = None
    condition: Optional[str] = None
    is_on_auction: bool = False
    is_deleted: bool = False
    is_dead: bool = False
    available_for_gameplay: bool = Field(
        ...,
        description="False while listed on auction, deleted, or dead.",
    )
    tactical_market_profile: Optional[TacticalMarketProfileCompactOut] = Field(
        default=None,
        description="Compact tactical reputation for list rows — derived on read.",
    )

    @classmethod
    def from_hero(cls, hero: Any) -> "HeroLotSummaryOut":
        role = getattr(hero, "primary_role", None)
        role_s = role.value if role is not None and hasattr(role, "value") else (str(role) if role else None)
        cond = getattr(hero, "condition", None)
        cond_s = cond.value if cond is not None and hasattr(cond, "value") else (str(cond) if cond else None)
        avail = (
            not bool(getattr(hero, "is_deleted", False))
            and not bool(getattr(hero, "is_on_auction", False))
            and not bool(getattr(hero, "is_dead", False))
            and not bool(getattr(hero, "is_permadead", False))
        )
        return cls(
            id=hero.id,
            name=hero.name,
            hero_generation_level=getattr(hero, "hero_generation_level", 1) or 1,
            primary_role=role_s,
            condition=cond_s,
            is_on_auction=bool(getattr(hero, "is_on_auction", False)),
            is_deleted=bool(getattr(hero, "is_deleted", False)),
            is_dead=bool(getattr(hero, "is_dead", False)),
            available_for_gameplay=avail,
            tactical_market_profile=None,
        )


class TrainingSummary(BaseModel):
    mastery: int
    samples: int
    battle_xp: int


class AuctionLotPublicOut(AuctionLotOut):
    """Lot plus embedded hero summary; optional full HeroRead for rich UI (popups)."""

    hero: Optional[HeroLotSummaryOut] = None
    training_summary: Optional[TrainingSummary] = None
    hero_detail: Optional[HeroRead] = Field(
        default=None,
        description="Current public hero projection for active listings only; terminal receipts omit live owner data.",
    )


class AutoBidCreate(BaseModel):
    auction_id: Optional[int] = Field(None)
    lot_id: Optional[int] = Field(None)
    max_amount: Decimal = Field(..., decimal_places=2, max_digits=12, gt=0)

    @model_validator(mode="after")
    def exactly_one_target(self):
        if (self.auction_id is None) == (self.lot_id is None):
            raise ValueError("Specify exactly one auction or hero lot")
        return self


class AutoBidOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int = Field(...)
    auction_id: Optional[int] = Field(None)
    lot_id: Optional[int] = Field(None)
    user_id: int = Field(...)
    max_amount: Decimal = Field(...)
    created_at: datetime = Field(...)

