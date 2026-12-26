"""Focused PostgreSQL contract tests for the canonical item ownership FSM."""

from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4
import asyncio

import pytest
from fastapi import HTTPException
from sqlalchemy import select

from app.database.models.hero import Hero
from app.database.models.models import (
    Auction,
    Equipment,
    InventorySlot,
    Item,
    ItemInstance,
    ItemLocationState,
    ItemOwnership,
    SlotType,
)
from app.database.models.user import User
from app.services.item_ownership import ItemOwnershipError, ItemOwnershipService
from tests.item_ownership_invariants import (
    assert_item_has_exactly_one_location,
    assert_no_duplicate_grid_cells,
    assert_no_duplicate_equipment_slots,
    assert_no_cross_user_equipment,
    assert_no_live_item_in_multiple_workflows,
)


async def _setup(session, *, item_type= "weapon", slot_type="weapon"):
    user = User(username=f"own_{uuid4().hex[:8]}", email=f"own_{uuid4().hex[:8]}@example.com", balance=Decimal("100"), reserved=Decimal("0"))
    session.add(user)
    await session.flush()
    hero = Hero(name=f"Hero_{uuid4().hex[:6]}", owner_id=user.id, primary_role="STRIKER", locale="en")
    item = Item(name=f"Item_{uuid4().hex[:6]}", description="", type=item_type, slot_type=slot_type)
    session.add_all([hero, item])
    await session.flush()
    inst = ItemInstance(owner_user_id=user.id, template_item_id=item.id, stack_qty=1, created_at=datetime.utcnow())
    session.add(inst)
    await session.flush()
    slots = [InventorySlot(user_id=user.id, slot_index=i) for i in range(100)]
    slots[0].item_instance_id = inst.id
    session.add_all(slots)
    await session.commit()
    return user, hero, item, inst


@pytest.mark.asyncio
async def test_canonical_warehouse_equip_unequip_round_trip(async_session):
    user, hero, _item, inst = await _setup(async_session)
    service = ItemOwnershipService(async_session)

    placed = await service.place_in_warehouse(user.id, inst.id, x=0, y=0)
    assert placed.state == ItemLocationState.WAREHOUSE.value
    equipped = await service.equip_item(user.id, inst.id, hero.id, SlotType.weapon.value)
    assert equipped.state == ItemLocationState.EQUIPPED.value
    row = await service.get(inst.id)
    assert row and row.hero_id == hero.id and row.warehouse_x is None
    assert (await async_session.execute(select(Equipment).where(Equipment.item_instance_id == inst.id))).scalars().first()

    returned = await service.unequip_item(user.id, inst.id)
    assert returned.state == ItemLocationState.WAREHOUSE.value
    row = await service.get(inst.id)
    assert row and row.hero_id is None and row.warehouse_x is not None
    assert (await async_session.execute(select(Equipment).where(Equipment.item_instance_id == inst.id))).scalars().first() is None
    await assert_item_has_exactly_one_location(async_session, inst.id)
    await assert_no_duplicate_grid_cells(async_session)
    await assert_no_duplicate_equipment_slots(async_session)
    await assert_no_cross_user_equipment(async_session)
    await assert_no_live_item_in_multiple_workflows(async_session)


@pytest.mark.asyncio
async def test_canonical_state_rejects_stale_and_duplicate_cell(async_session):
    user, _hero, _item, inst = await _setup(async_session, item_type="resource", slot_type="gadget")
    service = ItemOwnershipService(async_session)
    row = await service.get(inst.id)
    assert row is None
    await service.place_in_warehouse(user.id, inst.id, x=0, y=0)
    row = await service.get(inst.id)
    assert row is not None
    with pytest.raises(ItemOwnershipError) as stale:
        await service.move_warehouse_item(user.id, inst.id, x=1, y=0, expected_version=row.version - 1)
    assert stale.value.code == "STALE_ITEM_VERSION"
    other = ItemInstance(owner_user_id=user.id, template_item_id=_item.id, stack_qty=1, created_at=datetime.utcnow())
    async_session.add(other)
    await async_session.flush()
    with pytest.raises(ItemOwnershipError) as occupied:
        await service.place_in_warehouse(user.id, other.id, x=0, y=0)
    assert occupied.value.code == "WAREHOUSE_CELL_OCCUPIED"


