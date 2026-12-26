"""Real-PG public physical equipment and canonical projection regressions."""
import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import noload

from app.database.models.battle import BattleQueueEntry
from app.database.models.battle_room import BattleRoom, BattleRoomStatus
from app.database.models.hero import Hero
from app.database.models.models import Auction, Equipment, InventorySlot, Item, ItemInstance, ItemOwnership
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services.equipment import EquipmentService
from app.services.inventory_grid import InventoryGridService
from app.services.item_ownership import ItemOwnershipService
from app.utils.jwt import create_access_token


async def setup(session, *, complete_grid=True):
    token = uuid4().hex
    user = User(username="gear_"+token[:12], email=token+"@example.com", balance=Decimal("10"), reserved=Decimal("0"))
    session.add(user)
    await session.flush()
    hero = Hero(name="Gear hero", owner_id=user.id, primary_role="STRIKER", locale="en")
    item = Item(name="Armor "+token, description="test", type="armor", slot_type="helmet", bonus_defense=3)
    session.add_all([hero, item])
    await session.flush()
    grant = await ItemOwnershipService(session).create_reward_item(user.id, item.id, provenance={"test": token})
    if complete_grid:
        session.add_all(InventorySlot(user_id=user.id, slot_index=i) for i in range(1,100))
    await session.commit()
    return user.id, hero.id, item.id, grant.item_instance_id


def headers(user_id):
    return {"Authorization": "Bearer "+create_access_token({"sub": str(user_id), "role": "user"})}


async def ownership(session, instance_id):
    return (await session.execute(select(ItemOwnership).where(ItemOwnership.item_instance_id == instance_id).execution_options(populate_existing=True))).scalar_one()


async def equip(client, user_id, hero_id, instance_id, version=1):
    return await client.post("/equipment/", headers=headers(user_id), json={"hero_id":hero_id,"item_instance_id":instance_id,"expected_version":version,"slot":"helmet"})


async def assert_location(session, instance_id, state, hero_id=None):
    row = await ownership(session, instance_id)
    equipment = (await session.execute(select(Equipment).where(Equipment.item_instance_id == instance_id))).scalars().all()
    cells = (await session.execute(select(InventorySlot).where(InventorySlot.item_instance_id == instance_id))).scalars().all()
    assert row.location_type == state
    assert len(equipment) == (1 if state == "EQUIPPED" else 0)
    assert len(cells) == (1 if state == "WAREHOUSE" and row.warehouse_x is not None else 0)
    if hero_id is not None:
        assert row.hero_id == hero_id and equipment[0].hero_id == hero_id
    return row


async def make_unavailable(session, user_id, hero_id, item_id, instance_id, state):
    service = ItemOwnershipService(session)
    if state == "EQUIPPED":
        await EquipmentService(session).equip_item_instance(hero_id,user_id,instance_id,"helmet",1)
    elif state == "AUCTION_ESCROW":
        auction = Auction(item_id=item_id,item_instance_id=instance_id,seller_id=user_id,start_price=Decimal("1"),current_price=Decimal("1"),end_time=datetime.utcnow()+timedelta(hours=1),status="active",quantity=1)
        session.add(auction)
        await session.flush()
        await service.reserve_for_auction(user_id, instance_id, auction_id=auction.id, expected_version=1)
    elif state in {"CRAFT_RESERVED", "CONSUMED"}:
        from app.database.models.craft import CraftQueue, CraftRecipe
        recipe = CraftRecipe(name="Gear fixture "+uuid4().hex,item_type="equipment")
        session.add(recipe)
        await session.flush()
        job = CraftQueue(user_id=user_id,recipe_id=recipe.id,ready_at=datetime.utcnow())
        session.add(job)
        await session.flush()
        await service.reserve_for_crafting(user_id, instance_id, job.id, expected_version=1)
        if state == "CONSUMED":
            await service.consume_reserved_item(user_id, instance_id, job.id)
    else:
        row = await ownership(session, instance_id)
        row.location_type = "QUARANTINED"
        row.warehouse_x = row.warehouse_y = None
        for slot in (await session.execute(select(InventorySlot).where(InventorySlot.item_instance_id == instance_id))).scalars():
            slot.item_instance_id = None
    await session.commit()


