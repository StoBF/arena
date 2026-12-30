"""Real HTTP Raid room -> shared subprocess queue -> canonical replay/rewards.

Content publication and account funding are isolated UNIT fixtures. Player
generation, room membership, Ready and Start use the ordinary authenticated API.
"""
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path
import time
from urllib.parse import urlencode
from uuid import uuid4
import pytest
from sqlalchemy import select, text, func
from sqlalchemy.engine import make_url
from app.core.config import settings
from app.core import mvp_raid_profile as local_raid
from app.database.models.user import User
from app.database.models.models import ItemInstance
from app.database.models.craft import CraftRecipeResource
from app.database.models.combat_execution import CombatExecutionJob, CombatExecutionBudget
from app.database.models.fixed_betting import FixedBetTicket
from app.database.models.raid_canonical import RaidBossIdentity, RaidCombatLinkage, RaidSettlementEffect, RaidRewardSettlement
from app.database.session import AsyncSessionLocal
from app.services.battle_execution.dispatcher import Dispatcher
from app.services.battle_execution.database import DatabaseTarget
from app.services.raid_lifecycle import ActorContext, RaidCatalogService, RaidIncarnationService, RaidLifecycleWorkerService
from app.services.raid_combat_bridge import RaidCombatBridgeService
from app.services.raid_reward_settlement import RaidRewardSettlementService
from app.services.mvp_raid_input import boss_definition
from app.services.mvp_pulse_catalogue import install_mvp_pulses
from tests.test_hero_generation_integrity import account
from tests.test_crafting_completion import _fixture
from tests.test_closed_upgrade_journey import POLICY, OUT


