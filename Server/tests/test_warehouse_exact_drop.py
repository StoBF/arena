"""Public ownership command regressions; requires guarded disposable PostgreSQL."""
import asyncio
from datetime import datetime
import pytest
from sqlalchemy import select

from app.database.models.models import InventorySlot
from app.database.session import AsyncSessionLocal
from app.services.item_ownership import ItemOwnershipService
from app.services.item_ownership import ItemOwnershipError
from tests.test_equipment_physical_integrity import setup, equip, headers, ownership


@pytest.mark.asyncio
async def test_exact_cell_unequip_and_rejections(async_session, test_client):
    user, hero, _template, instance = await setup(async_session)
    response = await equip(test_client, user, hero, instance)
    assert response.status_code == 200, response.text
    async with AsyncSessionLocal() as observer:
        version = (await ownership(observer, instance)).version
    # The selected position is deliberately not the first empty cell.
    response = await test_client.post('/equipment/unequip', headers=headers(user), json={
        'item_instance_id': instance, 'expected_version': version,
        'warehouse_x': 3, 'warehouse_y': 4,
    })
    assert response.status_code == 200, response.text
    async with AsyncSessionLocal() as observer:
        row = await ownership(observer, instance)
        assert (row.warehouse_x, row.warehouse_y) == (3, 4)
        assert (await observer.execute(select(InventorySlot.slot_index).where(InventorySlot.item_instance_id == instance))).scalar_one() == 23
    # Old optimistic version cannot move the physical item again.
    retry = await test_client.post('/equipment/unequip', headers=headers(user), json={
        'item_instance_id': instance, 'expected_version': version,
        'warehouse_x': 1, 'warehouse_y': 1,
    })
    assert retry.status_code == 409


@pytest.mark.asyncio
async def test_occupied_partial_and_first_free(async_session, test_client):
    user, hero, template, first = await setup(async_session)
    second = await ItemOwnershipService(async_session).create_reward_item(user, template, provenance={"test": "occupied-cell"})
    await async_session.commit()
    result = await equip(test_client, user, hero, first)
    assert result.status_code == 200, result.text
    async with AsyncSessionLocal() as observer:
        version = (await ownership(observer, first)).version
        other = await ownership(observer, second.item_instance_id)
        x, y = other.warehouse_x, other.warehouse_y
    body = {'item_instance_id': first, 'expected_version': version}
    partial = await test_client.post('/equipment/unequip', headers=headers(user), json={**body, 'warehouse_x': 2})
    assert partial.status_code == 422
    occupied = await test_client.post('/equipment/unequip', headers=headers(user), json={**body, 'warehouse_x': x, 'warehouse_y': y})
    assert occupied.status_code == 409 and occupied.json()['detail']['code'] == 'WAREHOUSE_CELL_OCCUPIED'
    async with AsyncSessionLocal() as observer:
        assert (await ownership(observer, first)).location_type == 'EQUIPPED'
        assert (await ownership(observer, second.item_instance_id)).location_type == 'WAREHOUSE'
    generic = await test_client.post('/equipment/unequip', headers=headers(user), json=body)
    assert generic.status_code == 200, generic.text
    async with AsyncSessionLocal() as observer:
        row = await ownership(observer, first)
        assert (row.warehouse_x, row.warehouse_y) == (0, 0)


@pytest.mark.asyncio
async def test_craft_reservation_races_move_with_one_winner(async_session):
    from app.database.models.craft import CraftQueue, CraftRecipe
    user, _hero, _template, instance = await setup(async_session)
    recipe = CraftRecipe(name='Warehouse race fixture', item_type='equipment')
    async_session.add(recipe)
    await async_session.flush()
    job = CraftQueue(user_id=user, recipe_id=recipe.id, ready_at=datetime.utcnow())
    async_session.add(job)
    await async_session.flush()
    job_id = job.id
    version = (await ownership(async_session, instance)).version
    await async_session.commit()

    async def perform(kind):
        async with AsyncSessionLocal() as session:
            try:
                service = ItemOwnershipService(session)
                if kind == 'craft':
                    await service.reserve_for_crafting(user, instance, job_id, expected_version=version)
                else:
                    await service.move_warehouse_item(user, instance, x=3, y=4, expected_version=version)
                return kind, 'ok'
            except ItemOwnershipError as exc:
                return kind, exc.code

    outcomes = await asyncio.gather(perform('craft'), perform('move'))
    assert sum(result == 'ok' for _, result in outcomes) == 1
    assert any(result == 'STALE_ITEM_VERSION' for _, result in outcomes)
    async with AsyncSessionLocal() as observer:
        row = await ownership(observer, instance)
        cells = (await observer.execute(select(InventorySlot.slot_index).where(InventorySlot.item_instance_id == instance))).scalars().all()
        assert (row.location_type, cells) in [('WAREHOUSE', [23]), ('CRAFT_RESERVED', [])]