@pytest.mark.asyncio
async def test_public_roundtrip_commits_and_stale_retries_do_not_duplicate(async_session,test_client):
    user,hero,item,instance = await setup(async_session)
    response = await equip(test_client,user,hero,instance)
    assert response.status_code == 200, response.text
    async with AsyncSessionLocal() as observer:
        row = await assert_location(observer,instance,"EQUIPPED",hero)
        version = row.version
    repeat = await equip(test_client,user,hero,instance)
    assert repeat.status_code == 409
    response = await test_client.post("/equipment/unequip",headers=headers(user),json={"item_instance_id":instance,"expected_version":version})
    assert response.status_code == 200, response.text
    async with AsyncSessionLocal() as observer:
        row = await assert_location(observer,instance,"WAREHOUSE")
        assert row.version == version+1
        assert len((await observer.execute(select(ItemInstance).where(ItemInstance.owner_user_id == user))).scalars().all()) == 1
    repeat = await test_client.post("/equipment/unequip",headers=headers(user),json={"item_instance_id":instance,"expected_version":version})
    assert repeat.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("state",["queue","waiting","planning","simulating","auction","deleted"])
async def test_public_unequip_respects_existing_hero_availability(async_session,test_client,state):
    user,hero,item,instance = await setup(async_session)
    assert (await equip(test_client,user,hero,instance)).status_code == 200
    row = await ownership(async_session,instance)
    version = row.version
    if state == "queue":
        async_session.add(BattleQueueEntry(hero_id=hero,player_id=user))
    elif state in {"waiting","planning","simulating"}:
        async_session.add(BattleRoom(creator_id=user,status=BattleRoomStatus(state),team_a_ids=[user],team_a_hero_ids=[hero],team_b_ids=[],team_b_hero_ids=[]))
    else:
        dbhero = await async_session.get(Hero,hero)
        if state == "auction": dbhero.is_on_auction=True
        else: dbhero.is_deleted=True
    await async_session.commit()
    response = await test_client.post("/equipment/unequip",headers=headers(user),json={"item_instance_id":instance,"expected_version":version})
    assert response.status_code == 400, response.text
    async with AsyncSessionLocal() as observer:
        row = await assert_location(observer,instance,"EQUIPPED",hero)
        assert row.version == version


@pytest.mark.asyncio
@pytest.mark.parametrize("state",["EQUIPPED","AUCTION_ESCROW","CRAFT_RESERVED","CONSUMED","QUARANTINED"])
async def test_public_move_cannot_release_unavailable_items(async_session,test_client,state):
    user,hero,item,instance = await setup(async_session)
    await make_unavailable(async_session,user,hero,item,instance,state)
    row = await ownership(async_session,instance)
    version = row.version
    await async_session.rollback()
    response = await test_client.post("/inventory/move",headers=headers(user),json={"item_instance_id":instance,"expected_version":version,"warehouse_x":1,"warehouse_y":0})
    assert response.status_code == 409, response.text
    async with AsyncSessionLocal() as observer:
        row = await assert_location(observer,instance,state,hero if state == "EQUIPPED" else None)
        assert row.version == version


@pytest.mark.asyncio
@pytest.mark.parametrize("state",["AUCTION_ESCROW","CRAFT_RESERVED","CONSUMED","QUARANTINED"])
async def test_public_equip_cannot_use_unavailable_items(async_session,test_client,state):
    user,hero,item,instance = await setup(async_session)
    await make_unavailable(async_session,user,hero,item,instance,state)
    version = (await ownership(async_session,instance)).version
    response = await equip(test_client,user,hero,instance,version)
    assert response.status_code == 409,response.text
    async with AsyncSessionLocal() as observer:
        await assert_location(observer,instance,state)


@pytest.mark.asyncio
async def test_public_owned_slot_checks_are_atomic(async_session,test_client):
    user,hero,item,instance = await setup(async_session)
    other,otherhero,_,_ = await setup(async_session)
    assert (await equip(test_client,other,otherhero,instance)).status_code == 403
    assert (await equip(test_client,user,otherhero,instance)).status_code == 403
    response = await test_client.post("/equipment/",headers=headers(user),json={"hero_id":hero,"item_instance_id":instance,"expected_version":1,"slot":"artifact"})
    assert response.status_code in {400,422}
    async with AsyncSessionLocal() as observer:
        await assert_location(observer,instance,"WAREHOUSE")