@pytest.mark.asyncio
async def test_normal_raid_shared_queue_bet_replay_reward(async_session, test_client, monkeypatch):
    for key,value in dict(RAID_V2_ENABLED=True,RAID_WRITES_ENABLED=True,RAID_WORKER_ENABLED=True,
            RAID_COMBAT_BRIDGE_ENABLED=True,RAID_SETTLEMENT_ENABLED=True,RAID_SETTLEMENT_WORKER_ENABLED=True,
            BOUNDED_RAID_EXECUTION_ENABLED=True,COMBAT_V2_AUTHORITY_MODE="full_authority",
            COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY=False,MVP_PVP_REWARD_PROFILE="").items():
        monkeypatch.setattr(settings,key,value)
    monkeypatch.setenv("FIXED_BETTING_ENABLED","true")
    monkeypatch.setenv("FIXED_BETTING_WINDOW_SECONDS","20")
    await async_session.execute(text("TRUNCATE combat_execution_jobs CASCADE"))
    await async_session.execute(text("TRUNCATE raid_catalog_versions CASCADE"))
    budget=await async_session.get(CombatExecutionBudget,1)
    budget.policy_checksum,budget.policy_json=POLICY.sha256,POLICY.as_dict()
    await async_session.commit()
    a,ah=await account(async_session,balance="10000")
    b,bh=await account(async_session,balance="10000")
    spectator,sh=await account(async_session)
    recipe,material,output_template,starter=await _fixture(async_session,await async_session.get(User,b),duration=2,quantity=1)
    starter_id=starter.id
    # A one-award recipe lets the actual eligible recipient continue. Reward
    # eligibility is contribution based; account B is not guaranteed an award.
    requirement=await async_session.scalar(select(CraftRecipeResource).where(CraftRecipeResource.recipe_id==recipe.id))
    requirement.quantity=1
    # Publish equippable test content before any battle/recipe freeze.
    output_template.type, output_template.slot_type = "armor", "helmet"
    for uid,label in ((a,"A"),(b,"B")):
        account_row=await async_session.get(User,uid)
        account_row.nickname="Chain"+label+uuid4().hex[:12]
        account_row.hashed_password="hashed-continuous-journey-password"
    await async_session.commit()
    for key,value in dict(MVP_RAID_PROFILE=local_raid.PROFILE,MVP_RAID_MATERIAL_TEMPLATE_ID=material.id,
            MVP_RAID_OWNED_DATA_DIRECTORY=str(local_raid.OWNED_DATA),MVP_RAID_ACTIVATION_ID=str(uuid4())).items():
        monkeypatch.setattr(settings,key,value)
    await install_mvp_pulses(async_session)
    await async_session.commit()
    definition=boss_definition(await local_raid.material_snapshot(async_session))
    admin=ActorContext(a,"admin","ADMIN")
    catalog=await RaidCatalogService(async_session).publish(admin,operation_key=str(uuid4()),
        catalog_key=local_raid.PROFILE,bosses=[definition],policy_snapshot={"local_profile":local_raid.marker()})
    boss=await async_session.scalar(select(RaidBossIdentity).where(RaidBossIdentity.catalog_version_id==catalog.catalog_version_id))
    incarnation=await RaidIncarnationService(async_session).schedule(admin,identity_id=boss.id,operation_key=str(uuid4()))
    await RaidIncarnationService(async_session).open_due(admin,incarnation_id=incarnation.id,operation_key=str(uuid4()))
    async def post(path,headers,body):
        response=await test_client.post(path,headers=dict(headers,**{"Idempotency-Key":str(uuid4())}),json=body)
        assert response.status_code==200,response.text
        return response.json()
    generated=[]
    for index in range(5):
        headers=ah if index%2==0 else bh
        hero=await post("/heroes/generate",headers,{"locale":"en","boost_amount":0})
        generated.append((hero["id"],headers))
    room=await post("/raid-v2/rooms",ah,{"incarnation_id":incarnation.id,"category":"SOLO"})
    room_id=room["id"]
    for hid,headers in generated:
        await post(f"/raid-v2/rooms/{room_id}/join",headers,{"hero_id":hid})
    await post(f"/raid-v2/rooms/{room_id}/queue",ah,{})
    assert (await RaidLifecycleWorkerService(async_session).run_once())["claimed"]==1
    await post(f"/raid-v2/rooms/{room_id}/lock",ah,{})
    for hid,headers in generated:
        observed=(await test_client.get(f"/raid-v2/rooms/{room_id}",headers=headers)).json()
        member=next(p for p in observed["participants"] if p["hero_id"]==hid)
        await post(f"/raid-v2/rooms/{room_id}/ready",headers,{"hero_id":hid,"ready":True,
            "expected_readiness_version":member["readiness_state_version"],"expected_lock_id":observed["lock_id"]})
    linkage=await post(f"/raid-v2/rooms/{room_id}/start",ah,{"early":True})
    linkage_id=linkage["id"]
    async with AsyncSessionLocal() as db:
        await RaidCombatBridgeService(db).execute(linkage_id)
    job_id=await async_session.scalar(select(CombatExecutionJob.job_id).join(RaidCombatLinkage,
        RaidCombatLinkage.combat_battle_uuid==CombatExecutionJob.battle_uuid).where(RaidCombatLinkage.id==linkage_id))
    assert job_id
    quote=await test_client.get(f"/betting/fixed/jobs/{job_id}",headers=sh)
    assert quote.status_code==200,quote.text
    offer=quote.json()["offers"][0]
    body=dict(offer_id=offer["id"],outcome="victory",stake=100,expected_odds=offer["odds"]["victory"],
        odds_version=offer["odds_version"],request_key=str(uuid4()))
    assert (await test_client.post("/betting/fixed/tickets",headers=ah,json=body)).status_code==403
    bet=await test_client.post("/betting/fixed/tickets",headers=sh,json=body)
    assert bet.status_code==200,bet.text
    # The same owned UNIT database that material_snapshot() has verified above.
    url=make_url(settings.DATABASE_URL)
    dispatcher=Dispatcher(database_url=url.render_as_string(hide_password=False),
        database_target=DatabaseTarget(url.host,url.port,url.database,url.username),policy=POLICY,
        expected_data_directory=str(local_raid.OWNED_DATA))
    started=time.monotonic()
    durations=[]
    try:
        await dispatcher.verify()
        while time.monotonic()-started<1800:
            await dispatcher.tick()
            before=time.monotonic()
            response=await test_client.get("/auth/me",headers=sh)
            assert response.status_code==200,response.text
            durations.append(time.monotonic()-before)
            async with AsyncSessionLocal() as db:
                job=await db.get(CombatExecutionJob,job_id)
                if job.state in {"COMPLETED","TECHNICAL_CANCELLED","RECOVERY_BLOCKED"}:break
            await asyncio.sleep(.1)
        assert job.state=="COMPLETED",(job.state,job.last_error,dispatcher.history)
    finally:
        await dispatcher.shutdown()
    # A fresh bridge instance discovers the completed shared job after restart.
    async with AsyncSessionLocal() as db:
        pending=await RaidCombatBridgeService(db).claim_pending()
        assert pending and pending.id==linkage_id
        await db.commit()
        result=await RaidCombatBridgeService(db).execute(linkage_id)
        assert str(result.status)=="COMPLETED",result.last_error_code
        outcome=str(result.outcome)
    replay=await test_client.get(f"/raid-v2/rooms/{room_id}/replay",headers=ah)
    assert replay.status_code==200,replay.text
    assert replay.json()["events"] and replay.json()["checkpoints"]
    async with AsyncSessionLocal() as db:
        ticket=await db.get(FixedBetTicket,bet.json()["id"])
        assert ticket.state==("WON" if outcome=="RAIDERS_VICTORY" else "LOST")
        if outcome=="RAIDERS_VICTORY":
            settlement=await RaidRewardSettlementService(db).settle(linkage_id)
            settlement_id=settlement.id
            await db.commit()
    async with AsyncSessionLocal() as db:
        if outcome=="RAIDERS_VICTORY":
            repeated=await RaidRewardSettlementService(db).settle(linkage_id)
            assert repeated.id==settlement_id
            await db.commit()
            assert await db.scalar(select(func.count()).select_from(RaidRewardSettlement).where(RaidRewardSettlement.room_id==room_id))==1
            assert await db.scalar(select(func.count()).select_from(RaidSettlementEffect).where(RaidSettlementEffect.settlement_id==settlement_id))>0
    rewards=await test_client.get(f"/raid-v2/rooms/{room_id}/rewards",headers=ah)
    assert rewards.status_code==200,rewards.text
    assert rewards.json()["status"] in {"SETTLED","ZERO"}
    continuous=None
    if outcome=="RAIDERS_VICTORY":
        actual_award=await async_session.scalar(select(ItemInstance).where(
            ItemInstance.template_item_id==material.id,ItemInstance.id!=starter_id).order_by(ItemInstance.id))
        assert actual_award and actual_award.owner_user_id in (a,b)
        owner_headers=ah if actual_award.owner_user_id==a else bh
        peer,peer_headers=(b,bh) if actual_award.owner_user_id==a else (a,ah)
        continuous=await _continuous_reward_tail(async_session,test_client,peer,peer_headers,
            actual_award.owner_user_id,owner_headers,sh,
            next(hid for hid,headers in generated if headers==owner_headers),recipe.id,material.id,actual_award.id)
    OUT.mkdir(parents=True,exist_ok=True)
    (OUT/"raid.json").write_text(json.dumps(dict(room_id=room_id,job_id=job_id,linkage_id=linkage_id,
        state=job.state,outcome=outcome,seconds=time.monotonic()-started,max_me_latency_seconds=max(durations),
        worker_history=dispatcher.history,replay=replay.json(),rewards=rewards.json(),
        continuous_api_tail=continuous),default=str),encoding="utf8")


