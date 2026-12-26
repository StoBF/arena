import pytest
from datetime import datetime, timedelta
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, text, update
from app.database.models.craft import CraftRecipe, CraftedItem, CraftQueue, CraftRecipeResource
from app.database.models.models import Stash, Item, ItemType, SlotType, ItemInstance, InventorySlot
from app.database.models.resource import GameResource, ResourceCategory
from app.database.models.user import User
from app.services.craft import CraftService
from fastapi import HTTPException


_TEST_TEMPLATE_IDS = (1, 101, 201, 202, 203, 204)


@pytest.fixture(autouse=True)
async def canonical_craft_templates(async_session: AsyncSession, test_user):
    """Create real FK parents used by the historical numeric test fixtures."""
    for template_id in _TEST_TEMPLATE_IDS:
        if await async_session.get(Item, template_id) is None:
            async_session.add(Item(
                id=template_id,
                name=f"Test Material {template_id}",
                description="",
                type=ItemType.material,
                slot_type=SlotType.artifact.value,
            ))
        if await async_session.get(GameResource, template_id) is None:
            async_session.add(GameResource(
                id=template_id,
                code=f"test_resource_{template_id}",
                name=f"Test Resource {template_id}",
                category=ResourceCategory.basic,
            ))
    await async_session.commit()
    await async_session.execute(text(
        "SELECT setval(pg_get_serial_sequence('items', 'id'), "
        "GREATEST((SELECT COALESCE(MAX(id), 1) FROM items), 1), true)"
    ))
    existing_slots = set((await async_session.execute(
        select(InventorySlot.slot_index).where(InventorySlot.user_id == test_user.id)
    )).scalars().all())
    for slot_index in range(20):
        if slot_index not in existing_slots:
            async_session.add(InventorySlot(user_id=test_user.id, slot_index=slot_index))
    await async_session.commit()


async def _commit_setup(session: AsyncSession) -> None:
    # Historical tests omitted the now-required result template. Template 1 is
    # a real canonical parent created by the fixture above.
    recipes = (await session.execute(
        select(CraftRecipe).where(CraftRecipe.result_item_id.is_(None))
    )).scalars().all()
    for recipe in recipes:
        recipe.result_item_id = 1
    await session.commit()


async def _grid_stack(
    session: AsyncSession,
    *,
    user_id: int,
    template_id: int,
    quantity: int,
    slot_index: int = 0,
) -> ItemInstance:
    instance = ItemInstance(
        owner_user_id=user_id,
        template_item_id=template_id,
        stack_qty=quantity,
    )
    session.add(instance)
    await session.flush()
    slot = (await session.execute(
        select(InventorySlot).where(
            InventorySlot.user_id == user_id,
            InventorySlot.slot_index == slot_index,
        )
    )).scalars().first()
    if slot is None:
        slot = InventorySlot(user_id=user_id, slot_index=slot_index)
        session.add(slot)
    slot.item_instance_id = instance.id
    await session.flush()
    return instance

@pytest.mark.asyncio
async def test_can_craft_enough_resources(async_session: AsyncSession, test_user):
    recipe = CraftRecipe(name="Test Sword", item_type="weapon", grade=1, craft_time_sec=10)
    async_session.add(recipe)
    await async_session.flush()
    resource = CraftRecipeResource(recipe_id=recipe.id, resource_id=201, quantity=2, type="pve")
    async_session.add(resource)
    await async_session.flush()
    await _grid_stack(async_session, user_id=test_user.id, template_id=201, quantity=5)
    await _commit_setup(async_session)
    service = CraftService(async_session)
    can_craft = await service.can_craft(test_user.id, recipe)
    assert can_craft

@pytest.mark.asyncio
async def test_can_craft_not_enough_resources(async_session: AsyncSession, test_user):
    recipe = CraftRecipe(name="Test Shield", item_type="armor", grade=1, craft_time_sec=10)
    async_session.add(recipe)
    await async_session.flush()
    resource = CraftRecipeResource(recipe_id=recipe.id, resource_id=202, quantity=3, type="pvp")
    async_session.add(resource)
    await async_session.flush()
    await _grid_stack(async_session, user_id=test_user.id, template_id=202, quantity=2)
    await _commit_setup(async_session)
    service = CraftService(async_session)
    can_craft = await service.can_craft(test_user.id, recipe)
    assert not can_craft