@pytest.mark.asyncio
async def test_public_occupied_slot_swap_preserves_both_physical_instances(async_session,test_client):
    user,hero,item,instance = await setup(async_session)
    second = await ItemOwnershipService(async_session).create_reward_item(user,item)
    await async_session.commit()
    assert (await equip(test_client,user,hero,instance)).status_code == 200
    response = await equip(test_client,user,hero,second.item_instance_id)
    assert response.status_code == 200,response.text
    async with AsyncSessionLocal() as observer:
        await assert_location(observer,instance,"WAREHOUSE")
        await assert_location(observer,second.item_instance_id,"EQUIPPED",hero)
        assert len((await observer.execute(select(ItemInstance).where(ItemInstance.owner_user_id == user))).scalars().all()) == 2


@pytest.mark.asyncio
async def test_full_warehouse_unequip_rejects_without_partial_writes(async_session,test_client):
    user,hero,item,instance = await setup(async_session)
    assert (await equip(test_client,user,hero,instance)).status_code == 200
    for _ in range(100):
        await ItemOwnershipService(async_session).create_reward_item(user,item)
    await async_session.commit()
    response = await test_client.post("/equipment/unequip",headers=headers(user),json={"item_instance_id":instance,"expected_version":2})
    assert response.status_code == 409,response.text
    assert response.json()["detail"]["code"] == "WAREHOUSE_FULL"
    async with AsyncSessionLocal() as observer:
        row = await assert_location(observer,instance,"EQUIPPED",hero)
        assert row.version == 2


@pytest.mark.asyncio
async def test_reward_sparse_grid_unequip_has_visible_projection(async_session,test_client):
    user,hero,item,instance = await setup(async_session,complete_grid=False)
    assert (await equip(test_client,user,hero,instance)).status_code == 200
    await ItemOwnershipService(async_session).create_reward_item(user,item)
    await async_session.commit()
    response = await test_client.post("/equipment/unequip",headers=headers(user),json={"item_instance_id":instance,"expected_version":2})
    assert response.status_code == 200,response.text
    async with AsyncSessionLocal() as observer:
        await assert_location(observer,instance,"WAREHOUSE")
    response = await test_client.get("/inventory/grid",headers=headers(user))
    assert response.status_code == 200,response.text
    assert len(response.json()["slots"]) == 100


@pytest.mark.asyncio
async def test_concurrent_two_heroes_one_physical_item_has_one_winner(async_session):
    user,hero,item,instance = await setup(async_session)
    second = Hero(name="Second gear hero",owner_id=user,primary_role="STRIKER",locale="en")
    async_session.add(second)
    await async_session.commit()
    second_id=second.id
    ready=asyncio.Event()
    count=0
    async def attempt(hero_id):
        nonlocal count
        async with AsyncSessionLocal() as session:
            # Exercise an already loaded canonical row; lock must reload current state.
            held = await ownership(session,instance)
            count+=1
            if count==2: ready.set()
            await ready.wait()
            try:
                result=await EquipmentService(session).equip_item_instance(hero_id,user,instance,"helmet",1)
                await session.commit()
                return (200,hero_id)
            except HTTPException as exc:
                await session.rollback()
                return (exc.status_code,hero_id)
    results=await asyncio.wait_for(asyncio.gather(attempt(hero),attempt(second_id)),10)
    assert sorted(status for status,_ in results)==[200,409],results
    winner=next(hero_id for status,hero_id in results if status==200)
    async with AsyncSessionLocal() as observer:
        await assert_location(observer,instance,"EQUIPPED",winner)


@pytest.mark.asyncio
async def test_unequip_serializes_with_existing_hero_admission_lock(async_session):
    user,hero,item,instance = await setup(async_session)
    await EquipmentService(async_session).equip_item_instance(hero,user,instance,"helmet",1)
    await async_session.commit()
    async with AsyncSessionLocal() as admission:
        await admission.execute(select(Hero).where(Hero.id==hero).options(noload(Hero.stats)).with_for_update())
        async def unequip():
            async with AsyncSessionLocal() as session:
                try:
                    await ItemOwnershipService(session).unequip_item(user,instance,expected_version=2)
                    await session.commit()
                    return 200
                except HTTPException as exc:
                    await session.rollback()
                    return exc.status_code
        task=asyncio.create_task(unequip())
        await asyncio.sleep(0.1)
        admission.add(BattleQueueEntry(hero_id=hero,player_id=user))
        await admission.commit()
        assert await asyncio.wait_for(task,10)==400
    async with AsyncSessionLocal() as observer:
        await assert_location(observer,instance,"EQUIPPED",hero)