async def _public_message(client_app, headers, ticket, body):
    """Use the ordinary ASGI WebSocket entry, including auth and stored ACK."""
    incoming,outgoing=asyncio.Queue(),asyncio.Queue()
    nonce=str(uuid4())
    query=urlencode(dict(token=headers["Authorization"].split(" ",1)[1],
                         session=ticket,channel="general"))
    scope=dict(type="websocket",asgi={"version":"3.0"},http_version="1.1",
        scheme="ws",path="/ws/live",raw_path=b"/ws/live",query_string=query.encode(),
        root_path="",headers=[],client=("127.0.0.1",12345),server=("testserver",80),subprotocols=[])
    task=asyncio.create_task(client_app(scope,incoming.get,outgoing.put))
    try:
        await incoming.put({"type":"websocket.connect"})
        assert (await asyncio.wait_for(outgoing.get(),10))["type"]=="websocket.accept"
        await incoming.put({"type":"websocket.receive","text":json.dumps(dict(nonce=nonce,text=body))})
        for _ in range(50):
            response=await asyncio.wait_for(outgoing.get(),10)
            assert response["type"]=="websocket.send",response["type"]
            value=json.loads(response.get("text","{}"))
            if value.get("type")=="stored" and value.get("nonce")==nonce:
                return value["id"]
        raise AssertionError("Public message did not receive its durable acknowledgement")
    finally:
        await incoming.put({"type":"websocket.disconnect","code":1000})
        await asyncio.wait_for(task,10)


