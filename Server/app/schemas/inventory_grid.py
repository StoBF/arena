from __future__ import annotations

from datetime import datetime
from typing import Optional, List

from pydantic import BaseModel, Field, ConfigDict


class ItemTemplateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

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

    id: int
    owner_user_id: int
    template_item_id: int
    stack_qty: int = 1
    created_at: datetime
    template: Optional[ItemTemplateOut] = None


class InventorySlotOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    slot_index: int
    item: Optional[ItemInstanceOut] = None


class InventoryGridOut(BaseModel):
    slots: List[InventorySlotOut]


class InventoryMoveIn(BaseModel):
    from_slot: int = Field(..., ge=0, le=99)
    to_slot: int = Field(..., ge=0, le=99)
    quantity: Optional[int] = Field(None, ge=1, description="Optional split quantity for stackables")
    request_id: Optional[str] = Field(None, description="Optional idempotency key (UUID)")


class InventoryMoveOut(BaseModel):
    ok: bool = True
    changed_slots: List[InventorySlotOut] = Field(default_factory=list)
