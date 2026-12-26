"""Craft catalog facade and compatibility adapter.

All player-facing mutations delegate to :mod:`crafting_completion`.  The
small legacy disenchant helper remains only for historical internal fixtures;
the HTTP router rejects crafted-history-only requests.
"""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import Any, Dict, List

from fastapi import HTTPException
from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.reward_config import CRAFT_REWARD_RATES
from app.database.models.craft import CraftRecipe, CraftRecipeResource, CraftedItem, CraftQueue
from app.database.models.models import InventorySlot, ItemInstance, ItemOwnership, ItemLocationState
from app.services.crafting_completion import CanonicalCraftingService


MUTATION_CHANCE = float(CRAFT_REWARD_RATES["mutation_chance"])
DISENCHANT_RETURN_RATE = float(CRAFT_REWARD_RATES["disenchant_return_rate"])
EPIC_CRAFT_GRADE = int(CRAFT_REWARD_RATES["epic_craft_grade"])
LEGENDARY_CRAFT_GRADE = int(CRAFT_REWARD_RATES["legendary_craft_grade"])


class CraftService:
    """Public service facade; canonical mutations live in one authority."""

    def __init__(self, db: AsyncSession):
        self.db = db
        self.canonical = CanonicalCraftingService(db)

    async def get_recipes(self) -> List[CraftRecipe]:
        result = await self.db.execute(select(CraftRecipe).order_by(CraftRecipe.id.asc()))
        return list(result.scalars().all())

    async def _requirements(self, recipe_id: int) -> List[CraftRecipeResource]:
        result = await self.db.execute(select(CraftRecipeResource).where(CraftRecipeResource.recipe_id == int(recipe_id)).order_by(CraftRecipeResource.id.asc()))
        return list(result.scalars().all())

    async def _grid_totals_by_template(self, user_id: int, template_ids: List[int]) -> Dict[int, int]:
        if not template_ids:
            return {}
        result = await self.db.execute(
            select(ItemInstance)
            .join(InventorySlot, InventorySlot.item_instance_id == ItemInstance.id)
            .where(
                ItemInstance.owner_user_id == int(user_id),
                ItemInstance.template_item_id.in_(template_ids),
            )
        )
        totals = {int(tid): 0 for tid in template_ids}
        for instance in result.scalars().all():
            totals[int(instance.template_item_id)] = totals.get(int(instance.template_item_id), 0) + int(instance.stack_qty or 0)
        return totals

    async def _missing_for_recipe(self, user_id: int, recipe_id: int) -> List[Dict[str, int]]:
        requirements = await self._requirements(recipe_id)
        # The start command sums repeated requirements for the same physical
        # template.  The availability read must use that same total; checking
        # each row independently can advertise a recipe with too few items.
        required_by_template: Dict[int, int] = {}
        for req in requirements:
            tid = self.canonical._template_id(req)
            need = int(req.quantity or 0)
            if tid > 0 and need > 0:
                required_by_template[tid] = required_by_template.get(tid, 0) + need
        totals = await self._grid_totals_by_template(user_id, list(required_by_template))
        missing: list[dict[str, int]] = []
        for tid, need in required_by_template.items():
            have = int(totals.get(tid, 0))
            if have < need:
                missing.append({"item_template_id": tid, "need": need, "have": have})
        return missing

    async def can_craft(self, user_id: int, recipe: CraftRecipe | int) -> bool:
        recipe_id = int(recipe.id if hasattr(recipe, "id") else recipe)
        return not await self._missing_for_recipe(user_id, recipe_id)

    async def start_craft(self, user_id: int, recipe_id: int, inputs: List[Dict[str, int]] | None = None, *, operation_key: str | None = None) -> CraftQueue:
        return await self.canonical.start(user_id, recipe_id, inputs, operation_key=operation_key)

    async def finish_craft(self, user_id: int, queue_id: int, *, now: datetime | None = None) -> CraftedItem:
        return await self.canonical.complete(user_id, queue_id, now=now)

    async def cancel_craft(self, user_id: int, queue_id: int, *, operation_key: str | None = None) -> CraftQueue:
        return await self.canonical.cancel(user_id, queue_id, operation_key=operation_key)

    async def retry_craft(self, user_id: int, queue_id: int) -> CraftedItem:
        return await self.canonical.retry(user_id, queue_id)

    async def disenchant_item(
        self,
        user_id: int,
        crafted_id: int | None = None,
        *,
        item_instance_id: int | None = None,
        expected_version: int | None = None,
        operation_key: str | None = None,
    ) -> Dict[str, Any]:
        if item_instance_id is not None:
            if expected_version is None or not operation_key:
                raise HTTPException(status_code=422, detail={"code": "DISENCHANT_OPERATION_REQUIRED", "message": "Physical disenchant requires expected_version and operation key"})
            return await self.canonical.disenchant(user_id, item_instance_id, expected_version, operation_key=operation_key)
        # Internal compatibility-only history helper.  It is intentionally not
        # reachable from the public router and does not represent a canonical
        # physical mutation path.
        if crafted_id is None:
            raise ValueError("Item not found or unauthorized")
        async with (self.db.begin_nested() if self.db.in_transaction() else self.db.begin()):
            crafted = await self.db.get(CraftedItem, int(crafted_id))
            if not crafted or int(crafted.user_id) != int(user_id):
                raise ValueError("Item not found or unauthorized")
            recipe = await self.db.get(CraftRecipe, int(crafted.recipe_id))
            if not recipe:
                raise ValueError("Recipe not found")
            returned: Dict[int, int] = {}
            for comp in await self._requirements(recipe.id):
                quantity = int(int(comp.quantity or 0) * DISENCHANT_RETURN_RATE)
                if quantity <= 0:
                    continue
                tid = self.canonical._template_id(comp)
                returned[tid] = returned.get(tid, 0) + quantity
                existing = (await self.db.execute(
                    select(ItemInstance).join(ItemOwnership, ItemOwnership.item_instance_id == ItemInstance.id).where(
                        ItemInstance.owner_user_id == int(user_id), ItemInstance.template_item_id == tid,
                        ItemOwnership.location_type == ItemLocationState.WAREHOUSE.value,
                    ).order_by(ItemInstance.id.asc()).with_for_update()
                )).scalars().first()
                if existing:
                    existing.stack_qty = int(existing.stack_qty or 0) + quantity
                    owner = await self.db.get(ItemOwnership, int(existing.id))
                    if owner:
                        owner.version = int(owner.version or 1) + 1
                else:
                    free = (await self.db.execute(select(InventorySlot).where(InventorySlot.user_id == int(user_id), InventorySlot.item_instance_id.is_(None)).order_by(InventorySlot.slot_index.asc()).with_for_update())).scalars().first()
                    instance = ItemInstance(owner_user_id=int(user_id), template_item_id=tid, stack_qty=quantity, created_at=datetime.utcnow())
                    self.db.add(instance)
                    await self.db.flush()
                    self.db.add(ItemOwnership(item_instance_id=int(instance.id), owner_user_id=int(user_id), location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=(int(free.slot_index) % 5) if free else None, warehouse_y=(int(free.slot_index) // 5) if free else None, version=1))
                    if free:
                        free.item_instance_id = int(instance.id)
            await self.db.delete(crafted)
            return returned
