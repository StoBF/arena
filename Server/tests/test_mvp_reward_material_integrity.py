"""Real-PG guards for the existing physical Alloy reward material.

UNIT-only copies of the existing material/token/recipe semantics. No content
installation, aggregate resource grant, outcome fabrication or craft expansion.
Reward settlement's business-identity tests live with its settlement service;
create_reward_item itself deliberately creates one instance per invocation.
"""
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.database.models.battle_room import PlayerResourceInventory
from app.database.models.craft import CraftOutput, CraftRecipe, CraftRecipeResource
from app.database.models.models import Equipment, InventorySlot, Item, ItemInstance, ItemOwnership
from app.database.models.resource import GameResource, ResourceCategory
from app.database.session import AsyncSessionLocal
from app.services.crafting_completion import CanonicalCraftingService
from app.services.equipment import EquipmentService
from app.services.item_ownership import ItemOwnershipError, ItemOwnershipService
from tests.test_combat_v2_phase1 import _hero_with_stats, _user
from tests.test_equipment_physical_integrity import headers


async def _existing_content_copy(session):
    suffix = uuid4().hex
    user = await _user(session, "mvp03_material")
    hero = await _hero_with_stats(session, owner_id=user.id, name="Material integrity hero")
    # Same supported semantics as existing Item2, Item3 and Recipe1. IDs are
    # intentionally local to this isolated fixture, never demo catalogue IDs.
    material = Item(name="DEMO // Alloy unit_" + suffix, description="Explicit demonstration starting material",
                    type="material", slot_type="artifact")
    token = Item(name="DEMO // Resonance token unit_" + suffix, description="Authoritative output of the explicit demo recipe",
                 type="artifact", slot_type="artifact", bonus_luck=1)
    session.add_all([material, token])
    await session.flush()
    # Some retained craft fixtures allocate explicit resource IDs. Avoid their
    # sequence assumption without interpreting resource_id as a physical ID.
    resource_id = int(await session.scalar(select(func.coalesce(func.max(GameResource.id), 0)))) + 1
    resource = GameResource(id=resource_id, code="mvp03_alloy_" + suffix, name="DEMO // Alloy", category=ResourceCategory.basic)
    session.add(resource)
    await session.flush()
    recipe = CraftRecipe(name="DEMO // Token fabrication unit_" + suffix, item_type="artifact", grade=1,
                         craft_time_sec=2, result_item_id=token.id, drop_chance=0)
    session.add(recipe)
    await session.flush()
    session.add(CraftRecipeResource(recipe_id=recipe.id, resource_id=resource.id,
        item_template_id=material.id, quantity=2, type="physical"))
    result = dict(user=user.id, hero=hero.id, material=material.id, token=token.id,
                  recipe=recipe.id, reference="mvp03-material-unit:" + suffix)
    await session.commit()
    return result


async def _locations(instance_ids):
    async with AsyncSessionLocal() as session:
        result = {}
        for instance_id in instance_ids:
            row = await session.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id == instance_id))
            result[instance_id] = dict(
                owner=row.owner_user_id, location=row.location_type, version=row.version,
                hero=row.hero_id, slot=row.equipment_slot, x=row.warehouse_x, y=row.warehouse_y,
                grid=list((await session.scalars(select(InventorySlot.slot_index).where(InventorySlot.item_instance_id == instance_id))).all()),
                equipment=list((await session.execute(select(Equipment.hero_id, Equipment.slot).where(Equipment.item_instance_id == instance_id))).tuples().all()),
            )
        return result


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["public", "canonical"])
async def test_reward_material_cannot_be_equipped_as_legacy_artifact_slot(async_session, test_client, path):
    content = await _existing_content_copy(async_session)
    service = ItemOwnershipService(async_session)
    material = await service.create_reward_item(content["user"], content["material"], quantity=1,
        provenance={"test": content["reference"]})
    material_id = material.item_instance_id
    ids = [material_id]
    if path == "public":
        artifact = await service.create_reward_item(content["user"], content["token"], quantity=1)
        ids.append(artifact.item_instance_id)
        await async_session.commit()
        await EquipmentService(async_session).equip_item_instance(content["hero"], content["user"], artifact.item_instance_id, "artifact", 1)
    await async_session.commit()
    before = await _locations(ids)
    if path == "public":
        response = await test_client.post("/equipment/", headers=headers(content["user"]), json=dict(
            hero_id=content["hero"], item_instance_id=material_id, expected_version=1, slot="artifact"))
        assert response.status_code == 422, response.text
        assert response.json()["detail"]["code"] == "ITEM_TYPE_NOT_EQUIPPABLE"
    else:
        async with AsyncSessionLocal() as mutation:
            async with mutation.begin():
                with pytest.raises(ItemOwnershipError) as error:
                    await ItemOwnershipService(mutation).equip_item(content["user"], material_id, content["hero"], "artifact", expected_version=1)
                assert error.value.status_code == 422 and error.value.code == "ITEM_TYPE_NOT_EQUIPPABLE"
    assert await _locations(ids) == before


