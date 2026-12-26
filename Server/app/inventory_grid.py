from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from typing import List, Tuple

from fastapi import HTTPException
from sqlalchemy import select, and_, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.database.models.models import InventorySlot, ItemInstance, Item, Stash, ItemType, ItemOwnership, ItemLocationState
from app.database.models.user import User
from app.services.base_service import BaseService
from app.services.item_operational_state import validate_item_instance_not_equipped_elsewhere


def _item_is_stackable(template: Item) -> bool:
    """
    Treat resources/materials/consumables as stackable.
    Equipment/artifacts/armor/weapon/helmet are instance-based.
    """
    t = getattr(template, "type", None)
    v = t.value if hasattr(t, "value") else str(t)
    v = (v or "").lower()
    return v in ("resource", "material", "consumable")


class InventoryGridService(BaseService):
    GRID_SIZE = 100

    FREE_SLOT_MESSAGES = {
        "buyer_receive": (
            "Winner's inventory grid is full (no empty slot). Free at least one grid slot "
            "before this auction can complete; the operation was not applied."
        ),
        "seller_cancel_return": (
            "Your inventory grid is full. Free at least one grid slot before you can cancel "
            "this listing and recover the item."
        ),
        "seller_close_return": (
            "Your inventory grid is full. Free at least one grid slot before this auction can "
            "close and return the unsold item."
        ),
    }

    async def count_free_slots(self, user_id: int) -> int:
        await self._ensure_slots(user_id)
        res = await self.session.execute(
            select(func.count())
            .select_from(InventorySlot)
            .where(InventorySlot.user_id == user_id, InventorySlot.item_instance_id.is_(None))
        )
        return int(res.scalar_one() or 0)

    async def require_free_slot_or_raise(self, user_id: int, *, context: str) -> None:
        """
        Pre-flight for instance-bound auction settlement: fail before status/ownership changes
        if the recipient has nowhere to place the instance.
        """
        n = await self.count_free_slots(user_id)
        if n > 0:
            return
        msg = self.FREE_SLOT_MESSAGES.get(
            context,
            "Inventory grid is full (no empty slot). Free a slot and try again.",
        )
        raise HTTPException(status_code=409, detail=msg)

    async def place_instance_in_first_free_slot(self, user_id: int, item_instance_id: int, *,
                                                allow_overflow: bool = False) -> None:
        """Return a physical copy after its caller authorized the transition."""
        from app.services.item_ownership import ItemOwnershipService, ItemOwnershipError
        custody = ItemOwnershipService(self.session)
        inst, ownership = await custody._locked_instance(item_instance_id)
        custody._check_owner(inst, user_id)
        if ownership.location_type != ItemLocationState.EQUIPPED.value:
            raise ItemOwnershipError("ITEM_NOT_EQUIPPED", "Only equipped physical copies may be returned")
        await self._ensure_slots(user_id)
        free_res = await self.session.execute(
            select(InventorySlot)
            .where(InventorySlot.user_id == user_id, InventorySlot.item_instance_id.is_(None))
            .order_by(InventorySlot.slot_index.asc())
            .limit(1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        free_slot = free_res.scalars().first()
        if not free_slot and allow_overflow:
            await custody._transition(ownership, ItemLocationState.WAREHOUSE.value)
            return
        if not free_slot:
            raise HTTPException(
                status_code=409,
                detail=(
                    "Could not place item: inventory grid is full. "
                    "Free a slot and retry (if this persists, contact support)."
                ),
            )
        free_slot.item_instance_id = item_instance_id
        free_slot.updated_at = datetime.utcnow()
        x, y = custody.slot_to_xy(free_slot.slot_index)
        await custody._transition(ownership, ItemLocationState.WAREHOUSE.value,
                                  warehouse_x=x, warehouse_y=y)

    async def clear_slot_holding_instance(self, user_id: int, item_instance_id: int) -> None:
        """Remove instance from the user's grid (slot cleared)."""
        res = await self.session.execute(
            select(InventorySlot)
            .where(
                InventorySlot.user_id == user_id,
                InventorySlot.item_instance_id == item_instance_id,
            )
            .with_for_update()
        )
        slot = res.scalars().first()
        if not slot:
            raise HTTPException(400, "Item instance is not in your inventory grid")
        slot.item_instance_id = None
        slot.updated_at = datetime.utcnow()

    async def _ensure_slots(self, user_id: int) -> None:
        # Canonical reward grants may create only their occupied cells. Fill
        # missing presentation cells without committing a caller's mutation.
        async with self._txn():
            indices = set((await self.session.scalars(select(InventorySlot.slot_index).where(InventorySlot.user_id == user_id))).all())
            if len(indices) == self.GRID_SIZE:
                return
            # Serialize first/sparse initialization for this account; re-read
            # after the lock so simultaneous reads cannot create duplicates.
            await self.session.execute(select(User.id).where(User.id == int(user_id)).with_for_update())
            indices = set((await self.session.scalars(select(InventorySlot.slot_index).where(InventorySlot.user_id == user_id))).all())
            now = datetime.utcnow()
            for idx in range(self.GRID_SIZE):
                if idx not in indices:
                    self.session.add(InventorySlot(user_id=user_id, slot_index=idx, item_instance_id=None, updated_at=now))
            await self.session.flush()

    async def _bootstrap_from_stash_if_needed(self, user_id: int) -> None:
        """
        One-time bootstrap for existing accounts: convert `stash` aggregate rows
        into grid item_instances and place them sequentially into empty slots.
        """
        # If any slot occupied, assume already bootstrapped.
        occ = await self.session.execute(
            select(InventorySlot)
            .where(InventorySlot.user_id == user_id, InventorySlot.item_instance_id.isnot(None))
            .limit(1)
        )
        if occ.scalars().first():
            return

        stash_res = await self.session.execute(
            select(Stash)
            .where(Stash.user_id == user_id)
            .order_by(Stash.id)
            .with_for_update(of=Stash)
            .execution_options(populate_existing=True)
            .options(joinedload(Stash.item))
        )
        stash_rows: List[Stash] = list(stash_res.scalars().all())
        if not stash_rows:
            return

        # Load empty slots in order and fill.
        slots_res = await self.session.execute(
            select(InventorySlot)
            .where(InventorySlot.user_id == user_id)
            .order_by(InventorySlot.slot_index.asc())
            .with_for_update()
        )
        slots: List[InventorySlot] = list(slots_res.scalars().all())
        free: List[InventorySlot] = [s for s in slots if s.item_instance_id is None]

        def take_slot() -> InventorySlot:
            if not free:
                raise HTTPException(400, "Inventory grid is full; cannot migrate stash")
            return free.pop(0)

        async with self._txn():
            for row in stash_rows:
                template: Item | None = getattr(row, "item", None)
                if template is None:
                    # Fallback load
                    template = await self.session.get(Item, row.item_id)
                qty = int(row.quantity or 0)
                if qty <= 0:
                    continue
                if template and _item_is_stackable(template):
                    inst = ItemInstance(
                        owner_user_id=user_id,
                        template_item_id=row.item_id,
                        stack_qty=qty,
                        created_at=datetime.utcnow(),
                    )
                    self.session.add(inst)
                    await self.session.flush()
                    slot = take_slot()
                    slot.item_instance_id = inst.id
                    slot.updated_at = datetime.utcnow()
                    self.session.add(ItemOwnership(
                        item_instance_id=int(inst.id), owner_user_id=int(user_id),
                        location_type=ItemLocationState.WAREHOUSE.value,
                        warehouse_x=int(slot.slot_index) % 5,
                        warehouse_y=int(slot.slot_index) // 5,
                    ))
                else:
                    for _ in range(qty):
                        inst = ItemInstance(
                            owner_user_id=user_id,
                            template_item_id=row.item_id,
                            stack_qty=1,
                            created_at=datetime.utcnow(),
                        )
                        self.session.add(inst)
                        await self.session.flush()
                        slot = take_slot()
                        slot.item_instance_id = inst.id
                        slot.updated_at = datetime.utcnow()
                        self.session.add(ItemOwnership(
                            item_instance_id=int(inst.id), owner_user_id=int(user_id),
                            location_type=ItemLocationState.WAREHOUSE.value,
                            warehouse_x=int(slot.slot_index) % 5,
                            warehouse_y=int(slot.slot_index) // 5,
                        ))

            # Keep stash rows for backward compatibility, but zero them out to prevent double-spend.
            for row in stash_rows:
                row.quantity = 0

    async def get_grid(self, user_id: int) -> List[InventorySlot]:
        await self._ensure_slots(user_id)
        await self._bootstrap_from_stash_if_needed(user_id)
        res = await self.session.execute(
            select(InventorySlot)
            .where(InventorySlot.user_id == user_id)
            .order_by(InventorySlot.slot_index.asc())
            .options(joinedload(InventorySlot.item_instance).joinedload(ItemInstance.template))
        )
        return list(res.scalars().all())

    async def move(self, user_id: int, from_slot: int, to_slot: int) -> Tuple[InventorySlot, InventorySlot]:
        if from_slot == to_slot:
            raise HTTPException(400, "from_slot and to_slot must differ")
        if not (0 <= from_slot <= 99 and 0 <= to_slot <= 99):
            raise HTTPException(400, "Invalid slot index")

        a, b = sorted([from_slot, to_slot])
        async with self._txn():
            res = await self.session.execute(
                select(InventorySlot)
                .where(and_(InventorySlot.user_id == user_id, InventorySlot.slot_index.in_([a, b])))
                .with_for_update()
            )
            slots = {s.slot_index: s for s in res.scalars().all()}
            if a not in slots or b not in slots:
                raise HTTPException(400, "Inventory slots not initialized")
            slot_from = slots[from_slot]
            slot_to = slots[to_slot]
            if slot_from.item_instance_id:
                await validate_item_instance_not_equipped_elsewhere(self.session, int(slot_from.item_instance_id))
                await validate_item_instance_not_auction_listed(self.session, int(slot_from.item_instance_id))
            if slot_to.item_instance_id:
                await validate_item_instance_not_equipped_elsewhere(self.session, int(slot_to.item_instance_id))
                await validate_item_instance_not_auction_listed(self.session, int(slot_to.item_instance_id))
            slot_from.item_instance_id, slot_to.item_instance_id = slot_to.item_instance_id, slot_from.item_instance_id
            now = datetime.utcnow()
            slot_from.updated_at = now
            slot_to.updated_at = now
            for slot in (slot_from, slot_to):
                if slot.item_instance_id:
                    ownership = (await self.session.execute(
                        select(ItemOwnership).where(ItemOwnership.item_instance_id == int(slot.item_instance_id)).with_for_update()
                    )).scalars().first()
                    if ownership is None:
                        ownership = ItemOwnership(
                            item_instance_id=int(slot.item_instance_id), owner_user_id=int(user_id),
                            location_type=ItemLocationState.WAREHOUSE.value,
                        )
                        self.session.add(ownership)
                    ownership.location_type = ItemLocationState.WAREHOUSE.value
                    ownership.owner_user_id = int(user_id)
                    ownership.warehouse_x = int(slot.slot_index) % 5
                    ownership.warehouse_y = int(slot.slot_index) // 5
                    ownership.hero_id = None
                    ownership.equipment_slot = None
                    ownership.auction_id = None
                    ownership.auction_lot_id = None
                    ownership.craft_job_id = None
                    ownership.version = int(ownership.version or 1) + 1
                    ownership.updated_at = now

        # Reload with joins for response
        refreshed = await self.session.execute(
            select(InventorySlot)
            .where(and_(InventorySlot.user_id == user_id, InventorySlot.slot_index.in_([from_slot, to_slot])))
            .options(joinedload(InventorySlot.item_instance).joinedload(ItemInstance.template))
        )
        got = {s.slot_index: s for s in refreshed.scalars().all()}
        return got[from_slot], got[to_slot]
