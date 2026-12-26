"""Recipient, deletion, recipe policy and resource-contention integration gates."""
import asyncio
from datetime import datetime
from uuid import uuid4
import pytest
from sqlalchemy import select, func
from app.database.models.hero import Hero
from app.database.models.battle_room import BattleRoom, BattleResult, BattleRoomStatus
from app.database.models.models import ChatMessage, OfflineMessage, Item, ItemInstance, ItemOwnership, InventorySlot, ItemType
from app.database.models.craft import CraftRecipe, CraftRecipeResource, CraftQueue, CraftOutput, CraftInputReservation, LearnedCraftRecipe
from app.services.notification import NotificationService
from app.services.craft import CraftService
from app.services.crafting_completion import CraftCommandError
from app.database.session import AsyncSessionLocal
from tests.test_crafting_completion import _fixture
from tests.test_manual_repair_duels import duel_players, create, commit

@pytest.mark.asyncio
async def test_battle_messages_are_atomic_idempotent_and_recipient_specific(test_client, async_session, duel_players):
    players,_ = duel_players
    a,ta,ha = players[0]
    b,tb,hb = players[1]
    c,tc,hc = players[2]
    room = BattleRoom(creator_id=a, team_a_ids=[a],team_b_ids=[b],team_a_hero_ids=[ha[0]],team_b_hero_ids=[hb[0]],status=BattleRoomStatus.completed)
    async_session.add(room)
    await async_session.flush()
    result = BattleResult(room_id=room.id,winner_team="a",battle_log=[],rewards={})
    async_session.add(result)
    await NotificationService.record_battle_result(async_session,room,result)
    await NotificationService.record_battle_result(async_session,room,result)
    await async_session.commit()
    messages = (await async_session.scalars(select(ChatMessage).where(ChatMessage.channel=="system"))).all()
    assert len(messages)==2 and len({m.event_key for m in messages})==2
    for token, expected in [(ta,"victory"),(tb,"defeat")]:
        response=await test_client.get("/chat/system-history",headers=token)
        assert response.status_code==200,response.text
        rows=response.json()["items"]
        assert len(rows)==1 and rows[0]["system_metadata"]["outcome"]==expected
        assert rows[0]["system_metadata"]["heroes"][0]["name"]
        assert rows[0]["system_metadata"]["replay_available"] is False
        own_id=rows[0]["delivery_id"]
        assert (await test_client.post("/chat/system-read",headers=tc,json={"delivery_id":own_id})).json()["read_count"]==0
        assert (await test_client.post("/chat/system-read",headers=token,json={"delivery_id":own_id})).json()["read_count"]==1
        # Acknowledgement leaves the durable result in history.
        assert len((await test_client.get("/chat/system-history",headers=token)).json()["items"])==1
    assert (await test_client.get("/chat/system-history",headers=tc)).json()["items"]==[]

@pytest.mark.asyncio
async def test_delete_restore_updates_authoritative_rosters_and_rich_deleted_contract(test_client, duel_players, async_session):
    players,_=duel_players
    uid,auth,heroes=players[0]
    from app.database.models.hero import HeroStats
    for _, _, hero_ids in players:
        for hid in hero_ids:
            async_session.add(HeroStats(hero_id=hid, health=100, stamina=100, defense=10, vision=10, speed=10,
                agility=10, luck=10, willpower=10))
    await async_session.commit()
    async_session.expire_all()
    deleted=await test_client.delete(f"/heroes/{heroes[0]}",headers=auth)
    assert deleted.status_code==200,deleted.text
    active=await test_client.get("/heroes/?limit=100",headers=auth)
    assert heroes[0] not in [h["id"] for h in active.json()["items"]]
    rows=(await test_client.get("/heroes/deleted",headers=auth)).json()["items"]
    hero=next(h for h in rows if h["id"]==heroes[0])
    assert hero["name"] and hero["primary_role"] and hero["expires_at"] and hero["remaining_seconds"]>0
    assert "stats" in hero and "derived_stats" in hero
    restored=await test_client.post(f"/heroes/{heroes[0]}/restore",headers=auth,json={})
    assert restored.status_code==200,restored.text
    assert heroes[0] in [h["id"] for h in (await test_client.get("/heroes/?limit=100",headers=auth)).json()["items"]]