@pytest.mark.asyncio
async def test_start_and_finish_craft(async_session: AsyncSession, test_user):
    # use string values for enums when creating Item to avoid sqlite binding issues
    item = Item(name="Potion", description="", type=ItemType.consumable.value, slot_type=SlotType.artifact.value, bonus_strength=0)
    async_session.add(item)
    await async_session.flush()
    recipe = CraftRecipe(name="Test Potion", item_type="consumable", grade=1, craft_time_sec=0, result_item_id=item.id)
    async_session.add(recipe)
    await async_session.flush()
    resource = CraftRecipeResource(recipe_id=recipe.id, resource_id=203, quantity=1, type="pve")
    async_session.add(resource)
    await async_session.flush()
    await _grid_stack(async_session, user_id=test_user.id, template_id=203, quantity=1)
    await _commit_setup(async_session)
    service = CraftService(async_session)
    user_id = int(test_user.id)
    expected_item_type = recipe.item_type
    queue = await service.start_craft(user_id, recipe.id)
    crafted = await service.finish_craft(test_user.id, queue.id)
    assert crafted.recipe_id == recipe.id
    assert crafted.result_item_id == item.id

@pytest.mark.asyncio
async def test_start_craft_not_enough_resources(async_session: AsyncSession, test_user):
    recipe = CraftRecipe(name="Test Fail", item_type="fail", grade=1, craft_time_sec=0)
    async_session.add(recipe)
    await async_session.flush()
    resource = CraftRecipeResource(recipe_id=recipe.id, resource_id=204, quantity=2, type="pvp")
    async_session.add(resource)
    await async_session.flush()
    await _grid_stack(async_session, user_id=test_user.id, template_id=204, quantity=1)
    await _commit_setup(async_session)
    service = CraftService(async_session)
    with pytest.raises(HTTPException) as exc:
        await service.start_craft(test_user.id, recipe.id)
    assert exc.value.status_code == 400
    assert exc.value.detail["code"] == "missing_resources"

@pytest.mark.asyncio
async def test_can_craft_pvp_pve(async_session: AsyncSession, test_user):
    recipe = CraftRecipe(name="Test PvP/PvE", item_type="weapon", grade=3, craft_time_sec=0)
    async_session.add(recipe)
    await async_session.flush()
    res1 = CraftRecipeResource(recipe_id=recipe.id, resource_id=1, quantity=2, type="pvp")
    res2 = CraftRecipeResource(recipe_id=recipe.id, resource_id=101, quantity=1, type="pve")
    async_session.add_all([res1, res2])
    await async_session.flush()
    await _grid_stack(async_session, user_id=test_user.id, template_id=1, quantity=2, slot_index=0)
    await _grid_stack(async_session, user_id=test_user.id, template_id=101, quantity=1, slot_index=1)
    await _commit_setup(async_session)
    service = CraftService(async_session)
    can_craft = await service.can_craft(test_user.id, recipe)
    assert can_craft

@pytest.mark.asyncio
async def test_epic_legendary_limit(async_session: AsyncSession, test_user):
    # create recipe first so we can reference it from the existing crafted item
    recipe = CraftRecipe(
        name="Epic",
        item_type="artifact",
        grade=4,
        craft_time_sec=0
    )
    async_session.add(recipe)
    await async_session.flush()

    today = datetime.utcnow()
    crafted = CraftedItem(
        user_id=test_user.id,
        item_type="artifact",
        grade=4,
        is_mutated=False,
        created_at=datetime(today.year, today.month, today.day),
        recipe_id=recipe.id,
    )
    async_session.add(crafted)
    await async_session.flush()

    await _commit_setup(async_session)
    service = CraftService(async_session)
    with pytest.raises(ValueError):
        await service.start_craft(test_user.id, recipe.id)

