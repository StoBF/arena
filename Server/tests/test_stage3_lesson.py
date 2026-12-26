"""The lesson's actual transaction boundaries. The ASGI client does not start a dispatcher."""
import asyncio
from decimal import Decimal
import os
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.core.config import settings
from app.database.models.user import User
from app.database.models.hero import Hero, HeroStats
from app.database.session import AsyncSessionLocal
from app.services import hero_training
from app.services.battle_execution.training_worker import TrainingWorker, LostClaim
from app.services.battle_execution.contract import ExecutionPolicy
from tests.test_equipment_physical_integrity import headers

pytestmark=pytest.mark.asyncio


async def actors(db):
    nickname='A'+uuid4().hex[:12]
    account=User(username=nickname,email=nickname+'@example.com',balance=Decimal(0))
    db.add(account)
    await db.flush()
    heroes=[Hero(owner_id=account.id,name='QA learner',primary_role='STRIKER',
        current_hp=140,hero_generation_level=1,stats=HeroStats(health=100,stamina=100,
        defense=10,vision=10,speed=10,agility=10,luck=5,willpower=5)) for _ in range(2)]
    db.add_all(heroes)
    await db.commit()
    return account.id,heroes[0].id,heroes[1].id


def intent(uid,key):
    return {**headers(uid),"Idempotency-Key":key}


async def details(client,uid,hid):
    response=await client.get(f"/heroes/{hid}/training", headers=headers(uid))
    assert response.status_code==200,response.text[:180]
    return response.json()


async def claim(client,uid,hid,offer,key):
    return await client.post(f"/heroes/{hid}/training/accept",headers=intent(uid,key),json={"offer_id":offer})


async def verify_zero(uid):
    async with AsyncSessionLocal() as db:
        user=await db.get(User,uid)
        assert user.balance==user.reserved==0
        assert not await db.scalar(text("select count(*) from wallet_postings where debit_account=:a or credit_account=:a"),
                                   {"a":"user:"+str(uid)})
        assert not await db.scalar(text("select count(*) from wallet_holds where user_id=:u"),{"u":uid})
        assert not await db.scalar(text("select count(*) from hero_activity_claims where owner_id=:u and kind='practice'"),{"u":uid})
        for view in ("wallet_reconciliation","hero_activity_reconciliation","service_delivery_reconciliation",
                     "fatal_case_reconciliation","training_reconciliation","hero_progress_reconciliation"):
            assert not await db.scalar(text("select count(*) from "+view)),view


async def test_expired_after_first_start_releases_exact_equipment(async_session,test_client,monkeypatch):
    """Use a real absolute source window, two worker attempts and a fresh reader."""
    from datetime import timedelta
    from types import SimpleNamespace
    from app.services.item_ownership import ItemOwnershipService
    from app.services.equipment import EquipmentService
    from tests.test_equipment_physical_integrity import setup,equip,ownership
    monkeypatch.setattr(settings,"ARENA_TRAINING_ENABLED",True)
    uid,hid,template,replacement=await setup(async_session,complete_grid=False)
    hero=await async_session.get(Hero,hid)
    hero.current_hp=140
    async_session.add(HeroStats(hero_id=hid,health=100,stamina=100,vision=10,agility=10))
    now=await async_session.scalar(text("select clock_timestamp()"))
    end=now+timedelta(seconds=20)
    grant=await ItemOwnershipService(async_session).create_reward_item(uid,template,
        provenance={"source_window_v1":{"valid_from":now.isoformat(),"valid_until":end.isoformat()}})
    await async_session.commit()
    iid=grant.item_instance_id
    await EquipmentService(async_session).equip_item_instance(hid,uid,iid,"helmet",grant.version)
    await async_session.commit()
    offer=await details(test_client,uid,hid)
    assert offer["sources"][0]["item_instance_id"]==iid
    sid=(await claim(test_client,uid,hid,offer["offer"]["id"],str(uuid4()))).json()["id"]
    worker=TrainingWorker(AsyncSessionLocal,"qa-expiry",ExecutionPolicy(enabled=True))
    first=await worker._claim()
    assert first.id==sid and await worker._start(first,SimpleNamespace(pid=os.getpid()))
    assert (await equip(test_client,uid,hid,replacement)).status_code in (400,409)
    await worker._retry(first,"test_before_expiry")
    async with AsyncSessionLocal() as db:
        remaining=(end-await db.scalar(text("select clock_timestamp()"))).total_seconds()
    await asyncio.sleep(max(0,remaining)+0.05)
    second=await worker._claim()
    assert second.id==sid and second.generation>first.generation
    assert not await worker._start(second,SimpleNamespace(pid=os.getpid()))
    await worker.shutdown()
    state=await details(test_client,uid,hid)
    assert state["reason"]=="source_invalid" and state["quota"]=="AVAILABLE" and not state["eligible"]
    assert state["session"]["state"]=="FAILED" and not state["session"]["report"]
    async with AsyncSessionLocal() as db:
        assert (await ownership(db,iid)).location_type=="EQUIPPED"
        assert (await ownership(db,iid)).version==offer["sources"][0]["ownership_version"]
        assert not await db.scalar(text("select 1 from hero_activity_claims where hero_id=:h"),{"h":hid})
        assert not await db.scalar(text("select 1 from hero_progress_events where hero_id=:h"),{"h":hid})
        assert not await db.scalar(text("select 1 from training_reconciliation"))