@pytest.mark.asyncio
@pytest.mark.parametrize("policy,expected",[("consume","CONSUMED"),("retain","RELEASED")])
async def test_configured_unsuccessful_craft_has_durable_outcome_without_api_error(async_session,test_user,policy,expected):
    recipe,material,output,instance=await _fixture(async_session,test_user,duration=0,quantity=2)
    recipe.craft_policy={"success_probability":0.0,"failure_policy":policy}
    await async_session.commit()
    service=CraftService(async_session)
    job=await service.start_craft(test_user.id,recipe.id,[{"item_instance_id":instance.id,"expected_version":1,"quantity":2}],operation_key="failure-"+uuid4().hex)
    result=await service.finish_craft(test_user.id,job.id)
    again=await service.finish_craft(test_user.id,job.id)
    assert result.id==again.id and result.outcome=="failure" and result.output_item_instance_id is None
    assert (await async_session.get(CraftQueue,job.id)).outcome=="failure"
    assert await async_session.scalar(select(func.count()).select_from(CraftOutput).where(CraftOutput.craft_job_id==job.id))==0
    reservation=await async_session.scalar(select(CraftInputReservation).where(CraftInputReservation.craft_job_id==job.id))
    assert reservation.state==expected

@pytest.mark.asyncio
async def test_physical_recipe_registration_is_once_and_learned_recipe_is_reusable(async_session,test_user):
    recipe,material,output,instance=await _fixture(async_session,test_user,duration=0,quantity=5)
    physical=Item(name="Physical recipe",type=ItemType.consumable,slot_type="artifact")
    async_session.add(physical);await async_session.flush()
    scroll=ItemInstance(owner_user_id=test_user.id,template_item_id=physical.id,stack_qty=1)
    async_session.add(scroll);await async_session.flush()
    async_session.add_all([InventorySlot(user_id=test_user.id,slot_index=1,item_instance_id=scroll.id),
        ItemOwnership(item_instance_id=scroll.id,owner_user_id=test_user.id,location_type="WAREHOUSE",warehouse_x=1,warehouse_y=0,version=1)])
    recipe.craft_policy={"requires_registration":True,"recipe_item_template_id":physical.id,"consume_on_registration":True}
    await async_session.commit()
    service=CraftService(async_session)
    user_id,recipe_id,scroll_id,instance_id=test_user.id,recipe.id,scroll.id,instance.id
    body=[{"item_instance_id":instance_id,"expected_version":1,"quantity":2}]
    with pytest.raises(CraftCommandError) as rejected:
        await service.start_craft(user_id,recipe_id,body,operation_key="unregistered-"+uuid4().hex)
    assert rejected.value.code=="RECIPE_NOT_REGISTERED"
    await service.canonical.register_recipe(user_id,recipe_id,scroll_id,1)
    await service.canonical.register_recipe(user_id,recipe_id,scroll_id,1)
    for version in [1,2]:
        job=await service.start_craft(user_id,recipe_id,[{"item_instance_id":instance_id,"expected_version":version,"quantity":2}],operation_key=uuid4().hex)
        assert (await service.finish_craft(user_id,job.id)).outcome=="success"
    assert (await async_session.get(ItemInstance,instance_id)).stack_qty==1
    assert (await async_session.get(ItemOwnership,scroll_id)).location_type=="CONSUMED"
    assert await async_session.scalar(select(func.count()).select_from(LearnedCraftRecipe).where(LearnedCraftRecipe.user_id==user_id))==1

@pytest.mark.asyncio
async def test_accepted_craft_replay_precedes_changed_rules_and_quota(async_session,test_user):
    from app.core.reward_config import CRAFT_REWARD_RATES
    recipe,material,output,instance=await _fixture(async_session,test_user,duration=0)
    recipe.grade=int(CRAFT_REWARD_RATES["epic_craft_grade"])
    await async_session.commit()
    service=CraftService(async_session)
    key=uuid4().hex
    body=[{"item_instance_id":instance.id,"expected_version":1,"quantity":2}]
    job=await service.start_craft(test_user.id,recipe.id,body,operation_key=key)
    recipe.craft_policy={"success_probability":0.0,"failure_policy":"consume","requires_registration":True}
    await async_session.commit()
    assert (await service.finish_craft(test_user.id,job.id)).outcome=="success"
    assert (await service.start_craft(test_user.id,recipe.id,body,operation_key=key)).id==job.id

