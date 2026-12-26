from __future__ import annotations

from datetime import datetime
from typing import Optional, List

from pydantic import BaseModel, Field, ConfigDict, model_validator


class ItemTemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    property_revision: int = 1

    id: int
    name: str
    description: Optional[str] = None
    type: str = Field(..., description="ItemType enum value as string")
    slot_type: Optional[str] = None

    bonus_strength: int = 0
    bonus_agility: int = 0
    bonus_intelligence: int = 0
    bonus_endurance: int = 0
    bonus_speed: int = 0
    bonus_health: int = 0
    bonus_defense: int = 0
    bonus_luck: int = 0


class ItemInstanceOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    property_revision: int = 1

    id: int
    owner_user_id: int
    template_item_id: int
    stack_qty: int = 1
    created_at: datetime
    template: Optional[ItemTemplateOut] = None
    location_type: str = "WAREHOUSE"
    version: int = 1


class InventorySlotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slot_index: int
    item: Optional[ItemInstanceOut] = None


class InventoryGridOut(BaseModel):
    slots: List[InventorySlotOut]


class InventoryMoveIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"required": ["item_instance_id", "expected_version"]})
    from_slot: Optional[int] = Field(None, ge=0, le=99, deprecated=True, description="Legacy presentation hint; never selects the physical item")
    to_slot: Optional[int] = Field(None, ge=0, le=99, deprecated=True, description="Legacy presentation hint; use warehouse_x/warehouse_y")
    warehouse_x: Optional[int] = Field(None, ge=0, le=4)
    warehouse_y: Optional[int] = Field(None, ge=0, le=19)
    quantity: Optional[int] = Field(None, ge=1, description="Optional split quantity for stackables")
    request_id: Optional[str] = Field(None, description="Optional idempotency key (UUID)")
    item_instance_id: Optional[int] = Field(None, ge=1, description="Required canonical physical item identity")
    expected_version: Optional[int] = Field(None, ge=1, description="Required optimistic version for stale-client protection")

    @model_validator(mode="after")
    def canonical_contract_documentation(self):
        # Runtime deprecation is returned by the router so legacy payloads get
        # a stable 410 code instead of being silently interpreted.
        return self


class InventoryMoveOut(BaseModel):
    ok: bool = True
    changed_slots: List[InventorySlotOut] = Field(default_factory=list)


class ItemOwnershipOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    item_instance_id: int
    owner_user_id: int
    location_type: str
    hero_id: Optional[int] = None
    equipment_slot: Optional[str] = None
    warehouse_x: Optional[int] = None
    warehouse_y: Optional[int] = None
    auction_id: Optional[int] = None
    auction_lot_id: Optional[int] = None
    craft_job_id: Optional[int] = None
    version: int


class InventoryOverflowOut(BaseModel):
    item_instance_id: int
    template_item_id: int
    stack_qty: int
    version: int
    template: Optional[ItemTemplateOut] = None