async def test_duel_effect_identity_repeat_limit_and_failed_boundary(async_session,monkeypatch):
    """Controlled settlement adapter; literal matches are covered by the live journey."""
    from types import SimpleNamespace
    from fastapi import HTTPException
    monkeypatch.setattr(settings,"ARENA_LEARNED_DODGE_ENABLED",True)
    a,h,_=await actors(async_session)
    b,k,_=await actors(async_session)
    seats={str(i):dict(owner=u,epoch=1,revision=0) for i,u in ((h,a),(k,b))}
    pinned=dict(actors=seats,xp=1,cooldown_hours=24,daily_cap=5)
    job=SimpleNamespace(payload={"duel_learning":pinned},room_id=1,battle_uuid=str(uuid4()),
                        input_checksum="0"*64,generation=1)
    for battle in (job.battle_uuid,job.battle_uuid,str(uuid4())):
        job.battle_uuid=battle
        async with AsyncSessionLocal.begin() as db:
            await hero_training.settle_duel(db,job,{})
    async with AsyncSessionLocal() as db:
        for i in (h,k):
            events=(await db.execute(text("""select seq,battle_xp from hero_progress_events
                   where hero_id=:h order by seq"""),{"h":i})).all()
            assert events==[(1,1),(2,0)] and await hero_training.listing_boundary(db,i)==2
        # Simulate incomplete projection only within this transaction; no corrupt commit.
        await db.execute(text("update hero_progress set last_applied=1 where hero_id=:h"),{"h":h})
        with pytest.raises(HTTPException) as blocked:
            await hero_training.listing_boundary(db,h)
        assert blocked.value.detail["code"]=="HERO_PROGRESS_PENDING"
        await db.rollback()
    async with AsyncSessionLocal() as db:
        assert await hero_training.listing_boundary(db,h)==2
        assert not await db.scalar(text("select 1 from hero_progress_reconciliation"))


async def test_off_and_invalid_undeclared_or_changed_offer(async_session,test_client,monkeypatch):
    user,hid,_=await actors(async_session)
    monkeypatch.setattr(settings,"ARENA_TRAINING_ENABLED",False)
    state=await details(test_client,user,hid)
    assert not state["enabled"] and not state["offer"]
    assert (await claim(test_client,user,hid,str(uuid4()),str(uuid4()))).status_code==403
    monkeypatch.setattr(settings,"ARENA_TRAINING_ENABLED",True)
    offer=(await details(test_client,user,hid))["offer"]["id"]
    forged=await test_client.post(f"/heroes/{hid}/training/accept",headers=intent(user,str(uuid4())),
                                   json={"offer_id":offer,"price":0,"bot_id":4,"target":"raid"})
    assert forged.status_code==422
    assert (await claim(test_client,user,hid,str(uuid4()),str(uuid4()))).status_code==409
    await async_session.execute(text("UPDATE heroes SET name='Renamed' WHERE id=:h"),{"h":hid})
    await async_session.commit()
    assert (await claim(test_client,user,hid,offer,str(uuid4()))).status_code==409
    assert (await details(test_client,user,hid))["quota"]=="AVAILABLE"
    await verify_zero(user)


