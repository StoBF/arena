"""Canonical transactional ownership boundary for physical item instances.

All writable inventory/equipment/auction/crafting integrations should call this
service.  It locks the one canonical row first, validates the state machine,
and changes exactly one state in one transaction.  Legacy tables are updated
only as compatibility projections; they are never consulted as independent
sources of truth once a canonical row exists.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import noload

from app.database.models.hero import Hero
from app.database.models.models import (
    Auction,
    AuctionLot,
    Equipment,
    InventorySlot,
    Item,
    ItemInstance,
    ItemLocationState,
    ItemOwnership,
)
from app.services.base_service import BaseService
from app.services.item_eligibility import require_equippable_instance, require_equippable_item_type
from app.services.hero_operational_state import validate_hero_for_loadout_change
from app.services.hero_activity import assert_idle, require_owner_epoch


GRID_WIDTH = 5
GRID_HEIGHT = 20
GRID_CAPACITY = GRID_WIDTH * GRID_HEIGHT


class ItemOwnershipError(HTTPException):
    """Stable domain error; raw SQL/constraint text is never exposed."""

    def __init__(self, code: str, message: str, status_code: int = 409):
        self.code = code
        self.message = message
        super().__init__(status_code=status_code, detail={"code": code, "message": message})


def retired_item_api_error(code: str, message: str, replacement: str) -> HTTPException:
    """Stable public response for removed legacy ownership payloads/routes."""
    return HTTPException(
        status_code=410,
        detail={"code": code, "message": message, "replacement": replacement},
        headers={"Deprecation": "true"},
    )


@dataclass(frozen=True)
class OwnershipTransition:
    item_instance_id: int
    owner_user_id: int
    previous_state: str
    state: str
    version: int
    warehouse_x: Optional[int] = None
    warehouse_y: Optional[int] = None
    hero_id: Optional[int] = None
    equipment_slot: Optional[str] = None
    auction_id: Optional[int] = None
    auction_lot_id: Optional[int] = None
    craft_job_id: Optional[int] = None


class ItemOwnershipService(BaseService):
    """Single writer for item-location state transitions."""

    GRID_WIDTH = GRID_WIDTH
    GRID_HEIGHT = GRID_HEIGHT
    GRID_CAPACITY = GRID_CAPACITY

    async def create_reward_item(
        self,
        user_id: int,
        template_item_id: int,
        *,
        quantity: int = 1,
        provenance: Optional[dict] = None,
    ) -> OwnershipTransition:
        """Create one canonical physical reward item in Warehouse/overflow.

        This is intentionally the only Phase 2E physical-item entry point.
        It does not commit; the caller's settlement transaction owns atomicity.
        A full Warehouse is represented by canonical WAREHOUSE ownership with
        null coordinates (the explicit overflow projection).
        """
        if int(quantity) <= 0:
            raise ItemOwnershipError("INVALID_REWARD_QUANTITY", "Reward item quantity must be positive", 422)
        template = await self.session.get(Item, int(template_item_id), with_for_update=True)
        if template is None:
            raise ItemOwnershipError("REWARD_ITEM_TEMPLATE_NOT_FOUND", "Reward item template was not found", 422)
        try:
            x, y = await self._first_free_cell(int(user_id))
        except ItemOwnershipError as exc:
            if exc.code != "WAREHOUSE_FULL":
                raise
            x = y = None
        instance = ItemInstance(
            owner_user_id=int(user_id), template_item_id=int(template_item_id),
            stack_qty=int(quantity), created_at=datetime.utcnow(),
        )
        self.session.add(instance)
        await self.session.flush()
        ownership = ItemOwnership(
            item_instance_id=int(instance.id), owner_user_id=int(user_id),
            location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=x,
            warehouse_y=y, version=1, provenance_snapshot=dict(provenance or {}),
        )
        self.session.add(ownership)
        await self.session.flush()
        if x is not None and y is not None:
            slot_index = self.xy_to_slot(int(x), int(y))
            slot = (await self.session.execute(
                select(InventorySlot).where(
                    InventorySlot.user_id == int(user_id),
                    InventorySlot.slot_index == slot_index,
                ).with_for_update()
            )).scalars().first()
            if slot is not None:
                if slot.item_instance_id not in (None, int(instance.id)):
                    raise ItemOwnershipError("WAREHOUSE_CELL_OCCUPIED", "Warehouse cell became occupied")
                slot.item_instance_id = int(instance.id)
            else:
                self.session.add(InventorySlot(user_id=int(user_id), slot_index=slot_index, item_instance_id=int(instance.id)))
        return OwnershipTransition(
            item_instance_id=int(instance.id), owner_user_id=int(user_id),
            previous_state="NEW", state=ItemLocationState.WAREHOUSE.value,
            version=1, warehouse_x=x, warehouse_y=y,
        )

    @staticmethod
    def slot_to_xy(slot_index: int) -> tuple[int, int]:
        if not 0 <= int(slot_index) < GRID_CAPACITY:
            raise ItemOwnershipError("INVALID_WAREHOUSE_COORDINATES", "Warehouse coordinates are outside the 5x20 grid", 422)
        return int(slot_index) % GRID_WIDTH, int(slot_index) // GRID_WIDTH

    @staticmethod
    def xy_to_slot(x: int, y: int) -> int:
        if not 0 <= int(x) < GRID_WIDTH or not 0 <= int(y) < GRID_HEIGHT:
            raise ItemOwnershipError("INVALID_WAREHOUSE_COORDINATES", "Warehouse coordinates are outside the 5x20 grid", 422)
        return int(y) * GRID_WIDTH + int(x)

    async def _legacy_projection(self, item_instance_id: int) -> tuple[str, dict]:
        slots = (await self.session.execute(select(InventorySlot).where(InventorySlot.item_instance_id == item_instance_id).order_by(InventorySlot.id))).scalars().all()
        equipment = (await self.session.execute(select(Equipment).where(Equipment.item_instance_id == item_instance_id).order_by(Equipment.id))).scalars().all()
        auctions = (await self.session.execute(select(Auction).where(Auction.item_instance_id == item_instance_id, Auction.status == "active").order_by(Auction.id))).scalars().all()
        refs = int(bool(slots)) + int(bool(equipment)) + int(bool(auctions))
        if len(slots) > 1 or len(equipment) > 1 or len(auctions) > 1 or refs > 1:
            return ItemLocationState.QUARANTINED.value, {}
        if slots:
            x, y = self.slot_to_xy(int(slots[0].slot_index))
            return ItemLocationState.WAREHOUSE.value, {"warehouse_x": x, "warehouse_y": y}
        if equipment:
            return ItemLocationState.EQUIPPED.value, {"hero_id": int(equipment[0].hero_id), "equipment_slot": str(equipment[0].slot)}
        if auctions:
            return ItemLocationState.AUCTION_ESCROW.value, {"auction_id": int(auctions[0].id)}
        return ItemLocationState.WAREHOUSE.value, {}

    async def _ensure_ownership(self, item_instance_id: int, *, for_update: bool = True) -> ItemOwnership:
        query = select(ItemOwnership).where(ItemOwnership.item_instance_id == int(item_instance_id)).execution_options(populate_existing=True)
        if for_update:
            query = query.with_for_update()
        row = (await self.session.execute(query)).scalars().first()
        if row:
            return row
        inst = (await self.session.execute(select(ItemInstance).where(ItemInstance.id == int(item_instance_id)).with_for_update().execution_options(populate_existing=True))).scalars().first()
        if not inst:
            raise ItemOwnershipError("ITEM_NOT_FOUND", "Item instance was not found", 404)
        state, values = await self._legacy_projection(int(inst.id))
        row = ItemOwnership(item_instance_id=int(inst.id), owner_user_id=int(inst.owner_user_id), location_type=state, version=1, **values)
        self.session.add(row)
        await self.session.flush()
        return row

    async def _locked_instance(self, item_instance_id: int) -> tuple[ItemInstance, ItemOwnership]:
        inst = (await self.session.execute(select(ItemInstance).where(ItemInstance.id == int(item_instance_id)).with_for_update().execution_options(populate_existing=True))).scalars().first()
        if not inst:
            raise ItemOwnershipError("ITEM_NOT_FOUND", "Item instance was not found", 404)
        row = await self._ensure_ownership(int(item_instance_id))
        if inst.owner_user_id != row.owner_user_id:
            raise ItemOwnershipError("ITEM_CUSTODY_MISMATCH", "Canonical and physical owners do not match")
        return inst, row

    async def consume_revival_item(self, user_id: int, item_instance_id: int, *,
                                    template_item_id: int, expected_version: int) -> OwnershipTransition:
        """Caller authorizes the case and template; no separate commit or inferred authority."""
        if not self.session.in_transaction():
            raise ItemOwnershipError("LIFE_TRANSACTION_REQUIRED", "Lock the fatal case before consumption")
        inst, loc = await self._locked_instance(item_instance_id)
        self._check_owner(inst, user_id)
        self._check_version(loc, expected_version)
        template = await self.session.get(Item, template_item_id, with_for_update={"read": True}, populate_existing=True)
        if (type(expected_version) is not int or expected_version <= 0 or loc.location_type != "WAREHOUSE"
                or inst.stack_qty != 1 or template is None or inst.template_item_id != template_item_id
                or getattr(template.type, "value", template.type) not in {"consumable", "artifact"}):
            raise ItemOwnershipError("REVIVAL_ITEM_INVALID", "An available single authorized revival item is required")
        cells = list((await self.session.scalars(select(InventorySlot).where(
            InventorySlot.item_instance_id == item_instance_id).with_for_update()
            .execution_options(populate_existing=True))).all())
        coords = (loc.warehouse_x, loc.warehouse_y)
        if (coords == (None, None) and cells) or (coords != (None, None) and (
                None in coords or len(cells) != 1 or cells[0].user_id != user_id
                or cells[0].slot_index != self.xy_to_slot(*coords))):
            raise ItemOwnershipError("ITEM_CUSTODY_MISMATCH", "Corrupt revival item location")
        from app.services.item_operational_state import validate_item_instance_not_auction_listed
        await validate_item_instance_not_auction_listed(self.session, item_instance_id)
        for cell in cells:
            cell.item_instance_id = None
        return await self._transition(loc, ItemLocationState.CONSUMED.value)

    @staticmethod
    def _check_version(row: ItemOwnership, expected_version: Optional[int]) -> None:
        if row.location_type == ItemLocationState.QUARANTINED.value:
            raise ItemOwnershipError(
                "ITEM_QUARANTINED",
                "This item is quarantined pending ownership conflict resolution",
            )
        if expected_version is not None and int(row.version) != int(expected_version):
            raise ItemOwnershipError("STALE_ITEM_VERSION", "The item changed; refresh and retry")

    @staticmethod
    def _check_owner(inst: ItemInstance, user_id: int) -> None:
        if int(inst.owner_user_id) != int(user_id):
            raise ItemOwnershipError("ITEM_NOT_OWNED", "You do not own this item instance", 403)

    async def _cell_available(self, user_id: int, x: int, y: int, item_instance_id: Optional[int] = None) -> None:
        self.xy_to_slot(x, y)
        q = select(ItemOwnership).where(
            ItemOwnership.owner_user_id == int(user_id),
            ItemOwnership.location_type == ItemLocationState.WAREHOUSE.value,
            ItemOwnership.warehouse_x == int(x),
            ItemOwnership.warehouse_y == int(y),
        )
        if item_instance_id is not None:
            q = q.where(ItemOwnership.item_instance_id != int(item_instance_id))
        existing = (await self.session.execute(q.with_for_update())).scalars().first()
        if existing:
            raise ItemOwnershipError("WAREHOUSE_CELL_OCCUPIED", "That warehouse cell is occupied")

    async def _first_free_cell(self, user_id: int, *, exclude_instance_id: Optional[int] = None) -> tuple[int, int]:
        rows = (await self.session.execute(select(ItemOwnership.warehouse_x, ItemOwnership.warehouse_y).where(ItemOwnership.owner_user_id == int(user_id), ItemOwnership.location_type == ItemLocationState.WAREHOUSE.value, ItemOwnership.warehouse_x.is_not(None), ItemOwnership.warehouse_y.is_not(None)))).all()
        occupied = {(int(x), int(y)) for x, y in rows}
        if exclude_instance_id is not None:
            row = await self._ensure_ownership(int(exclude_instance_id), for_update=False)
            if row.warehouse_x is not None and row.warehouse_y is not None:
                occupied.discard((int(row.warehouse_x), int(row.warehouse_y)))
        for index in range(GRID_CAPACITY):
            x, y = self.slot_to_xy(index)
            if (x, y) not in occupied:
                return x, y
        raise ItemOwnershipError("WAREHOUSE_FULL", "Warehouse has no free cell")

    async def _transition(self, row: ItemOwnership, state: str, **values) -> OwnershipTransition:
        previous = str(row.location_type)
        row.location_type = state
        for name in ("hero_id", "equipment_slot", "warehouse_x", "warehouse_y", "auction_id", "auction_lot_id", "craft_job_id"):
            setattr(row, name, values.get(name))
        row.version = int(row.version or 1) + 1
        row.updated_at = datetime.utcnow()
        await self.session.flush()
        return OwnershipTransition(
            item_instance_id=int(row.item_instance_id), owner_user_id=int(row.owner_user_id), previous_state=previous,
            state=str(row.location_type), version=int(row.version), warehouse_x=row.warehouse_x, warehouse_y=row.warehouse_y,
            hero_id=row.hero_id, equipment_slot=row.equipment_slot, auction_id=row.auction_id,
            auction_lot_id=row.auction_lot_id, craft_job_id=row.craft_job_id,
        )

    async def place_in_warehouse(self, user_id: int, item_instance_id: int, *, x: Optional[int] = None, y: Optional[int] = None, expected_version: Optional[int] = None) -> OwnershipTransition:
        async with self._txn():
            inst, row = await self._locked_instance(item_instance_id)
            self._check_owner(inst, user_id)
            self._check_version(row, expected_version)
            if row.location_type != ItemLocationState.WAREHOUSE.value:
                raise ItemOwnershipError("ITEM_LOCATION_CONFLICT", "Item is not available for warehouse placement")
            if x is None or y is None:
                x, y = await self._first_free_cell(user_id, exclude_instance_id=item_instance_id)
            await self._cell_available(user_id, int(x), int(y), item_instance_id)
            result = await self._transition(row, ItemLocationState.WAREHOUSE.value, warehouse_x=int(x), warehouse_y=int(y))
            # Maintain the legacy grid projection while it remains in use.
            slot_index = self.xy_to_slot(int(x), int(y))
            target = (await self.session.execute(select(InventorySlot).where(InventorySlot.user_id == int(user_id), InventorySlot.slot_index == slot_index).with_for_update())).scalars().first()
            if target and target.item_instance_id not in (None, int(item_instance_id)):
                raise ItemOwnershipError("WAREHOUSE_CELL_OCCUPIED", "That warehouse cell is occupied")
            old_slots = (await self.session.execute(select(InventorySlot).where(InventorySlot.item_instance_id == int(item_instance_id)).with_for_update())).scalars().all()
            for old in old_slots:
                old.item_instance_id = None
            # The physical slot index is immediately unique. SQLAlchemy sorts
            # UPDATEs by PK, so release first even when moving 23 -> 20.
            await self.session.flush()
            if target:
                target.item_instance_id = int(item_instance_id)
            else:
                self.session.add(InventorySlot(user_id=int(user_id), slot_index=slot_index, item_instance_id=int(item_instance_id)))
            return result

    async def move_warehouse_item(self, user_id: int, item_instance_id: int, *, x: int, y: int, expected_version: Optional[int] = None) -> OwnershipTransition:
        return await self.place_in_warehouse(user_id, item_instance_id, x=x, y=y, expected_version=expected_version)

    async def equip_item(self, user_id: int, item_instance_id: int, hero_id: int, equipment_slot: str, *, expected_version: Optional[int] = None, expected_owner_epoch: int | None = None) -> OwnershipTransition:
        async with self._txn():
            # Match battle admission and the public equip path: hero before item.
            hero = (await self.session.execute(select(Hero).options(noload(Hero.stats)).where(Hero.id == int(hero_id)).with_for_update().execution_options(populate_existing=True))).scalars().first()
            if not hero or int(hero.owner_id) != int(user_id):
                raise ItemOwnershipError("ITEM_NOT_OWNED", "You do not own this hero", 403)
            await validate_hero_for_loadout_change(self.session, hero)
            require_owner_epoch(hero, expected_owner_epoch)
            await assert_idle(self.session, hero_id)
            inst, row = await self._locked_instance(item_instance_id)
            self._check_owner(inst, user_id)
            self._check_version(row, expected_version)
            if row.location_type != ItemLocationState.WAREHOUSE.value:
                if row.location_type == ItemLocationState.EQUIPPED.value:
                    raise ItemOwnershipError("ITEM_ALREADY_EQUIPPED", "Item is already equipped")
                raise ItemOwnershipError("ITEM_LOCATION_CONFLICT", "Item is not in the warehouse")
            existing = (await self.session.execute(select(ItemOwnership).where(ItemOwnership.hero_id == int(hero_id), ItemOwnership.equipment_slot == str(equipment_slot), ItemOwnership.location_type == ItemLocationState.EQUIPPED.value).with_for_update())).scalars().first()
            if existing and int(existing.item_instance_id) != int(item_instance_id):
                raise ItemOwnershipError("EQUIPMENT_SLOT_OCCUPIED", "That equipment slot is occupied")
            template = await self.session.get(Item, int(inst.template_item_id), with_for_update={"read": True}, populate_existing=True)
            require_equippable_instance(template, inst, str(equipment_slot))
            old_slots = (await self.session.execute(select(InventorySlot).where(InventorySlot.item_instance_id == int(item_instance_id)).with_for_update())).scalars().all()
            for old in old_slots:
                old.item_instance_id = None
            result = await self._transition(row, ItemLocationState.EQUIPPED.value, hero_id=int(hero_id), equipment_slot=str(equipment_slot))
            eq = (await self.session.execute(select(Equipment).where(Equipment.item_instance_id == int(item_instance_id)).with_for_update())).scalars().first()
            if not eq:
                self.session.add(Equipment(hero_id=int(hero_id), item_id=int(inst.template_item_id), item_instance_id=int(item_instance_id), slot=str(equipment_slot)))
            return result

    async def unequip_item(self, user_id: int, item_instance_id: int, *, expected_version: Optional[int] = None, x: Optional[int] = None, y: Optional[int] = None, expected_owner_epoch: int | None = None) -> OwnershipTransition:
        async with self._txn():
            # Discover without locking an item ahead of the hero. Recheck the
            # canonical relation after both locks; a concurrent transition may
            # have changed the discovered relation while this request waited.
            hero_id = await self.session.scalar(select(ItemOwnership.hero_id).where(ItemOwnership.item_instance_id == int(item_instance_id)))
            if hero_id is None:
                hero_id = await self.session.scalar(select(Equipment.hero_id).where(Equipment.item_instance_id == int(item_instance_id)))
            hero = None
            if hero_id is not None:
                hero = (await self.session.execute(select(Hero).options(noload(Hero.stats)).where(Hero.id == int(hero_id)).with_for_update().execution_options(populate_existing=True))).scalars().first()
            inst, row = await self._locked_instance(item_instance_id)
            self._check_owner(inst, user_id)
            self._check_version(row, expected_version)
            if row.location_type != ItemLocationState.EQUIPPED.value:
                raise ItemOwnershipError("ITEM_NOT_EQUIPPED", "Item is not equipped")
            if hero is None or int(row.hero_id or 0) != int(hero.id):
                raise ItemOwnershipError("ITEM_LOCATION_CONFLICT", "The equipped hero changed; refresh and retry")
            if int(hero.owner_id) != int(user_id):
                raise ItemOwnershipError("ITEM_NOT_OWNED", "You do not own this hero", 403)
            await validate_hero_for_loadout_change(self.session, hero)
            require_owner_epoch(hero, expected_owner_epoch)
            await assert_idle(self.session, hero.id)
            projection = await self.session.scalar(select(Equipment).where(
                Equipment.item_instance_id == int(item_instance_id)).with_for_update()
                .execution_options(populate_existing=True))
            if (projection is None or projection.hero_id != hero.id or projection.item_id != inst.template_item_id
                    or projection.slot != row.equipment_slot or inst.stack_qty != 1):
                raise ItemOwnershipError("ITEM_CUSTODY_MISMATCH", "Equipped copy and ownership disagree")
            if (x is None) != (y is None):
                raise ItemOwnershipError("INVALID_WAREHOUSE_COORDINATES", "Supply both coordinates", 422)
            if x is None:
                x, y = await self._first_free_cell(user_id)
            await self._cell_available(user_id, int(x), int(y), item_instance_id)
            result = await self._transition(row, ItemLocationState.WAREHOUSE.value, warehouse_x=int(x), warehouse_y=int(y))
            await self.session.delete(projection)
            slot_index = self.xy_to_slot(int(x), int(y))
            target = (await self.session.execute(select(InventorySlot).where(InventorySlot.user_id == int(user_id), InventorySlot.slot_index == slot_index).with_for_update())).scalars().first()
            if target:
                if target.item_instance_id not in (None, int(item_instance_id)):
                    raise ItemOwnershipError("WAREHOUSE_CELL_OCCUPIED", "That warehouse cell is occupied")
                target.item_instance_id = int(item_instance_id)
            else:
                self.session.add(InventorySlot(user_id=int(user_id), slot_index=slot_index, item_instance_id=int(item_instance_id)))
            return result

    async def reserve_for_auction(self, user_id: int, item_instance_id: int, *, auction_id: Optional[int] = None, auction_lot_id: Optional[int] = None, expected_version: Optional[int] = None) -> OwnershipTransition:
        if bool(auction_id) == bool(auction_lot_id):
            raise ItemOwnershipError("INVALID_AUCTION_RESERVATION", "Exactly one auction relation is required", 422)
        async with self._txn():
            inst, row = await self._locked_instance(item_instance_id)
            self._check_owner(inst, user_id)
            self._check_version(row, expected_version)
            if row.location_type != ItemLocationState.WAREHOUSE.value:
                raise ItemOwnershipError("ITEM_LOCATION_CONFLICT", "Only a warehouse item can be listed")
            slots = (await self.session.execute(select(InventorySlot).where(InventorySlot.item_instance_id == int(item_instance_id)).with_for_update())).scalars().all()
            for slot in slots:
                slot.item_instance_id = None
            return await self._transition(row, ItemLocationState.AUCTION_ESCROW.value, auction_id=auction_id, auction_lot_id=auction_lot_id)

    async def release_from_auction(self, user_id: int, item_instance_id: int, *, auction_id: Optional[int] = None, auction_lot_id: Optional[int] = None, expected_version: Optional[int] = None) -> OwnershipTransition:
        async with self._txn():
            inst, row = await self._locked_instance(item_instance_id)
            self._check_owner(inst, user_id)
            self._check_version(row, expected_version)
            if row.location_type != ItemLocationState.AUCTION_ESCROW.value or (auction_id is not None and row.auction_id != int(auction_id)) or (auction_lot_id is not None and row.auction_lot_id != int(auction_lot_id)):
                raise ItemOwnershipError("ITEM_AUCTION_RESERVED", "Item is not held by this auction")
            x, y = await self._first_free_cell(user_id)
            return await self._transition(row, ItemLocationState.WAREHOUSE.value, warehouse_x=x, warehouse_y=y)

    async def reserve_for_crafting(self, user_id: int, item_instance_id: int, craft_job_id: int, *, expected_version: Optional[int] = None) -> OwnershipTransition:
        async with self._txn():
            inst, row = await self._locked_instance(item_instance_id)
            self._check_owner(inst, user_id)
            self._check_version(row, expected_version)
            if row.location_type != ItemLocationState.WAREHOUSE.value:
                raise ItemOwnershipError("ITEM_CRAFT_RESERVED", "Item is not available for crafting")
            slots = (await self.session.execute(select(InventorySlot).where(InventorySlot.item_instance_id == int(item_instance_id)).with_for_update())).scalars().all()
            for slot in slots:
                slot.item_instance_id = None
            return await self._transition(row, ItemLocationState.CRAFT_RESERVED.value, craft_job_id=int(craft_job_id))

    async def split_and_reserve_for_crafting(
        self,
        user_id: int,
        item_instance_id: int,
        quantity: int,
        craft_job_id: int,
        *,
        expected_version: Optional[int] = None,
    ) -> tuple[ItemInstance, OwnershipTransition]:
        """Split a stack and reserve the requested physical quantity.

        The source instance remains a canonical WAREHOUSE item with its
        version advanced.  A new immutable physical instance represents the
        reserved quantity and is the exact input linked to the craft job.
        This is the only supported partial-stack policy; no aggregate/template
        quantity is ever consumed without an instance relation.
        """
        if int(quantity) <= 0:
            raise ItemOwnershipError("INVALID_CRAFT_QUANTITY", "Craft quantity must be positive", 422)
        async with self._txn():
            inst, row = await self._locked_instance(item_instance_id)
            self._check_owner(inst, user_id)
            self._check_version(row, expected_version)
            if row.location_type != ItemLocationState.WAREHOUSE.value:
                raise ItemOwnershipError("ITEM_CRAFT_RESERVED", "Item is not available for crafting")
            stack = int(inst.stack_qty or 0)
            if int(quantity) > stack:
                raise ItemOwnershipError("INVALID_CRAFT_QUANTITY", "Reservation exceeds available quantity", 422)
            if int(quantity) == stack:
                transition = await self.reserve_for_crafting(
                    user_id, item_instance_id, craft_job_id,
                    expected_version=int(row.version),
                )
                return inst, transition
            inst.stack_qty = stack - int(quantity)
            row.version = int(row.version or 1) + 1
            row.updated_at = datetime.utcnow()
            split = ItemInstance(
                owner_user_id=int(user_id),
                template_item_id=int(inst.template_item_id),
                stack_qty=int(quantity),
                created_at=datetime.utcnow(),
            )
            self.session.add(split)
            await self.session.flush()
            split_row = ItemOwnership(
                item_instance_id=int(split.id),
                owner_user_id=int(user_id),
                location_type=ItemLocationState.CRAFT_RESERVED.value,
                craft_job_id=int(craft_job_id),
                version=1,
                provenance_snapshot={"split_from": int(inst.id), "source_version": int(row.version) - 1,
                                     "source_provenance": dict(row.provenance_snapshot or {})},
            )
            self.session.add(split_row)
            await self.session.flush()
            return split, OwnershipTransition(
                item_instance_id=int(split.id), owner_user_id=int(user_id),
                previous_state=ItemLocationState.WAREHOUSE.value,
                state=ItemLocationState.CRAFT_RESERVED.value, version=1,
                craft_job_id=int(craft_job_id),
            )

    async def release_craft_reservation(self, user_id: int, item_instance_id: int, craft_job_id: int, *, expected_version: Optional[int] = None) -> OwnershipTransition:
        async with self._txn():
            inst, row = await self._locked_instance(item_instance_id)
            self._check_owner(inst, user_id)
            self._check_version(row, expected_version)
            if row.location_type != ItemLocationState.CRAFT_RESERVED.value or int(row.craft_job_id or 0) != int(craft_job_id):
                raise ItemOwnershipError("ITEM_CRAFT_RESERVED", "Item is not reserved by this craft job")
            try:
                x, y = await self._first_free_cell(user_id)
            except ItemOwnershipError as exc:
                if exc.code != "WAREHOUSE_FULL":
                    raise
                return await self._transition(row, ItemLocationState.WAREHOUSE.value)
            result = await self._transition(row, ItemLocationState.WAREHOUSE.value, warehouse_x=x, warehouse_y=y)
            target = (await self.session.execute(
                select(InventorySlot).where(
                    InventorySlot.user_id == int(user_id),
                    InventorySlot.slot_index == self.xy_to_slot(x, y),
                ).with_for_update()
            )).scalars().first()
            if target:
                if target.item_instance_id not in (None, int(item_instance_id)):
                    raise ItemOwnershipError("WAREHOUSE_CELL_OCCUPIED", "That warehouse cell is occupied")
                target.item_instance_id = int(item_instance_id)
            else:
                # Canonical rewards initialize only their occupied cells. A
                # cancelled split can return into a cell that has never had a
                # legacy row; keep the visible Warehouse projection complete.
                self.session.add(InventorySlot(user_id=int(user_id), slot_index=self.xy_to_slot(x, y),
                                               item_instance_id=int(item_instance_id)))
            return result

    async def consume_reserved_item(self, user_id: int, item_instance_id: int, craft_job_id: Optional[int] = None, *, expected_version: Optional[int] = None) -> OwnershipTransition:
        async with self._txn():
            inst, row = await self._locked_instance(item_instance_id)
            self._check_owner(inst, user_id)
            self._check_version(row, expected_version)
            if row.location_type != ItemLocationState.CRAFT_RESERVED.value:
                raise ItemOwnershipError("ITEM_CRAFT_RESERVED", "Item is not craft-reserved")
            if craft_job_id is not None and int(row.craft_job_id or 0) != int(craft_job_id):
                raise ItemOwnershipError("ITEM_CRAFT_RESERVED", "Item is reserved by another craft job")
            slots = (await self.session.execute(select(InventorySlot).where(InventorySlot.item_instance_id == int(item_instance_id)).with_for_update())).scalars().all()
            for slot in slots:
                slot.item_instance_id = None
            return await self._transition(row, ItemLocationState.CONSUMED.value)

    async def consume_reserved_quantity(
        self,
        user_id: int,
        item_instance_id: int,
        quantity: int,
        craft_job_id: Optional[int] = None,
        *,
        expected_version: Optional[int] = None,
    ) -> OwnershipTransition:
        """Consume part or all of a craft-reserved stack without bypassing the FSM."""
        if int(quantity) <= 0:
            raise ItemOwnershipError("INVALID_CRAFT_QUANTITY", "Craft quantity must be positive", 422)
        async with self._txn():
            inst, row = await self._locked_instance(item_instance_id)
            self._check_owner(inst, user_id)
            self._check_version(row, expected_version)
            if row.location_type != ItemLocationState.CRAFT_RESERVED.value:
                raise ItemOwnershipError("ITEM_CRAFT_RESERVED", "Item is not craft-reserved")
            if craft_job_id is not None and int(row.craft_job_id or 0) != int(craft_job_id):
                raise ItemOwnershipError("ITEM_CRAFT_RESERVED", "Item is reserved by another craft job")
            if int(quantity) > int(inst.stack_qty or 0):
                raise ItemOwnershipError("INVALID_CRAFT_QUANTITY", "Craft quantity exceeds the item stack", 422)
            remaining = int(inst.stack_qty or 0) - int(quantity)
            inst.stack_qty = remaining
            if remaining > 0:
                x, y = await self._first_free_cell(user_id)
                result = await self._transition(row, ItemLocationState.WAREHOUSE.value, warehouse_x=x, warehouse_y=y)
                target = (await self.session.execute(
                    select(InventorySlot).where(
                        InventorySlot.user_id == int(user_id),
                        InventorySlot.slot_index == self.xy_to_slot(x, y),
                    ).with_for_update()
                )).scalars().first()
                if target:
                    target.item_instance_id = int(item_instance_id)
                return result
            return await self._transition(row, ItemLocationState.CONSUMED.value)

    async def get(self, item_instance_id: int) -> Optional[ItemOwnership]:
        return (await self.session.execute(select(ItemOwnership).where(ItemOwnership.item_instance_id == int(item_instance_id)))).scalars().first()