@pytest.mark.asyncio
async def test_first_grid_initialization_does_not_commit_callers_transaction(async_session):
    token=uuid4().hex
    user=User(username="init_"+token[:12],email=token+"@example.com",balance=Decimal("0"),reserved=Decimal("0"))
    async_session.add(user)
    await async_session.flush()
    user_id=user.id
    await InventoryGridService(async_session)._ensure_slots(user_id)
    await async_session.rollback()
    async with AsyncSessionLocal() as observer:
        assert await observer.get(User,user_id) is None


@pytest.mark.asyncio
async def test_outer_rollback_restores_equipment_and_warehouse_projections(async_session):
    user,hero,item,instance = await setup(async_session)
    async with AsyncSessionLocal() as mutation:
        with pytest.raises(RuntimeError,match="caller rollback"):
            async with mutation.begin():
                await EquipmentService(mutation).equip_item_instance(hero,user,instance,"helmet",1)
                raise RuntimeError("caller rollback")
    async with AsyncSessionLocal() as observer:
        row = await assert_location(observer,instance,"WAREHOUSE")
        assert row.version == 1


@pytest.mark.asyncio
async def test_full_warehouse_swap_uses_incoming_cell_atomically(async_session,test_client):
    user,hero,item,instance = await setup(async_session)
    assert (await equip(test_client,user,hero,instance)).status_code == 200
    grants=[]
    for _ in range(100):
        grants.append(await ItemOwnershipService(async_session).create_reward_item(user,item))
    await async_session.commit()
    incoming=grants[0].item_instance_id
    response=await equip(test_client,user,hero,incoming)
    assert response.status_code==200,response.text
    async with AsyncSessionLocal() as observer:
        await assert_location(observer,instance,"WAREHOUSE")
        await assert_location(observer,incoming,"EQUIPPED",hero)
        assert len((await observer.execute(select(InventorySlot).where(InventorySlot.user_id==user,InventorySlot.item_instance_id.is_not(None)))).scalars().all())==100


@pytest.mark.asyncio
async def test_retired_template_and_projection_mutations_stay_closed(async_session,test_client):
    user,hero,item,instance = await setup(async_session)
    response=await test_client.post("/equipment/",headers=headers(user),json={"hero_id":hero,"item_id":item,"slot":"helmet"})
    assert response.status_code==410
    response=await test_client.post("/equipment/unequip",headers=headers(user),json={"hero_id":hero,"slot":"helmet"})
    assert response.status_code==410
    response=await test_client.delete("/equipment/999999",headers=headers(user))
    assert response.status_code==410
    async with AsyncSessionLocal() as observer:
        await assert_location(observer,instance,"WAREHOUSE")


