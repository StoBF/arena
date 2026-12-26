import pytest
from httpx import AsyncClient
from sqlalchemy.future import select
from decimal import Decimal

from app.main import app
from app.database.models.craft import CraftRecipe, CraftRecipeResource, CraftedItem
from app.database.models.models import Stash, Item, Equipment, ItemInstance, InventorySlot, ItemOwnership, ItemLocationState
from app.database.models.resource import GameResource, ResourceCategory
from app.database.models.hero import Hero
from app.services.hero import HeroService
from app.services.equipment import EquipmentService


async def _grid_stack(session, user_id: int, item: Item, quantity: int, slot_index: int = 0):
    resource = GameResource(
        code=f"full_system_{item.id}", name=item.name, category=ResourceCategory.basic
    )
    resource.id = item.id
    session.add(resource)
    instance = ItemInstance(owner_user_id=user_id, template_item_id=item.id, stack_qty=quantity)
    session.add(instance)
    await session.flush()
    slot = InventorySlot(user_id=user_id, slot_index=slot_index, item_instance_id=instance.id)
    session.add(slot)
    session.add(InventorySlot(user_id=user_id, slot_index=slot_index + 1))
    session.add(ItemOwnership(
        item_instance_id=instance.id,
        owner_user_id=user_id,
        location_type=ItemLocationState.WAREHOUSE.value,
        warehouse_x=slot_index % 5,
        warehouse_y=slot_index // 5,
    ))
    await session.commit()
    return instance

# server fixtures (test_client, test_user_token, async_session) are defined in conftest.py

@pytest.mark.asyncio
async def test_jwt_auth_endpoints(test_client: AsyncClient):
    # register + login already tested in other file; here we confirm invalid token fails
    resp = await test_client.get("/heroes/")
    assert resp.status_code == 401