@pytest.mark.asyncio
async def test_disenchant_returns_resources(async_session: AsyncSession, test_user):
    # create recipe and craft item pointing to it
    recipe = CraftRecipe(
        item_type="weapon",
        grade=3,
        craft_time_sec=0
    )
    async_session.add(recipe)
    await async_session.flush()
    crafted = CraftedItem(user_id=test_user.id, item_type="weapon", grade=3, is_mutated=False, recipe_id=recipe.id)
    async_session.add(crafted)
    res1 = CraftRecipeResource(recipe_id=recipe.id, resource_id=1, quantity=4, type="pvp")
    res2 = CraftRecipeResource(recipe_id=recipe.id, resource_id=101, quantity=2, type="pve")
    async_session.add_all([res1, res2])
    await async_session.flush()
    await _commit_setup(async_session)
    service = CraftService(async_session)
    returned = await service.disenchant_item(test_user.id, crafted.id)
    # avoid triggering lazy-load in async context by iterating over saved list
    resources = [res1, res2]
    for res in resources:
        # ledger uses integer keys
        assert returned[res.resource_id] == int(res.quantity * 0.5)
    returned_instances = (await async_session.execute(
        select(ItemInstance).where(
            ItemInstance.owner_user_id == test_user.id,
            ItemInstance.template_item_id.in_([1, 101]),
        )
    )).scalars().all()
    assert {instance.template_item_id for instance in returned_instances} == {1, 101}

@pytest.mark.asyncio
async def test_mutation_chance(async_session: AsyncSession, test_user, monkeypatch):
    # Примусово підміняємо random.random, щоб перевірити мутацію
    recipe = CraftRecipe(
        name="Mutate",
        item_type="artifact",
        grade=3,
        craft_time_sec=0
    )
    async_session.add(recipe)
    await async_session.flush()
    monkeypatch.setattr("random.random", lambda: 0.0)  # 0.0 < 0.005 => мутація
    await _commit_setup(async_session)
    service = CraftService(async_session)
    queue = await service.start_craft(test_user.id, recipe.id)
    crafted = await service.finish_craft(test_user.id, queue.id)
    assert crafted.is_mutated 

@pytest.mark.asyncio
async def test_craft_not_enough_pvp(async_session: AsyncSession, test_user):
    recipe = CraftRecipe(
        name="No PvP",
        item_type="weapon",
        grade=2,
        craft_time_sec=0
    )
    async_session.add(recipe)
    await async_session.flush()
    # require more resources than stash contains
    resource = CraftRecipeResource(recipe_id=recipe.id, resource_id=1, quantity=5, type="pvp")
    async_session.add(resource)
    await async_session.flush()
    await _grid_stack(async_session, user_id=test_user.id, template_id=1, quantity=2)
    await _commit_setup(async_session)
    service = CraftService(async_session)
    can_craft = await service.can_craft(test_user.id, recipe)
    assert not can_craft
    await async_session.commit()
    with pytest.raises(HTTPException) as exc:
        await service.start_craft(test_user.id, recipe.id)
    assert exc.value.detail["code"] == "missing_resources"

@pytest.mark.asyncio
async def test_craft_not_enough_pve(async_session: AsyncSession, test_user):
    recipe = CraftRecipe(
        name="No PvE",
        item_type="artifact",
        grade=2,
        craft_time_sec=0
    )
    async_session.add(recipe)
    await async_session.flush()
    # require more resources than present
    resource = CraftRecipeResource(recipe_id=recipe.id, resource_id=101, quantity=3, type="pve")
    async_session.add(resource)
    await async_session.flush()
    await _grid_stack(async_session, user_id=test_user.id, template_id=101, quantity=1)
    await _commit_setup(async_session)
    service = CraftService(async_session)
    can_craft = await service.can_craft(test_user.id, recipe)
    assert not can_craft
    await async_session.commit()
    with pytest.raises(HTTPException) as exc:
        await service.start_craft(test_user.id, recipe.id)
    assert exc.value.detail["code"] == "missing_resources"

@pytest.mark.asyncio
async def test_craft_timer(async_session: AsyncSession, test_user, monkeypatch):
    recipe = CraftRecipe(
        name="Timer",
        item_type="artifact",
        grade=2,
        craft_time_sec=100
    )
    async_session.add(recipe)
    await async_session.flush()
    await _commit_setup(async_session)
    service = CraftService(async_session)
    user_id = int(test_user.id)
    expected_item_type = recipe.item_type
    queue = await service.start_craft(user_id, recipe.id)
    queue_id = int(queue.id)
    assert (queue.ready_at - datetime.utcnow()).total_seconds() > 90
    with pytest.raises(ValueError):
        await service.finish_craft(user_id, queue_id)
    # Підміняємо ready_at щоб завершити
    await async_session.execute(
        update(CraftQueue).where(CraftQueue.id == queue_id).values(
            ready_at=datetime.utcnow() - timedelta(seconds=1)
        )
    )
    await async_session.commit()
    crafted = await service.finish_craft(user_id, queue_id)
    assert crafted.item_type == expected_item_type

