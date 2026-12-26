"""
Item operational invariants: concrete ``ItemInstance`` rows vs stash-template auctions.

Central rules live in ``app.services.item_operational_state`` and
``app.services.hero_operational_state``.
"""
from datetime import datetime
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import delete, select

from app.database.models.battle import BattleQueueEntry
from app.database.models.hero import Hero
from app.database.models.models import InventorySlot, Item, ItemInstance, ItemType, SlotType
from app.database.models.user import User
from app.services.equipment import EquipmentService
from app.services.hero import HeroService
from app.services.item_operational_state import (
    fetch_item_operational_snapshot,
    item_current_lock_reason,
)
from app.services.inventory_grid import InventoryGridService


async def _user(async_session) -> User:
    u = User(
        username=f"iu_{uuid4().hex[:8]}",
        email=f"iu_{uuid4().hex[:8]}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add(u)
    await async_session.commit()
    await async_session.refresh(u)
    return u


async def _hero(async_session, owner_id: int) -> Hero:
    h = Hero(
        name=f"H_{uuid4().hex[:6]}",
        owner_id=owner_id,
        primary_role="STRIKER",
        locale="en",
    )
    async_session.add(h)
    await async_session.commit()
    await async_session.refresh(h)
    return h


async def _weapon_item(async_session) -> Item:
    it = Item(
        name=f"W_{uuid4().hex[:6]}",
        description="",
        type=ItemType.weapon,
        slot_type="weapon",
    )
    async_session.add(it)
    await async_session.commit()
    await async_session.refresh(it)
    return it


@pytest.fixture
async def clean_queue(async_session):
    await async_session.execute(delete(BattleQueueEntry))
    await async_session.commit()


@pytest.mark.asyncio
async def test_equip_instance_blocked_when_hero_in_queue(
    async_session,
    clean_queue,
):
    user = await _user(async_session)
    hero = await _hero(async_session, user.id)
    item = await _weapon_item(async_session)
    inst = ItemInstance(
        owner_user_id=user.id,
        template_item_id=item.id,
        stack_qty=1,
        created_at=datetime.utcnow(),
    )
    async_session.add(inst)
    await async_session.commit()
    await async_session.refresh(inst)

    await InventoryGridService(async_session)._ensure_slots(user.id)
    slot_res = await async_session.execute(
        select(InventorySlot)
        .where(InventorySlot.user_id == user.id, InventorySlot.item_instance_id.is_(None))
        .order_by(InventorySlot.slot_index.asc())
        .limit(1)
    )
    slot = slot_res.scalars().first()
    slot.item_instance_id = inst.id
    await async_session.commit()

    async_session.add(BattleQueueEntry(hero_id=hero.id, player_id=user.id))
    await async_session.commit()

    svc = EquipmentService(async_session)
    with pytest.raises(HTTPException) as ei:
        await svc.equip_item_instance(
            hero_id=hero.id,
            user_id=user.id,
            item_instance_id=inst.id,
            slot=SlotType.weapon,
        )
    assert ei.value.status_code == 400
    assert "queue" in str(ei.value.detail).lower()


@pytest.mark.asyncio
async def test_unequip_blocked_when_hero_in_queue(
    async_session,
    clean_queue,
):
    user = await _user(async_session)
    hero = await _hero(async_session, user.id)
    item = await _weapon_item(async_session)
    inst = ItemInstance(
        owner_user_id=user.id,
        template_item_id=item.id,
        stack_qty=1,
        created_at=datetime.utcnow(),
    )
    async_session.add(inst)
    await async_session.commit()
    await async_session.refresh(inst)

    await InventoryGridService(async_session)._ensure_slots(user.id)
    slot_res = await async_session.execute(
        select(InventorySlot)
        .where(InventorySlot.user_id == user.id, InventorySlot.item_instance_id.is_(None))
        .order_by(InventorySlot.slot_index.asc())
        .limit(1)
    )
    slot = slot_res.scalars().first()
    slot.item_instance_id = inst.id
    await async_session.commit()

    svc = EquipmentService(async_session)
    await svc.equip_item_instance(
        hero_id=hero.id,
        user_id=user.id,
        item_instance_id=inst.id,
        slot=SlotType.weapon,
    )

    async_session.add(BattleQueueEntry(hero_id=hero.id, player_id=user.id))
    await async_session.commit()

    with pytest.raises(HTTPException) as ei:
        await svc.unequip_item_to_grid(hero_id=hero.id, user_id=user.id, slot=SlotType.weapon)
    assert ei.value.status_code == 400
    assert "queue" in str(ei.value.detail).lower()


@pytest.mark.asyncio
async def test_item_snapshot_lock_reason_matches_hero_queue(
    async_session,
    clean_queue,
):
    user = await _user(async_session)
    hero = await _hero(async_session, user.id)
    item = await _weapon_item(async_session)
    inst = ItemInstance(
        owner_user_id=user.id,
        template_item_id=item.id,
        stack_qty=1,
        created_at=datetime.utcnow(),
    )
    async_session.add(inst)
    await async_session.commit()
    await async_session.refresh(inst)

    await InventoryGridService(async_session)._ensure_slots(user.id)
    slot_res = await async_session.execute(
        select(InventorySlot)
        .where(InventorySlot.user_id == user.id, InventorySlot.item_instance_id.is_(None))
        .order_by(InventorySlot.slot_index.asc())
        .limit(1)
    )
    slot = slot_res.scalars().first()
    slot.item_instance_id = inst.id
    await async_session.commit()

    svc = EquipmentService(async_session)
    await svc.equip_item_instance(
        hero_id=hero.id,
        user_id=user.id,
        item_instance_id=inst.id,
        slot=SlotType.weapon,
    )

    async_session.add(BattleQueueEntry(hero_id=hero.id, player_id=user.id))
    await async_session.commit()

    snap = await fetch_item_operational_snapshot(async_session, int(inst.id))
    assert snap is not None
    reason = item_current_lock_reason(snap)
    assert reason is not None
    assert "queue" in reason.lower()


@pytest.mark.asyncio
async def test_delete_hero_strips_equipment_to_grid(
    async_session,
    clean_queue,
):
    user = await _user(async_session)
    hero = await _hero(async_session, user.id)
    item = await _weapon_item(async_session)
    inst = ItemInstance(
        owner_user_id=user.id,
        template_item_id=item.id,
        stack_qty=1,
        created_at=datetime.utcnow(),
    )
    async_session.add(inst)
    await async_session.commit()
    await async_session.refresh(inst)

    await InventoryGridService(async_session)._ensure_slots(user.id)
    slot_res = await async_session.execute(
        select(InventorySlot)
        .where(InventorySlot.user_id == user.id, InventorySlot.item_instance_id.is_(None))
        .order_by(InventorySlot.slot_index.asc())
        .limit(1)
    )
    slot = slot_res.scalars().first()
    slot.item_instance_id = inst.id
    await async_session.commit()

    svc = EquipmentService(async_session)
    await svc.equip_item_instance(
        hero_id=hero.id,
        user_id=user.id,
        item_instance_id=inst.id,
        slot=SlotType.weapon,
    )

    await HeroService(async_session).delete_hero(hero.id, user.id)

    eq = await svc.get_equipment(hero.id)
    assert list(eq) == []

    grid_res = await async_session.execute(
        select(InventorySlot).where(InventorySlot.user_id == user.id, InventorySlot.item_instance_id == inst.id)
    )
    assert grid_res.scalars().first() is not None
