from pydantic import BaseModel, ConfigDict, Field
from typing import List, Dict, Any, Optional
from datetime import datetime
from app.schemas.item import ItemType
from app.schemas.inventory_grid import ItemTemplateOut

class ResourceAmount(BaseModel):
    resource_id: int
    quantity: int


class CraftResourceRefOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    category: Optional[str] = None
    source: Optional[str] = None
    description: Optional[str] = None

class CraftRecipeResourceOut(BaseModel):
    id: int
    resource_id: int
    item_template_id: Optional[int] = None
    quantity: int
    type: str  # 'pvp' or 'pve'
    resource: Optional[CraftResourceRefOut] = None
    item_template: Optional[ItemTemplateOut] = None
    model_config = ConfigDict(from_attributes=True)

class CraftRecipeOut(BaseModel):
    id: int
    name: str
    item_type: ItemType
    grade: int
    boss_id: Optional[int]
    drop_chance: Optional[float] = None
    craft_time_sec: int
    result_item_id: Optional[int] = None
    result_item: Optional[ItemTemplateOut] = None
    craft_policy: Optional[Dict[str, Any]] = None
    resources: List[CraftRecipeResourceOut]
    model_config = ConfigDict(from_attributes=True)

class CraftedItemOut(BaseModel):
    id: int
    user_id: int
    result_item_id: Optional[int]
    item_type: ItemType
    grade: int
    outcome: str = "success"
    is_mutated: bool
    recipe_id: int
    output_item_instance_id: Optional[int] = None
    source_craft_job_id: Optional[int] = None
    disenchant_at: Optional[datetime] = None
    model_config = ConfigDict(from_attributes=True)

class CraftQueueOut(BaseModel):
    id: int
    user_id: int
    recipe_id: int
    ready_at: datetime
    operation_key: Optional[str] = None
    outcome: Optional[str] = None
    status: str = "PENDING"
    recipe_version: str = "catalog_v1"
    recipe_policy_code: str = "canonical_craft_v1"
    started_at: Optional[datetime] = None
    completes_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    cancelled_at: Optional[datetime] = None
    attempt_count: int = 0
    max_attempts: int = 5
    next_attempt_at: Optional[datetime] = None
    retry_exhausted_at: Optional[datetime] = None
    failure_classification: Optional[str] = None
    last_failure_at: Optional[datetime] = None
    claim_owner: Optional[str] = None
    claim_expires_at: Optional[datetime] = None
    failure_code: Optional[str] = None
    model_config = ConfigDict(from_attributes=True)

class CraftItemInput(BaseModel):
    item_instance_id: int
    expected_version: int
    quantity: int = 1

class CraftStartIn(BaseModel):
    model_config = ConfigDict(json_schema_extra={"required": ["inputs"]})
    recipe_id: int
    inputs: List[CraftItemInput] = Field(default_factory=list, description="Canonical physical inputs; each requires item_instance_id, expected_version and quantity")
    operation_key: Optional[str] = Field(default=None, min_length=1, max_length=128)

class CraftFinishIn(BaseModel):
    queue_id: int
    operation_key: Optional[str] = Field(default=None, min_length=1, max_length=128)


class CraftCancelIn(BaseModel):
    queue_id: int
    operation_key: Optional[str] = Field(default=None, min_length=1, max_length=128)


class CraftAdminActionIn(BaseModel):
    target_id: int = Field(ge=1)
    action_key: str = Field(min_length=1, max_length=160)


class CraftMetricsOut(BaseModel):
    model_config = ConfigDict(extra="allow")

class DisenchantIn(BaseModel):
    crafted_id: Optional[int] = Field(default=None, deprecated=True, description="Retired aggregate crafted-record selector")
    item_instance_id: Optional[int] = Field(default=None, description="Canonical physical item identity")
    expected_version: Optional[int] = Field(default=None, ge=1)
    operation_key: Optional[str] = Field(default=None, min_length=1, max_length=128)

class DisenchantOut(BaseModel):
    returned_resources: Dict[str, int]
    output_item_instance_ids: Dict[str, List[int]] = Field(default_factory=dict)
    item_instance_id: Optional[int] = None
    status: str = "COMPLETED"
    model_config = ConfigDict(from_attributes=True)

class RecipeRegistrationIn(BaseModel):
    recipe_id: int = Field(gt=0)
    item_instance_id: int = Field(gt=0)
    expected_version: int = Field(gt=0)