async def _continuous_reward_tail(db,client,a,ah,b,bh,ch,hero_id,recipe_id,material_id,award_id):
    """Same actual award -> HTTP craft/move/equip/relogin/contact. No mouse input."""
    async def get(path,headers,**params):
        response=await client.get(path,headers=headers,params=params)
        assert response.status_code==200,response.text
        return response.json()
    async def post(path,headers,body=None):
        response=await client.post(path,headers=headers,json=body)
        assert response.status_code==200,response.text
        return response.json()
    grid=await get("/inventory/grid",bh)
    materials=[row["item"] for row in grid["slots"] if row["item"] and row["item"]["id"]==award_id]
    assert sum(row["stack_qty"] for row in materials)==1,"the actual eligible Raid recipient's award"
    inputs=[dict(item_instance_id=row["id"],expected_version=row["version"],quantity=row["stack_qty"]) for row in materials]
    command=dict(recipe_id=recipe_id,inputs=inputs,operation_key=str(uuid4()))
    job=await post("/craft/start",bh,command)
    assert (await post("/craft/start",bh,command))["id"]==job["id"]
    grid=await get("/inventory/grid",bh)
    assert not any(row["item"] and row["item"]["id"]==award_id for row in grid["slots"])
    ready=datetime.fromisoformat(job["ready_at"].replace("Z","+00:00"))
    wait=(ready.replace(tzinfo=timezone.utc)-datetime.now(timezone.utc)).total_seconds()
    assert wait<10
    await asyncio.sleep(max(0,wait)+.05)
    crafted=await post("/craft/finish",bh,{"queue_id":job["id"]})
    physical=crafted["output_item_instance_id"]
    assert physical and (await post("/craft/finish",bh,{"queue_id":job["id"]}))["output_item_instance_id"]==physical
    owner=await get(f"/inventory/ownership/{physical}",bh)
    await post("/inventory/move",bh,dict(item_instance_id=physical,expected_version=owner["version"],warehouse_x=3,warehouse_y=4))
    owner=await get(f"/inventory/ownership/{physical}",bh)
    assert (owner["warehouse_x"],owner["warehouse_y"])==(3,4)
    # Like the Godot client, confirm the item properties that the Warehouse shows.
    shown=next(row["item"] for row in (await get("/inventory/grid",bh))["slots"] if row["item"] and row["item"]["id"]==physical)
    await post("/equipment/",bh,dict(item_instance_id=physical,expected_version=owner["version"],hero_id=hero_id,slot="helmet",
        expected_property_revision=shown["property_revision"],expected_template_revision=shown["template"]["property_revision"]))
    email=(await db.get(User,b)).email
    async def relogin(headers):
        await post("/auth/logout",headers)
        client.cookies.clear()
        tokens=await post("/auth/login",{},dict(login=email,password="continuous-journey-password"))
        fresh={"Authorization":"Bearer "+tokens["access_token"]}
        assert (await get("/auth/me",fresh))["id"]==b
        return fresh
    bh=await relogin(bh)
    equipped=await get(f"/equipment/hero/{hero_id}",bh)
    assert any(row["item_instance_id"]==physical for row in equipped)
    owner=await get(f"/inventory/ownership/{physical}",bh)
    await post("/equipment/unequip",bh,dict(item_instance_id=physical,expected_version=owner["version"],warehouse_x=3,warehouse_y=4))
    bh=await relogin(bh)
    cell=next(row for row in (await get("/inventory/grid",bh))["slots"] if row["slot_index"]==23)
    assert cell["item"]["id"]==physical and cell["item"]["stack_qty"]==1
    bt=(await post("/chat/session",bh))["session"]
    at=(await post("/chat/session",ah))["session"]
    ct=(await post("/chat/session",ch))["session"]
    from app.main import app
    await _public_message(app,ah,at,"Continuous journey public contact discovery")
    name=(await db.get(User,a)).nickname
    assert any(row["id"]==a for row in (await get("/chat/contact-identities",bh,q=name,session=bt))["items"])
    preview="Same rewarded account completed Forge, Warehouse and relogin"
    request=dict(recipient_id=a,preview=preview,nonce=str(uuid4()),session=bt)
    assert (await post("/chat/contact-requests",bh,request))["status"]=="pending"
    pending=next(row for row in (await get("/chat/contact-requests",ah))["items"] if row["sender_id"]==b)
    assert (await post(f"/chat/contact-requests/{pending['id']}/accept",ah))["status"]=="accepted"
    assert any(row["text"]==preview for row in (await get("/chat/live",ah,session=at,channel="private"))["items"])
    assert (await get("/chat/live",ch,session=ct,channel="private"))["items"]==[]
    return dict(scope="API/ASGI WebSocket; no physical Godot mouse input",account_id=b,
        consumed_actual_award_item_instance_id=award_id,
        craft_job_id=job["id"],output_item_instance_id=physical,hero_id=hero_id,
        warehouse_cell=23,quantity=1,equipped_after_relogin=True,
        same_cell_after_unequip_and_second_relogin=True,contact_accepted=True,third_account_private_items=0)
