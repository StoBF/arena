from pydantic import BaseModel, Field, ConfigDict
from app.schemas.item import SlotType
from app.schemas.inventory_grid import ItemInstanceOut, ItemTemplateOut
from typing import Optional

class EquipmentCreate(BaseModel):
    hero_id: int = Field(...)
    # Legacy path: catalog item_id (stash-based). Prefer item_instance_id for grid inventory.
    item_id: Optional[int] = Field(default=None)
    item_instance_id: Optional[int] = Field(default=None)
    slot: SlotType = Field(...)

class EquipmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    hero_id: int
    item_id: int
    item_instance_id: Optional[int] = None
    slot: SlotType
    item: Optional[ItemTemplateOut] = None
    item_instance: Optional[ItemInstanceOut] = None


class EquipmentUnequipIn(BaseModel):
    hero_id: int = Field(...)
    slot: SlotType = Field(...)
