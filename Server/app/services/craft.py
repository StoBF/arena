from datetime import datetime, timedelta
from typing import List, Dict, Any, Tuple
import random
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select  # for stash queries
from sqlalchemy import and_
from sqlalchemy.orm import joinedload
from fastapi import HTTPException

from app.database.models.craft import CraftRecipe, CraftedItem, CraftQueue
from app.database.models.craft import CraftRecipeResource
from app.database.models.models import Stash, InventorySlot, ItemInstance, Item, ItemType
from app.core.config import settings

# Configurable constants, with sane defaults
MUTATION_CHANCE = getattr(settings, "CRAFT_MUTATION_CHANCE", 0.005)
DISENCHANT_RETURN_RATE = getattr(settings, "DISENCHANT_RETURN_RATE", 0.5)
EPIC_CRAFT_GRADE = getattr(settings, "EPIC_CRAFT_GRADE", 4)
LEGENDARY_CRAFT_GRADE = getattr(settings, "LEGENDARY_CRAFT_GRADE", 5)

class CraftService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_recipes(self) -> List[CraftRecipe]:
        # use ORM select so we return `CraftRecipe` instances rather than raw
        # primary key values (table select returns scalar id by default)
        result = await self.db.execute(select(CraftRecipe))
        return result.scalars().all()

    async def can_craft(self, user_id: int, recipe: CraftRecipe | int) -> bool:
        # Server-authoritative check against inventory grid item instances.
        recipe_id = recipe.id if hasattr(recipe, "id") else int(recipe)
        missing = await self._missing_for_recipe(user_id, recipe_id)
        return len(missing) == 0

    async def _requirements(self, recipe_id: int) -> List[CraftRecipeResource]:
        result = await self.db.execute(
            select(CraftRecipeResource).where(CraftRecipeResource.recipe_id == recipe_id)
        )
        return list(result.scalars().all())

    async def _grid_totals_by_template(self, user_id: int, template_ids: List[int]) -> Dict[int, int]:
        """
        Count only item instances currently placed in the inventory grid (not equipped).
        Equipped instances remain owned but are not in ``InventorySlot`` rows.
        """
        if not template_ids:
            return {}
        res = await self.db.execute(
            select(ItemInstance)
            .join(InventorySlot, InventorySlot.item_instance_id == ItemInstance.id)
            .where(
                and_(
                    InventorySlot.user_id == user_id,
                    ItemInstance.owner_user_id == user_id,
                    ItemInstance.template_item_id.in_(template_ids),
                )
            )
        )
        totals: Dict[int, int] = {tid: 0 for tid in template_ids}
        for inst in res.scalars().all():
            tid = int(inst.template_item_id)
            totals[tid] = totals.get(tid, 0) + int(inst.stack_qty or 0)
        return totals

    async def _missing_for_recipe(self, user_id: int, recipe_id: int) -> List[Dict[str, int]]:
        comps = await self._requirements(recipe_id)
        template_ids: List[int] = []
        for c in comps:
            if int(c.quantity or 0) <= 0:
                continue
            # Prefer `item_template_id` (items.id). Fallback to legacy `resource_id`
            # for older rows until they are migrated/backfilled.
            tid = int(getattr(c, "item_template_id", None) or 0) or int(c.resource_id)
            template_ids.append(tid)
        totals = await self._grid_totals_by_template(user_id, template_ids)
        missing: List[Dict[str, int]] = []
        for c in comps:
            tid = int(getattr(c, "item_template_id", None) or 0) or int(c.resource_id)
            need = int(c.quantity or 0)
            have = int(totals.get(tid, 0))
            if have < need:
                missing.append({"item_template_id": tid, "need": need, "have": have})
        return missing

    async def start_craft(self, user_id: int, recipe_id: int) -> CraftQueue:
        async with self.db.begin():
            recipe = await self.db.get(CraftRecipe, recipe_id)
            if not recipe:
                raise ValueError("Recipe not found")

            # Validate recipe output template (required for grid-first economy).
            if not recipe.result_item_id:
                raise ValueError("Recipe has no result item configured")

            # Grade limit check (daily cap for epic/legendary)
            if int(recipe.grade or 0) >= EPIC_CRAFT_GRADE:
                today = datetime.utcnow().date()
                count = await self.db.execute(
                    CraftedItem.__table__
                    .select()
                    .where(
                        CraftedItem.user_id == user_id,
                        CraftedItem.grade == recipe.grade,
                        CraftedItem.created_at >= datetime(today.year, today.month, today.day)
                    )
                )
                if len(count.scalars().all()) >= 1:
                    raise ValueError("Daily craft limit reached for this grade")

            # Structured missing response (server authoritative)
            missing = await self._missing_for_recipe(user_id, recipe.id)
            if missing:
                raise HTTPException(status_code=400, detail={"code": "missing_resources", "missing": missing})

            comps = await self._requirements(recipe.id)
            template_ids: List[int] = []
            for c in comps:
                if int(c.quantity or 0) <= 0:
                    continue
                tid = int(getattr(c, "item_template_id", None) or 0) or int(c.resource_id)
                template_ids.append(tid)

            # Deduct from inventory grid instances with locks.
            # Lock slots + instances that hold required templates
            slot_res = await self.db.execute(
                select(InventorySlot)
                .where(InventorySlot.user_id == user_id, InventorySlot.item_instance_id.isnot(None))
                .order_by(InventorySlot.slot_index.asc())
                .with_for_update()
            )
            slots: List[InventorySlot] = list(slot_res.scalars().all())
            inst_ids = [int(s.item_instance_id) for s in slots if s.item_instance_id]
            inst_res = await self.db.execute(
                select(ItemInstance)
                .where(ItemInstance.id.in_(inst_ids), ItemInstance.owner_user_id == user_id)
                .options(joinedload(ItemInstance.template))
                .with_for_update()
            )
            inst_by_id: Dict[int, ItemInstance] = {int(i.id): i for i in inst_res.scalars().all()}

            # Build list of candidate slots containing required templates
            slot_pairs: List[Tuple[InventorySlot, ItemInstance]] = []
            for s in slots:
                iid = int(s.item_instance_id or 0)
                inst = inst_by_id.get(iid)
                if not inst:
                    continue
                if int(inst.template_item_id) in template_ids:
                    slot_pairs.append((s, inst))

            # Consume requirements deterministically (by slot order)
            need_by_tid: Dict[int, int] = {}
            for c in comps:
                tid = int(getattr(c, "item_template_id", None) or 0) or int(c.resource_id)
                need_by_tid[tid] = need_by_tid.get(tid, 0) + int(c.quantity or 0)

            for slot, inst in slot_pairs:
                tid = int(inst.template_item_id)
                need = int(need_by_tid.get(tid, 0))
                if need <= 0:
                    continue
                qty = int(inst.stack_qty or 0)
                take = min(qty, need)
                inst.stack_qty = qty - take
                need_by_tid[tid] = need - take
                if int(inst.stack_qty or 0) <= 0:
                    # Remove instance and clear slot
                    slot.item_instance_id = None
                    await self.db.delete(inst)

            # Final guard (should not happen because we pre-checked missing)
            still_missing = [{"item_template_id": tid, "need": n} for tid, n in need_by_tid.items() if n > 0]
            if still_missing:
                raise HTTPException(status_code=409, detail={"code": "race_conflict", "missing": still_missing})

            now = datetime.utcnow()
            ready_at = now + timedelta(seconds=int(recipe.craft_time_sec or 0))
            queue = CraftQueue(user_id=user_id, recipe_id=recipe_id, ready_at=ready_at)
            self.db.add(queue)
        return queue

    async def finish_craft(self, user_id: int, queue_id: int) -> CraftedItem:
        async with self.db.begin():
            # Lock queue row
            q_res = await self.db.execute(
                select(CraftQueue)
                .where(CraftQueue.id == queue_id, CraftQueue.user_id == user_id)
                .with_for_update()
            )
            q = q_res.scalars().first()
            if not q or q.ready_at > datetime.utcnow():
                raise ValueError("Craft not ready")

            recipe = await self.db.get(CraftRecipe, q.recipe_id)
            if not recipe or not recipe.result_item_id:
                raise ValueError("Recipe not found or missing result")

            # Find a free inventory slot for the result
            free_res = await self.db.execute(
                select(InventorySlot)
                .where(InventorySlot.user_id == q.user_id, InventorySlot.item_instance_id.is_(None))
                .order_by(InventorySlot.slot_index.asc())
                .with_for_update()
            )
            free_slot = free_res.scalars().first()
            if not free_slot:
                raise HTTPException(status_code=400, detail={"code": "inventory_full", "detail": "No free inventory slot"})

            # Create crafted record (audit/history)
            is_mutated = random.random() < MUTATION_CHANCE
            crafted = CraftedItem(
                user_id=q.user_id,
                result_item_id=recipe.result_item_id,
                item_type=recipe.item_type,
                grade=recipe.grade,
                is_mutated=is_mutated,
                recipe_id=recipe.id,
            )
            self.db.add(crafted)
            await self.db.flush()

            # Create inventory instance and place in grid
            inst = ItemInstance(
                owner_user_id=q.user_id,
                template_item_id=int(recipe.result_item_id),
                stack_qty=1,
                created_at=datetime.utcnow(),
            )
            self.db.add(inst)
            await self.db.flush()
            free_slot.item_instance_id = int(inst.id)

            await self.db.delete(q)

        await self.db.refresh(crafted)
        return crafted

    async def disenchant_item(self, user_id: int, crafted_id: int) -> Dict[str, Any]:
        crafted = await self.db.get(CraftedItem, crafted_id)
        if not crafted or crafted.user_id != user_id:
            raise ValueError("Item not found or unauthorized")
        recipe = await self.db.get(CraftRecipe, crafted.recipe_id)
        returned: Dict[str, Any] = {}
        comps = await self._requirements(recipe.id)

        async with self.db.begin():
            # Return materials as item instances into the grid (stack if possible).
            for comp in comps:
                qty = int(int(comp.quantity or 0) * float(DISENCHANT_RETURN_RATE))
                if qty <= 0:
                    continue
                tid = int(getattr(comp, "item_template_id", None) or 0) or int(comp.resource_id)

                # Try to stack into an existing instance of the same template.
                inst_res = await self.db.execute(
                    select(ItemInstance)
                    .where(ItemInstance.owner_user_id == user_id, ItemInstance.template_item_id == tid)
                    .order_by(ItemInstance.id.asc())
                    .with_for_update()
                )
                inst = inst_res.scalars().first()
                if inst:
                    inst.stack_qty = int(inst.stack_qty or 0) + qty
                else:
                    # Need a free slot
                    free_res = await self.db.execute(
                        select(InventorySlot)
                        .where(InventorySlot.user_id == user_id, InventorySlot.item_instance_id.is_(None))
                        .order_by(InventorySlot.slot_index.asc())
                        .with_for_update()
                    )
                    free_slot = free_res.scalars().first()
                    if not free_slot:
                        raise HTTPException(status_code=400, detail={"code": "inventory_full", "detail": "No free inventory slot"})
                    new_inst = ItemInstance(
                        owner_user_id=user_id,
                        template_item_id=tid,
                        stack_qty=qty,
                        created_at=datetime.utcnow(),
                    )
                    self.db.add(new_inst)
                    await self.db.flush()
                    free_slot.item_instance_id = int(new_inst.id)

                returned[tid] = int(returned.get(tid, 0)) + qty

            await self.db.delete(crafted)

        return returned