@pytest.mark.asyncio
async def test_auction_escrow_blocks_equipment_and_releases_once(async_session):
    user, hero, item, inst = await _setup(async_session)
    service = ItemOwnershipService(async_session)
    await service.place_in_warehouse(user.id, inst.id, x=0, y=0)
    auction = Auction(item_id=item.id, item_instance_id=inst.id, seller_id=user.id, start_price=Decimal("1"), current_price=Decimal("1"), end_time=datetime.utcnow() + timedelta(hours=1), status="active", quantity=1)
    async_session.add(auction)
    await async_session.flush()
    reserved = await service.reserve_for_auction(user.id, inst.id, auction_id=auction.id)
    assert reserved.state == ItemLocationState.AUCTION_ESCROW.value
    with pytest.raises(ItemOwnershipError) as blocked:
        await service.equip_item(user.id, inst.id, hero.id, "weapon")
    assert blocked.value.code == "ITEM_LOCATION_CONFLICT"
    released = await service.release_from_auction(user.id, inst.id, auction_id=auction.id)
    assert released.state == ItemLocationState.WAREHOUSE.value
    with pytest.raises(ItemOwnershipError):
        await service.release_from_auction(user.id, inst.id, auction_id=auction.id)


@pytest.mark.asyncio
async def test_craft_consumption_is_terminal_and_not_deleted(async_session):
    user, _hero, _item, inst = await _setup(async_session, item_type="material", slot_type="gadget")
    service = ItemOwnershipService(async_session)
    await service.place_in_warehouse(user.id, inst.id, x=0, y=0)
    # Keep this test independent of catalog seeds and test execution order.
    from app.database.models.craft import CraftQueue, CraftRecipe
    recipe = CraftRecipe(name="Ownership consumption fixture", item_type="equipment")
    async_session.add(recipe)
    await async_session.flush()
    queue = CraftQueue(user_id=user.id, recipe_id=recipe.id, ready_at=datetime.utcnow())
    async_session.add(queue)
    await async_session.flush()
    await service.reserve_for_crafting(user.id, inst.id, queue.id)
    consumed = await service.consume_reserved_item(user.id, inst.id, queue.id)
    assert consumed.state == ItemLocationState.CONSUMED.value
    assert await async_session.get(ItemInstance, inst.id) is not None
    with pytest.raises(ItemOwnershipError) as blocked:
        await service.place_in_warehouse(user.id, inst.id, x=1, y=0)
    assert blocked.value.code == "ITEM_LOCATION_CONFLICT"


@pytest.mark.asyncio
async def test_database_unique_equipment_slot_is_canonical(async_session):
    user, hero, item, inst = await _setup(async_session)
    second = ItemInstance(owner_user_id=user.id, template_item_id=item.id, stack_qty=1, created_at=datetime.utcnow())
    async_session.add(second)
    await async_session.flush()
    service = ItemOwnershipService(async_session)
    await service.place_in_warehouse(user.id, inst.id, x=0, y=0)
    await service.place_in_warehouse(user.id, second.id, x=1, y=0)
    await service.equip_item(user.id, inst.id, hero.id, "weapon")
    with pytest.raises(ItemOwnershipError) as occupied:
        await service.equip_item(user.id, second.id, hero.id, "weapon")
    assert occupied.value.code == "EQUIPMENT_SLOT_OCCUPIED"


@pytest.mark.asyncio
async def test_concurrent_moves_have_one_winner(async_session):
    user, _hero, _item, inst = await _setup(async_session, item_type="resource", slot_type="gadget")
    await ItemOwnershipService(async_session).place_in_warehouse(user.id, inst.id, x=0, y=0)
    initial = await ItemOwnershipService(async_session).get(inst.id)
    assert initial is not None
    from app.database.session import AsyncSessionLocal

    async def move(x: int):
        async with AsyncSessionLocal() as session:
            try:
                result = await ItemOwnershipService(session).move_warehouse_item(user.id, inst.id, x=x, y=0, expected_version=int(initial.version))
                return ("ok", result.state)
            except ItemOwnershipError as exc:
                return ("conflict", exc.code)

    results = await asyncio.gather(move(1), move(2))
    assert sum(result[0] == "ok" for result in results) == 1
    assert sum(result[0] == "conflict" for result in results) == 1
