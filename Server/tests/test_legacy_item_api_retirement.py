"""Contract gate for retiring legacy physical-item mutation payloads."""

import ast
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from app.database.models.models import Item, ItemInstance, ItemOwnership, ItemLocationState, InventorySlot
from app.database.models.hero import Hero
from app.services.item_ownership import ItemOwnershipService, ItemOwnershipError

from app.main import app


def _detail(response):
    body = response.json()
    return body.get("detail", body)


@pytest.mark.asyncio
async def test_slot_only_inventory_move_is_retired(test_client: AsyncClient, test_user_token):
    response = await test_client.post(
        "/inventory/move",
        json={"from_slot": 0, "to_slot": 1},
        headers={"Authorization": f"Bearer {test_user_token}"},
    )
    assert response.status_code == 410
    assert _detail(response)["code"] == "LEGACY_SLOT_MOVE_RETIRED"


@pytest.mark.asyncio
async def test_template_equipment_is_retired(test_client: AsyncClient, test_user_token):
    response = await test_client.post(
        "/equipment/",
        json={"hero_id": 1, "item_id": 1, "slot": "helmet"},
        headers={"Authorization": f"Bearer {test_user_token}"},
    )
    assert response.status_code == 410
    assert _detail(response)["code"] == "LEGACY_ITEM_ID_EQUIP_RETIRED"


@pytest.mark.asyncio
async def test_projection_and_slot_unequip_are_retired(test_client: AsyncClient, test_user_token):
    headers = {"Authorization": f"Bearer {test_user_token}"}
    projection = await test_client.delete("/equipment/1", headers=headers)
    assert projection.status_code == 410
    assert _detail(projection)["code"] == "LEGACY_EQUIPMENT_ID_UNEQUIP_RETIRED"

    by_slot = await test_client.post(
        "/equipment/unequip",
        json={"hero_id": 1, "slot": "helmet"},
        headers=headers,
    )
    assert by_slot.status_code == 410
    assert _detail(by_slot)["code"] == "LEGACY_EQUIPMENT_SLOT_UNEQUIP_RETIRED"


@pytest.mark.asyncio
async def test_aggregate_auction_and_craft_mutations_are_retired(test_client: AsyncClient, test_user_token):
    headers = {"Authorization": f"Bearer {test_user_token}"}
    auction = await test_client.post(
        "/auctions/",
        json={"item_id": 1, "start_price": "1", "duration": 1, "quantity": 1},
        headers=headers,
    )
    assert auction.status_code == 410
    assert _detail(auction)["code"] == "LEGACY_AUCTION_ITEM_ID_RETIRED"

    craft = await test_client.post(
        "/craft/start",
        json={"recipe_id": 1},
        headers=headers,
    )
    assert craft.status_code == 410
    assert _detail(craft)["code"] == "LEGACY_CRAFT_TEMPLATE_INPUT_RETIRED"

    disenchant = await test_client.post(
        "/craft/disenchant",
        json={"crafted_id": 1},
        headers=headers,
    )
    assert disenchant.status_code == 410
    assert _detail(disenchant)["code"] == "LEGACY_CRAFT_ITEM_ID_RETIRED"


def test_openapi_marks_legacy_views_and_routes_deprecated():
    paths = app.openapi()["paths"]
    assert paths["/inventory"]["get"].get("deprecated") is True
    assert paths["/inventory/"]["get"].get("deprecated") is True
    assert paths["/equipment/{equipment_id}"]["delete"].get("deprecated") is True
    assert paths["/armor/equip/{inventory_id}"]["post"].get("deprecated") is True
    assert paths["/armor/unequip/{inventory_id}"]["post"].get("deprecated") is True
    move_schema = app.openapi()["components"]["schemas"]["InventoryMoveIn"]["properties"]
    assert "item_instance_id" in move_schema
    assert "expected_version" in move_schema
    assert set(["item_instance_id", "expected_version"]).issubset(
        set(app.openapi()["components"]["schemas"]["InventoryMoveIn"].get("required", []))
    )
    assert set(["item_instance_id", "expected_version"]).issubset(
        set(app.openapi()["components"]["schemas"]["EquipmentCreate"].get("required", []))
    )
    assert "inputs" in app.openapi()["components"]["schemas"]["CraftStartIn"].get("required", [])