@pytest.mark.asyncio
async def test_epic_daily_limit_serializes_different_recipe_starts(async_session,test_user):
    from app.core.reward_config import CRAFT_REWARD_RATES
    recipe,material,output,instance=await _fixture(async_session,test_user,duration=100)
    recipe.grade=int(CRAFT_REWARD_RATES["epic_craft_grade"])
    other=CraftRecipe(name="Other epic recipe",item_type="artifact",grade=recipe.grade,craft_time_sec=100,result_item_id=output.id)
    async_session.add(other);await async_session.flush()
    requirement=await async_session.scalar(select(CraftRecipeResource).where(CraftRecipeResource.recipe_id==recipe.id))
    async_session.add(CraftRecipeResource(recipe_id=other.id,resource_id=requirement.resource_id,item_template_id=material.id,quantity=2,type="physical"))
    await async_session.commit()
    async def start_one(recipe_id):
        async with AsyncSessionLocal() as session:
            try:
                job=await CraftService(session).start_craft(test_user.id,recipe_id,[{"item_instance_id":instance.id,"expected_version":1,"quantity":2}],operation_key=uuid4().hex)
                return job.id
            except CraftCommandError as error:
                return error.code
    values=await asyncio.gather(start_one(recipe.id),start_one(other.id))
    assert sum(isinstance(value,int) for value in values)==1,values
    assert "CRAFT_DAILY_LIMIT" in values

@pytest.mark.asyncio
async def test_multiple_wearable_outputs_are_distinct_instances_and_replay_once(async_session,test_user):
    recipe,material,output,instance=await _fixture(async_session,test_user,duration=0,quantity=2)
    recipe.craft_policy={"output_quantity":3}
    await async_session.commit()
    service=CraftService(async_session)
    job=await service.start_craft(test_user.id,recipe.id,[{"item_instance_id":instance.id,"expected_version":1,"quantity":2}],operation_key=uuid4().hex)
    first=await service.finish_craft(test_user.id,job.id)
    second=await service.finish_craft(test_user.id,job.id)
    outputs=(await async_session.scalars(select(CraftOutput).where(CraftOutput.craft_job_id==job.id))).all()
    assert first.id==second.id and len(outputs)==3
    assert len({row.item_instance_id for row in outputs})==3 and all(row.quantity==1 for row in outputs)
    for row in outputs:
        assert (await async_session.get(ItemInstance,row.item_instance_id)).stack_qty==1

@pytest.mark.asyncio
async def test_split_outputs_cannot_multiply_disenchant_resources(async_session,test_user):
    recipe,material,output,instance=await _fixture(async_session,test_user,duration=0,quantity=2)
    recipe.craft_policy={"output_quantity":3}
    await async_session.commit()
    uid=test_user.id
    service=CraftService(async_session)
    job=await service.start_craft(uid,recipe.id,[{"item_instance_id":instance.id,"expected_version":1,"quantity":2}],operation_key=uuid4().hex)
    await service.finish_craft(uid,job.id)
    outputs=(await async_session.scalars(select(CraftOutput).where(CraftOutput.craft_job_id==job.id))).all()
    returned=0
    for row in outputs:
        result=await service.canonical.disenchant(uid,row.item_instance_id,1,operation_key=uuid4().hex)
        returned+=sum(result["returned_resources"].values())
    assert returned<=1

@pytest.mark.asyncio
async def test_second_output_failure_rolls_back_all_outputs_and_input_consumption(async_session,test_user,monkeypatch):
    recipe,material,output,instance=await _fixture(async_session,test_user,duration=0,quantity=2)
    recipe.craft_policy={"output_quantity":3}
    await async_session.commit()
    service=CraftService(async_session)
    uid=test_user.id
    job=await service.start_craft(uid,recipe.id,[{"item_instance_id":instance.id,"expected_version":1,"quantity":2}],operation_key=uuid4().hex)
    qid=job.id
    original=service.canonical._materialize_output
    async def injected(queue,index,template_id,quantity):
        if index==1:
            raise RuntimeError("Injected second output failure")
        return await original(queue,index,template_id,quantity)
    monkeypatch.setattr(service.canonical,"_materialize_output",injected)
    with pytest.raises(CraftCommandError):
        await service.finish_craft(uid,qid)
    assert await async_session.scalar(select(func.count()).select_from(CraftOutput).where(CraftOutput.craft_job_id==qid))==0
    reservations=(await async_session.scalars(select(CraftInputReservation).where(CraftInputReservation.craft_job_id==qid))).all()
    assert reservations and all(row.state=="RESERVED" for row in reservations)
