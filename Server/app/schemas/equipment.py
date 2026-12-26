from pydantic import BaseModel, Field, ConfigDict
from app.schemas.item import SlotType
from app.schemas.inventory_grid import ItemInstanceOut, ItemTemplateOut
from typing import Optional

class EquipmentCreate(BaseModel):
    expected_owner_epoch: int | None = Field(default=None, ge=1, strict=True)
    expected_property_revision: int | None = Field(default=None, ge=1, strict=True)
    expected_template_revision: int | None = Field(default=None, ge=1, strict=True)
    model_config = ConfigDict(json_schema_extra={"required": ["item_instance_id", "expected_version"]})
    hero_id: int = Field(...)
    # Catalog item_id is retained only for response/history compatibility; the
    # player-facing mutation must identify one concrete instance.
    item_id: Optional[int] = Field(default=None, deprecated=True, description="Retired template identifier; requests using it are rejected")
    item_instance_id: Optional[int] = Field(default=None, ge=1, description="Canonical physical item identity")
    expected_version: Optional[int] = Field(default=None, ge=1, description="Required optimistic ownership version")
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
    expected_owner_epoch: int | None = Field(default=None, ge=1, strict=True)
    model_config = ConfigDict(json_schema_extra={"required": ["item_instance_id", "expected_version"]})
    item_instance_id: Optional[int] = Field(default=None, ge=1, description="Canonical physical item identity")
    expected_version: Optional[int] = Field(default=None, ge=1, description="Required optimistic ownership version")
    warehouse_x: Optional[int] = Field(default=None, ge=0, le=4, description="Selected warehouse column; provide with warehouse_y")
    warehouse_y: Optional[int] = Field(default=None, ge=0, le=19, description="Selected warehouse row; provide with warehouse_x")
    hero_id: Optional[int] = Field(default=None, deprecated=True, description="Retired projection selector")
    slot: Optional[SlotType] = Field(default=None, deprecated=True, description="Retired projection selector")