@pytest.mark.asyncio
async def test_disenchant_not_found(async_session: AsyncSession, test_user):
    await async_session.commit()
    service = CraftService(async_session)
    with pytest.raises(ValueError):
        await service.disenchant_item(test_user.id, 9999)

@pytest.mark.asyncio
async def test_disenchant_not_owner(async_session: AsyncSession, test_user):
    # create dummy recipe to satisfy non-null constraint
    recipe = CraftRecipe(item_type="artifact", grade=2, craft_time_sec=0)
    async_session.add(recipe)
    await async_session.flush()
    other = User(username="craft_other", email="craft_other@example.com")
    async_session.add(other)
    await async_session.flush()
    crafted = CraftedItem(user_id=other.id, item_type="artifact", grade=2, is_mutated=False, recipe_id=recipe.id)
    async_session.add(crafted)
    await async_session.flush()
    await async_session.commit()
    service = CraftService(async_session)
    with pytest.raises(ValueError):
        await service.disenchant_item(test_user.id, crafted.id)

@pytest.mark.asyncio
async def test_craft_zero_resources(async_session: AsyncSession, test_user):
    recipe = CraftRecipe(
        name="Zero",
        item_type="artifact",
        grade=2,
        craft_time_sec=0
    )
    async_session.add(recipe)
    await async_session.flush()
    await _commit_setup(async_session)
    service = CraftService(async_session)
    queue = await service.start_craft(test_user.id, recipe.id)
    crafted = await service.finish_craft(test_user.id, queue.id)
    assert crafted.item_type == recipe.item_type

@pytest.mark.asyncio
async def test_craft_invalid_recipe(async_session: AsyncSession, test_user):
    await async_session.commit()
    service = CraftService(async_session)
    with pytest.raises(ValueError):
        await service.start_craft(test_user.id, 9999)

@pytest.mark.asyncio
async def test_multiple_craft_queues(async_session: AsyncSession, test_user):
    recipe = CraftRecipe(
        name="Multi",
        item_type="artifact",
        grade=2,
        craft_time_sec=0
    )
    async_session.add(recipe)
    await async_session.flush()
    await _commit_setup(async_session)
    service = CraftService(async_session)
    q1 = await service.start_craft(test_user.id, recipe.id)
    q2 = await service.start_craft(test_user.id, recipe.id)
    assert q1.id != q2.id
    c1 = await service.finish_craft(test_user.id, q1.id)
    await async_session.commit()
    c2 = await service.finish_craft(test_user.id, q2.id)
    assert c1.item_type == c2.item_type

@pytest.mark.asyncio
async def test_ready_at_field(async_session: AsyncSession, test_user):
    recipe = CraftRecipe(
        name="ReadyAt",
        item_type="artifact",
        grade=2,
        craft_time_sec=123
    )
    async_session.add(recipe)
    await async_session.flush()
    await _commit_setup(async_session)
    service = CraftService(async_session)
    queue = await service.start_craft(test_user.id, recipe.id)
    assert isinstance(queue.ready_at, datetime)

@pytest.mark.asyncio
async def test_disenchant_removes_item(async_session: AsyncSession, test_user):
    # create recipe first to satisfy non-null constraint
    recipe = CraftRecipe(item_type="artifact", grade=2, craft_time_sec=0)
    async_session.add(recipe)
    await async_session.flush()
    crafted = CraftedItem(user_id=test_user.id, item_type="artifact", grade=2, is_mutated=False, recipe_id=recipe.id)
    async_session.add(crafted)
    await async_session.flush()
    await _commit_setup(async_session)
    service = CraftService(async_session)
    await service.disenchant_item(test_user.id, crafted.id)
    # Перевіряємо, що предмет видалено
    c = await async_session.get(CraftedItem, crafted.id)
    assert c is None 