async def test_competing_free_heroes_cancel_lost_response_and_privacy(async_session,test_client,monkeypatch):
    monkeypatch.setattr(settings,"ARENA_TRAINING_ENABLED",True)
    uid,h1,h2=await actors(async_session)
    outsider,*_=await actors(async_session)
    offers=[(await details(test_client,uid,h))["offer"]["id"] for h in (h1,h2)]
    keys=[str(uuid4()),str(uuid4())]
    sync=asyncio.Barrier(2)
    async def enter(i):
        await sync.wait()
        return await claim(test_client,uid,(h1,h2)[i],offers[i],keys[i])
    pair=await asyncio.wait_for(asyncio.gather(enter(0),enter(1)),30)
    assert sorted(x.status_code for x in pair)==[200,409]
    i=next(i for i,x in enumerate(pair) if x.status_code==200)
    hid=(h1,h2)[i]
    sid=pair[i].json()["id"]
    assert (await claim(test_client,uid,hid,offers[i],keys[i])).json()==pair[i].json()
    assert (await claim(test_client,uid,hid,offers[1-i],keys[i])).status_code==409
    assert (await test_client.get("/training/"+sid,headers=headers(outsider))).status_code==404
    assert (await test_client.post("/training/"+sid+"/cancel",json={},headers=headers(outsider))).status_code==404
    assert (await test_client.delete(f"/heroes/{hid}",headers=headers(uid))).status_code in (400,409)
    assert (await test_client.post("/auctions/lots",headers=headers(uid),json={
        "hero_id":hid,"starting_price":"5.00","duration":4})).status_code in (400,409)
    assert (await test_client.post("/battle/queue/submit",headers=headers(uid),json={"hero_id":hid})).status_code in (400,409)
    assert (await test_client.post(f"/heroes/{hid}/heal",headers=headers(uid),json={})).status_code in (400,409)
    assert (await test_client.post(f"/heroes/{hid}/training/policy",headers=intent(uid,str(uuid4())),
        json={"revision":0,"owner_epoch":1})).status_code==409
    async with AsyncSessionLocal() as db:
        assert not await db.scalar(text("select count(*) from hero_activity_claims where hero_id=:h"),{"h":(h1,h2)[1-i]})
    for _ in range(2):
        result=await test_client.post("/training/"+sid+"/cancel",headers=headers(uid),json={})
        assert result.json()["state"]=="CANCELLED"
    assert (await details(test_client,uid,hid))["quota"]=="AVAILABLE"
    assert (await claim(test_client,uid,hid,offers[i],str(uuid4()))).status_code==409
    assert (await claim(test_client,uid,hid,offers[i],keys[i])).json()["state"]=="CANCELLED"
    async with AsyncSessionLocal() as db:
        assert await db.scalar(text("""SELECT count(*) FROM service_outbox o JOIN training_sessions t ON
             t.operation_id=o.operation_id WHERE t.id=:s AND o.event_type='CANCELLED'"""),{"s":sid})==1
    await verify_zero(uid)


@pytest.mark.parametrize("disposition",["cancel_leased","no_coverage","invalid_source"])
async def test_undelivered_and_late_worker(async_session,test_client,monkeypatch,disposition):
    monkeypatch.setattr(settings,"ARENA_TRAINING_ENABLED",True)
    uid,hid,_=await actors(async_session)
    offer=(await details(test_client,uid,hid))["offer"]["id"]
    sid=(await claim(test_client,uid,hid,offer,str(uuid4()))).json()["id"]
    worker=TrainingWorker(AsyncSessionLocal,"qa-worker",ExecutionPolicy(enabled=True))
    lease=await worker._claim()
    assert lease.id==sid
    if disposition=="cancel_leased":
        result=await test_client.post("/training/"+sid+"/cancel",headers=headers(uid),json={})
        assert result.status_code==200 and result.json()["state"]=="CANCELLED"
    elif disposition=="invalid_source":
        # Integrity guard: no new authority may be fabricated on retry.
        async with AsyncSessionLocal() as db:
            from sqlalchemy.exc import IntegrityError
            with pytest.raises(IntegrityError):
                await db.execute(text("UPDATE training_sessions SET input_json='{}' WHERE id=:id"),{"id":sid})
            await db.rollback()
        await worker._retry(lease,"test_abandonment")
        await test_client.post("/training/"+sid+"/cancel",headers=headers(uid),json={})
    else:
        # Controlled empty result at the supervisor boundary; real SQL and
        # service callbacks, no suggestion that this fixture is a CPU worker.
        from types import SimpleNamespace
        assert await worker._start(lease,SimpleNamespace(pid=os.getpid()))
        assert (await test_client.post("/training/"+sid+"/cancel",headers=headers(uid),json={})).status_code==409
        await worker._complete(lease,"0"*64,dict(complete=True,next_block=1,report={"delivered":False}))
        session=(await test_client.get("/training/"+sid,headers=headers(uid))).json()
        assert session["state"]=="FAILED" and session["report"] is None
    with pytest.raises(LostClaim):
        await worker._retry(lease,"late")
    await worker.shutdown()
    assert (await details(test_client,uid,hid))["quota"]=="AVAILABLE"
    await verify_zero(uid)