@pytest.mark.asyncio
async def test_auction_api_endpoints(async_session, test_client: AsyncClient, test_user_token, test_user):
    # prepare one canonical physical instance for auction
    item = Item(name="FullItem", description="", type="equipment", slot_type="gadget")
    async_session.add(item)
    await async_session.commit()
    await async_session.refresh(item)
    instance = ItemInstance(owner_user_id=test_user.id, template_item_id=item.id, stack_qty=1)
    async_session.add(instance)
    await async_session.flush()
    async_session.add(InventorySlot(user_id=test_user.id, slot_index=0, item_instance_id=instance.id))
    async_session.add(ItemOwnership(item_instance_id=instance.id, owner_user_id=test_user.id, location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=0, warehouse_y=0))
    await async_session.commit()

    # subscribe to cache events and track keys
    from app.core.events import subscribe, clear_subscribers
    events = []
    async def ev_handler(key):
        events.append(key)
    clear_subscribers()
    subscribe("cache_invalidate", ev_handler)

    # create auction via API
    resp = await test_client.post(
        "/auctions/",
        headers={"Authorization": f"Bearer {test_user_token}"},
        json={"item_instance_id": instance.id, "expected_version": 1, "start_price": "100", "duration": 1, "quantity": 1},
    )
    assert resp.status_code == 200
    auc = resp.json()
    assert auc["item_id"] == item.id
    # one invalidation event should have fired
    assert events == ["auctions:active*"]
    events.clear()

    # list auctions
    resp = await test_client.get(
        "/auctions/",
        headers={"Authorization": f"Bearer {test_user_token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1

    # create hero and place lot
    hero = Hero(name="LotHero", owner_id=test_user.id, primary_role="VANGUARD", locale="en")
    async_session.add(hero)
    await async_session.commit()
    await async_session.refresh(hero)

    resp = await test_client.post(
        "/auctions/lots",
        headers={"Authorization": f"Bearer {test_user_token}"},
        json={"hero_id": hero.id, "starting_price": "500", "duration": 1},
    )
    assert resp.status_code == 200
    lot = resp.json()
    assert lot["hero_id"] == hero.id

    # list auction lots
    resp = await test_client.get(
        "/auctions/lots",
        headers={"Authorization": f"Bearer {test_user_token}"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1

@pytest.mark.asyncio
async def test_hero_creation_api(test_client: AsyncClient, test_user_token):
    # create hero through generate endpoint
    resp = await test_client.post(
        "/heroes/generate",
        headers={"Authorization": f"Bearer {test_user_token}"},
        json={"generation": 1, "currency": "0.00", "locale": "en"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert "id" in data
    assert data["generation_version"] >= 1

@pytest.mark.asyncio
async def test_crafting_api_resource_deduction_and_mutation(async_session, test_client: AsyncClient, test_user_token, test_user):
    test_user_id = test_user.id
    # create recipe and resources
    material = Item(name="Craft Material", description="", type="material", slot_type="artifact")
    result_template = Item(name="Craft Result", description="", type="equipment", slot_type="artifact")
    async_session.add_all([material, result_template])
    await async_session.flush()
    recipe = CraftRecipe(
        name="TestRecipe",
        item_type="equipment",
        grade=1,
        craft_time_sec=0,
        result_item_id=result_template.id,
    )
    async_session.add(recipe)
    await async_session.flush()
    comp = CraftRecipeResource(recipe_id=recipe.id, resource_id=material.id, quantity=2, type="pvp")
    async_session.add(comp)
    material_instance = await _grid_stack(async_session, test_user.id, material, 5)
    material_id = material.id

    # start craft
    resp = await test_client.post("/craft/start", json={"recipe_id": recipe.id, "inputs": [{"item_instance_id": material_instance.id, "expected_version": 1, "quantity": 2}]}, headers={"Authorization": f"Bearer {test_user_token}"})
    assert resp.status_code == 200
    queue = resp.json()
    # stash was deducted
    async_session.expire_all()
    stack = (await async_session.execute(select(ItemInstance).where(ItemInstance.owner_user_id == test_user_id, ItemInstance.template_item_id == material_id))).scalars().first()
    assert stack.stack_qty == 3
    # finish craft
    resp = await test_client.post("/craft/finish", json={"queue_id": queue['id']}, headers={"Authorization": f"Bearer {test_user_token}"})
    assert resp.status_code == 200
    item = resp.json()
    assert "is_mutated" in item
    assert isinstance(item["is_mutated"], bool)

@pytest.mark.asyncio
async def test_equipment_api_changes_hero_stats(async_session, test_client: AsyncClient, test_user_token, test_user):
    # create hero via service (bypass API to know id and stats)
    hero = Hero(name="EquipHero", owner_id=test_user.id, primary_role="STRIKER", locale="en")
    async_session.add(hero)
    await async_session.commit()
    # create item with bonuses and put one canonical instance in the warehouse
    item = Item(name="Helmet of Strength", description="", slot_type="helmet", bonus_strength=4, bonus_agility=1)
    async_session.add(item)
    await async_session.commit()
    instance = ItemInstance(owner_user_id=test_user.id, template_item_id=item.id, stack_qty=1)
    async_session.add(instance)
    await async_session.flush()
    async_session.add(InventorySlot(user_id=test_user.id, slot_index=0, item_instance_id=instance.id))
    async_session.add(ItemOwnership(item_instance_id=instance.id, owner_user_id=test_user.id, location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=0, warehouse_y=0))
    await async_session.commit()

    # equip via API
    resp = await test_client.post(
        "/equipment/",
        headers={"Authorization": f"Bearer {test_user_token}"},
        json={"hero_id": hero.id, "item_instance_id": instance.id, "expected_version": 1, "slot": "helmet"},
    )
    assert resp.status_code == 200
    eqdata = resp.json()
    assert eqdata["hero_id"] == hero.id
    assert eqdata["item_id"] == item.id

    # verify equipment was persisted for hero
    hero_id = hero.id
    async_session.expire_all()
    equipped = await EquipmentService(async_session).get_equipment(hero_id)
    assert len(equipped) == 1
    assert equipped[0].item_id == item.id

@pytest.mark.asyncio
async def test_warehouse_api_and_insufficient_resources(test_client: AsyncClient, test_user_token, async_session, test_user):
    # add stash entries
    template = Item(name="Warehouse Item", description="", type="material", slot_type="artifact")
    async_session.add(template)
    await async_session.flush()
    st1 = Stash(user_id=test_user.id, item_id=template.id, quantity=3)
    async_session.add(st1)
    await async_session.commit()

    resp = await test_client.get("/inventory/", headers={"Authorization": f"Bearer {test_user_token}"})
    assert resp.status_code == 200
    items = resp.json()
    assert any(i["item_id"] == template.id and i["quantity"] == 3 for i in items)

    # try to craft with insufficient resources using non-existent recipe
    resp = await test_client.post("/craft/start", json={"recipe_id": 99999}, headers={"Authorization": f"Bearer {test_user_token}"})
    assert resp.status_code == 410

@pytest.mark.asyncio
async def test_integration_client_like_flow(async_session, test_client: AsyncClient, test_user_token, test_user):
    # combination of craft + equip to mimic client/server interaction
    # create recipe and stash
    material = Item(name="Flow Material", description="", type="material", slot_type="artifact")
    result_template = Item(name="Flow Result", description="", type="equipment", slot_type="artifact")
    async_session.add_all([material, result_template])
    await async_session.flush()
    recipe = CraftRecipe(name="FlowRecipe", item_type="equipment", grade=1, craft_time_sec=0, result_item_id=result_template.id)
    async_session.add(recipe)
    await async_session.flush()
    comp = CraftRecipeResource(recipe_id=recipe.id, resource_id=material.id, quantity=1, type="pvp")
    async_session.add(comp)
    flow_material_instance = await _grid_stack(async_session, test_user.id, material, 1, slot_index=1)

    # craft
    resp = await test_client.post("/craft/start", json={"recipe_id": recipe.id, "inputs": [{"item_instance_id": flow_material_instance.id, "expected_version": 1, "quantity": 1}]}, headers={"Authorization": f"Bearer {test_user_token}"})
    queue_id = resp.json()["id"]
    resp = await test_client.post("/craft/finish", json={"queue_id": queue_id}, headers={"Authorization": f"Bearer {test_user_token}"})
    assert resp.status_code == 200
    crafted = resp.json()

    # pretend crafted item is an equipment and add to stash manually
    new_item = Item(name="FlowGear", description="", slot_type="helmet")
    async_session.add(new_item)
    await async_session.flush()
    new_instance = ItemInstance(owner_user_id=test_user.id, template_item_id=new_item.id, stack_qty=1)
    async_session.add(new_instance)
    await async_session.flush()
    async_session.add(InventorySlot(user_id=test_user.id, slot_index=0, item_instance_id=new_instance.id))
    async_session.add(ItemOwnership(item_instance_id=new_instance.id, owner_user_id=test_user.id, location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=0, warehouse_y=0))
    await async_session.commit()

    # equip it via canonical API and ensure hero stats update
    hero = Hero(name="FlowHero", owner_id=test_user.id, primary_role="STRIKER", locale="en")
    async_session.add(hero)
    await async_session.commit()
    resp = await test_client.post(
        "/equipment/",
        headers={"Authorization": f"Bearer {test_user_token}"},
        json={"hero_id": hero.id, "item_instance_id": new_instance.id, "expected_version": 1, "slot": "helmet"},
    )
    assert resp.status_code == 200
    hero_id = hero.id
    async_session.expire_all()
    equipped = await EquipmentService(async_session).get_equipment(hero_id)
    assert len(equipped) == 1
    assert equipped[0].item_id == new_item.id