def test_router_source_has_no_direct_canonical_ownership_field_writes():
    root = Path(__file__).resolve().parents[1] / "app" / "routers"
    # inventory.py contains the explicitly approved ADMIN_CREATION boundary;
    # player movement is checked separately for the absence of slot fallback.
    checked = ["equipment.py", "auction.py", "craft.py", "armor.py"]
    forbidden_attrs = {"location_type", "owner_user_id", "warehouse_x", "warehouse_y", "craft_job_id", "auction_id"}
    for name in checked:
        tree = ast.parse((root / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    if isinstance(target, ast.Attribute) and target.attr in forbidden_attrs:
                        raise AssertionError(f"router {name} directly writes canonical ownership field {target.attr}")
    inventory_source = (root / "inventory.py").read_text(encoding="utf-8")
    assert ".move(" not in inventory_source


@pytest.mark.asyncio
async def test_quarantined_instance_is_rejected_by_canonical_service(async_session, test_user):
    template = Item(name="Quarantined", description="", type="equipment", slot_type="helmet")
    async_session.add(template)
    await async_session.flush()
    instance = ItemInstance(owner_user_id=test_user.id, template_item_id=template.id, stack_qty=1)
    async_session.add(instance)
    await async_session.flush()
    async_session.add(ItemOwnership(
        item_instance_id=instance.id,
        owner_user_id=test_user.id,
        location_type=ItemLocationState.QUARANTINED.value,
        version=1,
    ))
    await async_session.commit()
    with pytest.raises(ItemOwnershipError) as exc:
        await ItemOwnershipService(async_session).move_warehouse_item(
            test_user.id, instance.id, x=0, y=0, expected_version=1,
        )
    assert exc.value.code == "ITEM_QUARANTINED"


@pytest.mark.asyncio
async def test_canonical_move_equip_unequip_lifecycle(
    async_session, test_client: AsyncClient, test_user, test_user_token,
):
    template = Item(name="Canonical Helmet", description="", type="equipment", slot_type="helmet")
    async_session.add(template)
    hero = Hero(name="Canonical Hero", owner_id=test_user.id, primary_role="STRIKER", locale="en")
    async_session.add(hero)
    await async_session.flush()
    instance = ItemInstance(owner_user_id=test_user.id, template_item_id=template.id, stack_qty=1)
    async_session.add(instance)
    await async_session.flush()
    async_session.add_all([
        InventorySlot(user_id=test_user.id, slot_index=0),
        InventorySlot(user_id=test_user.id, slot_index=1, item_instance_id=instance.id),
        ItemOwnership(
            item_instance_id=instance.id,
            owner_user_id=test_user.id,
            location_type=ItemLocationState.WAREHOUSE.value,
            warehouse_x=1,
            warehouse_y=0,
            version=1,
        ),
    ])
    await async_session.commit()
    headers = {"Authorization": f"Bearer {test_user_token}"}

    moved = await test_client.post(
        "/inventory/move",
        json={"item_instance_id": instance.id, "expected_version": 1, "warehouse_x": 0, "warehouse_y": 0},
        headers=headers,
    )
    assert moved.status_code == 200

    moved_ownership = (await async_session.execute(
        select(ItemOwnership).where(ItemOwnership.item_instance_id == instance.id)
    )).scalars().one()
    equipped = await test_client.post(
        "/equipment/",
        json={"hero_id": hero.id, "item_instance_id": instance.id, "expected_version": moved_ownership.version, "slot": "helmet"},
        headers=headers,
    )
    assert equipped.status_code == 200

    ownership_response = await test_client.get(
        f"/inventory/ownership/{instance.id}", headers=headers,
    )
    assert ownership_response.status_code == 200
    ownership = ownership_response.json()
    unequipped = await test_client.post(
        "/equipment/unequip",
        json={"item_instance_id": instance.id, "expected_version": ownership["version"]},
        headers=headers,
    )
    assert unequipped.status_code == 200
    assert unequipped.json()["item_instance_id"] == instance.id