@pytest.mark.asyncio
async def test_existing_material_recipe_and_canonical_overflow_recovery_preserve_one_instance(async_session, test_client):
    content = await _existing_content_copy(async_session)
    user_id, template_id = content["user"], content["material"]
    filler = []
    for index in range(100):
        created = await ItemOwnershipService(async_session).create_reward_item(user_id, template_id,
            quantity=1, provenance={"fixture_cell": index})
        filler.append(created.item_instance_id)
    await async_session.commit()
    # A caller rollback must discard the physical effect. The retried caller
    # transaction below creates the sole committed overflow instance.
    async with AsyncSessionLocal() as mutation:
        await ItemOwnershipService(mutation).create_reward_item(user_id, template_id, quantity=1,
            provenance={"test": content["reference"]})
        await mutation.rollback()
    async with AsyncSessionLocal() as mutation, mutation.begin():
        reward = await ItemOwnershipService(mutation).create_reward_item(user_id, template_id, quantity=1,
            provenance={"test": content["reference"]})
        reward_id = reward.item_instance_id
    overflow = (await _locations([reward_id]))[reward_id]
    assert overflow["location"] == "WAREHOUSE" and overflow["x"] is None and overflow["y"] is None
    assert overflow["grid"] == [] and overflow["equipment"] == [] and overflow["version"] == 1
    for _ in range(2):
        response = await test_client.get("/inventory/overflow", headers=headers(user_id))
        assert response.status_code == 200
        assert len(response.json()) == 1
        entry = response.json()[0]
        assert {key: entry[key] for key in ("item_instance_id", "template_item_id", "stack_qty", "version")} == dict(item_instance_id=reward_id, template_item_id=template_id, stack_qty=1, version=1)

    # Existing Recipe1 semantics free two legitimate physical input cells.
    # Aggregate PlayerResourceInventory is neither read nor deducted by craft.
    service = CanonicalCraftingService(async_session)
    queue = await service.start(user_id, content["recipe"], [dict(item_instance_id=value, expected_version=1, quantity=1) for value in filler[:2]],
        operation_key=content["reference"] + ":craft")
    queue_id, ready_at = queue.id, queue.completes_at
    assert queue.recipe_snapshot["resources"][0]["item_template_id"] == template_id
    assert queue.recipe_snapshot["resources"][0]["quantity"] == 2
    await async_session.commit()
    move = dict(item_instance_id=reward_id, expected_version=1, warehouse_x=0, warehouse_y=0)
    response = await test_client.post("/inventory/move", headers=headers(user_id), json=move)
    assert response.status_code == 200, response.text
    placed = (await _locations([reward_id]))[reward_id]
    assert placed["location"] == "WAREHOUSE" and (placed["x"], placed["y"]) == (0, 0)
    assert placed["version"] == 2 and placed["grid"] == [0] and placed["equipment"] == []
    repeated = await test_client.post("/inventory/move", headers=headers(user_id), json=move)
    assert repeated.status_code == 409
    assert repeated.json()["detail"]["code"] == "STALE_ITEM_VERSION"
    assert await _locations([reward_id]) == {reward_id: placed}
    response = await test_client.get("/inventory/overflow", headers=headers(user_id))
    assert response.status_code == 200 and response.json() == []

    output = await service.complete(user_id, queue_id, now=ready_at + timedelta(seconds=1))
    output_id = output.id
    await async_session.commit()
    again = await service.complete(user_id, queue_id, now=ready_at + timedelta(seconds=2))
    assert again.id == output_id
    await async_session.commit()
    async with AsyncSessionLocal() as observer:
        outputs = (await observer.scalars(select(CraftOutput).where(CraftOutput.craft_job_id == queue_id))).all()
        assert len(outputs) == 1 and outputs[0].template_item_id == content["token"] and outputs[0].quantity == 1
        assert all(row["location"] == "CONSUMED" for row in (await _locations(filler[:2])).values())
        assert (await observer.get(ItemInstance, reward_id)).stack_qty == 1
        assert await observer.scalar(select(func.count()).select_from(ItemInstance).where(ItemInstance.owner_user_id == user_id)) == 102
        assert await observer.scalar(select(func.count()).select_from(ItemOwnership).where(ItemOwnership.provenance_snapshot["test"].as_string() == content["reference"])) == 1
        assert await observer.scalar(select(func.count()).select_from(PlayerResourceInventory).where(PlayerResourceInventory.user_id == user_id)) == 0
    assert await _locations([reward_id]) == {reward_id: placed}


@pytest.mark.asyncio
async def test_overflow_response_metadata_is_authenticated_owned_and_read_only(async_session, test_client):
    content = await _existing_content_copy(async_session)
    other = await _user(async_session, "mvp03_other_material")
    other_id = other.id
    for index in range(100):
        await ItemOwnershipService(async_session).create_reward_item(content["user"], content["material"], quantity=1)
    reward = await ItemOwnershipService(async_session).create_reward_item(content["user"], content["material"], quantity=1,
        provenance={"test": content["reference"] + ":metadata"})
    instance_id = reward.item_instance_id
    await async_session.commit()
    before = await _locations([instance_id])
    anonymous = await test_client.get("/inventory/overflow")
    assert anonymous.status_code in (401, 403)
    foreign = await test_client.get("/inventory/overflow", headers=headers(other_id))
    assert foreign.status_code == 200 and foreign.json() == []
    for _ in range(2):
        response = await test_client.get("/inventory/overflow", headers=headers(content["user"]))
        assert response.status_code == 200 and len(response.json()) == 1
        row = response.json()[0]
        assert row["item_instance_id"] == instance_id and row["template_item_id"] == content["material"]
        assert row["stack_qty"] == 1 and row["version"] == 1
        assert row["template"]["id"] == content["material"] and row["template"]["name"].startswith("DEMO // Alloy unit_")
        assert row["template"]["type"] == "material" and row["template"]["slot_type"] == "artifact"
    assert await _locations([instance_id]) == before