@pytest.mark.asyncio
async def test_saved_battle_snapshot_events_and_manifest_survive_legal_unequip(async_session,test_client):
    """Controlled UNIT package; normal-client battle evidence is recorded separately."""
    import copy
    from app.database.models.hero import HeroStats
    from app.database.models.combat_v2 import CombatV2Battle,CombatV2BattleParticipant,CombatV2ReplayManifest,CombatV2BattleEvent,CombatV2BattleCheckpoint
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
    from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
    from tests.test_combat_v2_hardening import _room
    from app.database.models.battle_room import BattleRoomMode
    user,hero,item,instance=await setup(async_session)
    other,opponent,_,_=await setup(async_session)
    for hero_id in (hero,opponent):
        async_session.add(HeroStats(hero_id=hero_id,health=120,stamina=90,defense=20,vision=11,speed=12,agility=13,luck=7,willpower=8))
    await async_session.commit()
    assert (await equip(test_client,user,hero,instance)).status_code==200
    room=await _room(async_session,creator_id=user,mode=BattleRoomMode.one_v_one,team_a_ids=[user],team_b_ids=[other],team_a_hero_ids=[hero],team_b_hero_ids=[opponent])
    room_id=room.id
    await async_session.commit()
    async_session.expunge_all()
    manifest=await CombatV2RoomBridge(async_session).prepare_room_battle(room_id)
    assert manifest.initial_state.participants[0].equipment_bonus.get("defense")==3.0
    await CombatV2SimulationPersistenceService(async_session).run_and_persist(manifest.initial_state,max_ticks=35)
    room=await async_session.get(BattleRoom,room_id)
    room.status=BattleRoomStatus.completed  # Controlled completion fixture allows the legal loadout change.
    await async_session.commit()
    async_session.expunge_all()
    battle_id=await async_session.scalar(select(CombatV2Battle.id).where(CombatV2Battle.battle_uuid==manifest.battle_uuid))
    models=[CombatV2Battle,CombatV2BattleParticipant,CombatV2ReplayManifest,CombatV2BattleEvent,CombatV2BattleCheckpoint]
    async def package_rows(session):
        out={}
        for model in models:
            table=model.__table__
            condition=table.c.id==battle_id if model is CombatV2Battle else table.c.battle_id==battle_id
            out[table.name]=copy.deepcopy([dict(row) for row in (await session.execute(select(table).where(condition).order_by(table.c.id))).mappings().all()])
        return out
    before=await package_rows(async_session)
    assert before["combat_v2_battle_events"] and before["combat_v2_battle_checkpoints"]
    response=await test_client.post("/equipment/unequip",headers=headers(user),json={"item_instance_id":instance,"expected_version":2})
    assert response.status_code==200,response.text
    future=await _room(async_session,creator_id=user,mode=BattleRoomMode.one_v_one,team_a_ids=[user],team_b_ids=[other],team_a_hero_ids=[hero],team_b_hero_ids=[opponent])
    future_id=future.id
    await async_session.commit()
    async_session.expunge_all()
    future_state=await CombatSnapshotBuilder(async_session).build_room_battle_snapshot(future_id)
    assert future_state.participants[0].equipment_bonus.get("defense",0)==0
    async with AsyncSessionLocal() as observer:
        assert await package_rows(observer)==before
        await assert_location(observer,instance,"WAREHOUSE")


@pytest.mark.asyncio
async def test_public_equipment_response_uses_canonical_location_and_version(async_session,test_client):
    user,hero,item,instance=await setup(async_session)
    response=await equip(test_client,user,hero,instance)
    assert response.status_code==200,response.text
    assert response.json()["item_instance"]["location_type"]=="EQUIPPED"
    assert response.json()["item_instance"]["version"]==2
    response=await test_client.get(f"/equipment/hero/{hero}",headers=headers(user))
    assert response.status_code==200,response.text
    assert response.json()[0]["item_instance"]["location_type"]=="EQUIPPED"
    assert response.json()[0]["item_instance"]["version"]==2
    response=await test_client.get("/equipment/",headers=headers(user))
    assert response.status_code==200,response.text
    assert response.json()[0]["item_instance"]["version"]==2


@pytest.mark.asyncio
async def test_public_move_response_uses_committed_canonical_version(async_session,test_client):
    user,hero,item,instance=await setup(async_session)
    response=await test_client.post("/inventory/move",headers=headers(user),json={"item_instance_id":instance,"expected_version":1,"warehouse_x":1,"warehouse_y":0})
    assert response.status_code==200,response.text
    changed=response.json()["changed_slots"]
    target=next(slot["item"] for slot in changed if slot["item"] is not None)
    assert target["location_type"]=="WAREHOUSE"
    assert target["version"]==2
    async with AsyncSessionLocal() as observer:
        row=await assert_location(observer,instance,"WAREHOUSE")
        assert row.version==target["version"] and row.warehouse_x==1


@pytest.mark.asyncio
async def test_swap_insert_failure_rolls_back_both_physical_locations(async_session):
    from sqlalchemy import event
    user,hero,item,original=await setup(async_session)
    incoming=(await ItemOwnershipService(async_session).create_reward_item(user,item)).item_instance_id
    await async_session.commit()
    await EquipmentService(async_session).equip_item_instance(hero,user,original,"helmet",1)
    await async_session.commit()

    def fail_replacement(mapper,connection,target):
        if target.item_instance_id==incoming:
            raise RuntimeError("controlled replacement insert failure")

    event.listen(Equipment,"before_insert",fail_replacement)
    try:
        with pytest.raises(RuntimeError,match="controlled replacement insert failure"):
            await EquipmentService(async_session).equip_item_instance(hero,user,incoming,"helmet",1)
    finally:
        event.remove(Equipment,"before_insert",fail_replacement)
        await async_session.rollback()
    async with AsyncSessionLocal() as observer:
        old=await assert_location(observer,original,"EQUIPPED",hero)
        new=await assert_location(observer,incoming,"WAREHOUSE")
        assert old.version==2 and new.version==1
