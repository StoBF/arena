"""Bounded MVP-05 checks using real UNIT PostgreSQL and existing craft authority."""
import asyncio
from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text as text_query
from app.database.session import AsyncSessionLocal
from app.database.models.craft import CraftQueue, CraftInputReservation, CraftOutput, CraftCompletionJournal, CraftedItem, CraftOutbox
from app.database.models.models import Item, ItemInstance, ItemOwnership, InventorySlot
from app.database.models.user import User
from app.services.craft import CraftService
from app.services.crafting_completion import CanonicalCraftingService, CraftCommandError, run_craft_completion_batch
from app.services.item_ownership import ItemOwnershipService
from tests.test_crafting_completion import _fixture
from tests.test_equipment_physical_integrity import headers


async def craft_case(session, user, *, duration=2):
    """Synthetic test-only counterpart of two physical units -> one +1 luck artifact."""
    uid=int(user.id)
    recipe,material,result,first=await _fixture(session,user,duration=duration,quantity=1)
    recipe.drop_chance=0.0
    result.bonus_luck=1
    grant=await ItemOwnershipService(session).create_reward_item(uid,material.id,provenance={"test":"MVP05 physical second unit"})
    await session.commit()
    return dict(user=uid,recipe=int(recipe.id),material=int(material.id),result=int(result.id),
        inputs=[dict(item_instance_id=int(first.id),expected_version=1,quantity=1),dict(item_instance_id=int(grant.item_instance_id),expected_version=1,quantity=1)])


async def snapshot(case, job=None):
    async with AsyncSessionLocal() as session:
        owner=await session.get(User,case["user"])
        inputs=[row["item_instance_id"] for row in case["inputs"]]
        rows=(await session.execute(select(ItemInstance,ItemOwnership).join(ItemOwnership,ItemOwnership.item_instance_id==ItemInstance.id).where(ItemInstance.id.in_(inputs)).order_by(ItemInstance.id))).all()
        value=dict(wallet=(owner.balance,owner.reserved),inputs=[(i.id,i.stack_qty,o.location_type,o.version,o.craft_job_id) for i,o in rows])
        if job is not None:
            q=await session.get(CraftQueue,job)
            value.update(job=(q.id,q.status,q.operation_key,q.attempt_count),reservations=[(r.reserved_item_instance_id,r.quantity,r.state) for r in (await session.scalars(select(CraftInputReservation).where(CraftInputReservation.craft_job_id==job).order_by(CraftInputReservation.id))).all()],
                outputs=[(r.id,r.item_instance_id,r.template_item_id,r.quantity,r.location_type) for r in (await session.scalars(select(CraftOutput).where(CraftOutput.craft_job_id==job))).all()],
                journals=[(r.id,r.operation_key,r.output_count) for r in (await session.scalars(select(CraftCompletionJournal).where(CraftCompletionJournal.craft_job_id==job))).all()],
                histories=[(r.id,r.output_item_instance_id,r.result_item_id) for r in (await session.scalars(select(CraftedItem).where(CraftedItem.source_craft_job_id==job))).all()])
        return value


@pytest.mark.asyncio
async def test_public_two_units_timer_retry_receipt_and_new_intention(async_session,test_user,test_client,monkeypatch):
    case=await craft_case(async_session,test_user)
    now=datetime.utcnow()
    monkeypatch.setattr("app.services.crafting_completion._now",lambda:now)
    key=str(uuid4()); body=dict(recipe_id=case["recipe"],inputs=case["inputs"],operation_key=key)
    response=await test_client.post("/craft/start",headers=headers(case["user"]),json=body)
    assert response.status_code==200,response.text
    row=response.json(); job=row["id"]
    assert row["operation_key"]==key and row["status"]=="IN_PROGRESS"
    assert datetime.fromisoformat(row["completes_at"])-datetime.fromisoformat(row["started_at"])==timedelta(seconds=2)
    reserved=await snapshot(case,job)
    assert [r[2] for r in reserved["inputs"]]==["CRAFT_RESERVED","CRAFT_RESERVED"] and all(r[2]=="RESERVED" for r in reserved["reservations"])
    async with AsyncSessionLocal() as session:
        assert not await CraftService(session).can_craft(case["user"],case["recipe"])
    repeat=await test_client.post("/craft/start",headers=headers(case["user"]),json=body)
    assert repeat.status_code==200 and repeat.json()["id"]==job and await snapshot(case,job)==reserved
    queued=await test_client.get("/craft/queue",headers=headers(case["user"]))
    assert sum(r["operation_key"]==key and r["id"]==job for r in queued.json())==1
    forged=dict(queue_id=job,user_id=999999,result_item_id=999999,quantity=99,now="2099-01-01T00:00:00")
    early=await test_client.post("/craft/finish",headers=headers(case["user"]),json=forged)
    assert early.status_code==409 and early.json()["detail"]["code"]=="CRAFT_JOB_NOT_READY"
    assert await snapshot(case,job)==reserved
    foreign=await test_client.post("/craft/finish",headers=headers(case["user"]+100000),json=dict(queue_id=job))
    assert foreign.status_code in {400,401,403,404} and await snapshot(case,job)==reserved
    monkeypatch.setattr("app.services.crafting_completion._now",lambda:now+timedelta(seconds=3))
    finish=await test_client.post("/craft/finish",headers=headers(case["user"]),json=dict(queue_id=job))
    assert finish.status_code==200,finish.text
    crafted=finish.json(); assert crafted["source_craft_job_id"]==job and crafted["result_item_id"]==case["result"]
    done=await snapshot(case,job)
    assert all(r[2]=="CONSUMED" for r in done["inputs"]) and all(r[2]=="CONSUMED" for r in done["reservations"])
    assert len(done["outputs"])==len(done["journals"])==len(done["histories"])==1 and done["outputs"][0][1]==crafted["output_item_instance_id"]
    assert done["wallet"]==reserved["wallet"]==(Decimal("1000.00"),Decimal("0.00"))
    assert (await test_client.post("/craft/finish",headers=headers(case["user"]),json=dict(queue_id=job))).json()["id"]==crafted["id"]
    assert (await test_client.post("/craft/start",headers=headers(case["user"]),json=body)).json()["id"]==job
    assert await snapshot(case,job)==done
    second=await test_client.post("/craft/start",headers=headers(case["user"]),json=dict(body,operation_key=str(uuid4())))
    assert second.status_code==409 and await snapshot(case,job)==done
    fresh=[]
    async with AsyncSessionLocal() as session:
        for _ in range(2):
            grant=await ItemOwnershipService(session).create_reward_item(case["user"],case["material"],provenance={"test":"second intentional craft"})
            fresh.append(dict(item_instance_id=grant.item_instance_id,expected_version=grant.version,quantity=1))
        await session.commit()
    intentional=await test_client.post("/craft/start",headers=headers(case["user"]),json=dict(body,inputs=fresh,operation_key=str(uuid4())))
    assert intentional.status_code==200 and intentional.json()["id"]!=job
    cancelled=await test_client.post("/craft/cancel",headers=headers(case["user"]),json=dict(queue_id=intentional.json()["id"]))
    assert cancelled.status_code==200 and cancelled.json()["status"]=="CANCELLED"


@pytest.mark.asyncio
@pytest.mark.parametrize("same_key",[True,False])
async def test_two_starts_compete_for_same_remaining_inputs(async_session,test_user,same_key):
    case=await craft_case(async_session,test_user,duration=100)
    key=str(uuid4())
    async def start(k):
        async with AsyncSessionLocal() as session:
            try:
                row=await CraftService(session).start_craft(case["user"],case["recipe"],case["inputs"],operation_key=k)
                await session.commit(); return ("ok",int(row.id))
            except CraftCommandError as exc:
                await session.rollback(); return (exc.code,None)
    outcomes=await asyncio.gather(start(key),start(key if same_key else str(uuid4())))
    successes=[r[1] for r in outcomes if r[0]=="ok"]
    assert len(successes)==(2 if same_key else 1),outcomes
    assert len(set(successes))==1
    job=successes[0]; value=await snapshot(case,job)
    assert len(value["reservations"])==2 and not value["outputs"]
    async with AsyncSessionLocal() as session:
        await CraftService(session).cancel_craft(case["user"],job); await session.commit()


@pytest.mark.asyncio
async def test_cancel_and_committed_recipe_snapshot_survive_catalog_change(async_session,test_user):
    case=await craft_case(async_session,test_user,duration=100)
    async with AsyncSessionLocal() as session:
        q=await CraftService(session).start_craft(case["user"],case["recipe"],case["inputs"],operation_key=str(uuid4())); job=int(q.id); ready=q.completes_at
        await session.commit()
    async with AsyncSessionLocal() as session:
        from app.database.models.craft import CraftRecipe,CraftRecipeResource
        recipe=await session.get(CraftRecipe,case["recipe"]); recipe.craft_time_sec=9999; recipe.grade=2; recipe.result_item_id=case["material"]
        req=await session.scalar(select(CraftRecipeResource).where(CraftRecipeResource.recipe_id==case["recipe"])); req.quantity=99
        await session.commit()
    async with AsyncSessionLocal() as session:
        item=await CraftService(session).finish_craft(case["user"],job,now=ready+timedelta(seconds=1)); await session.commit()
        assert item.result_item_id==case["result"] and item.grade==1
    assert all(r[2]=="CONSUMED" for r in (await snapshot(case,job))["inputs"])


@pytest.mark.asyncio
async def test_precommit_output_failure_rolls_back_then_same_job_retry(async_session,test_user,monkeypatch):
    case=await craft_case(async_session,test_user,duration=0)
    async with AsyncSessionLocal() as session:
        q=await CraftService(session).start_craft(case["user"],case["recipe"],case["inputs"],operation_key=str(uuid4())); job=int(q.id); await session.commit()
    original=CanonicalCraftingService._materialize_output
    async def fail_after_create(self,*args,**kwargs):
        await original(self,*args,**kwargs)
        raise RuntimeError("TEST ONLY after output flush before commit")
    monkeypatch.setattr(CanonicalCraftingService,"_materialize_output",fail_after_create)
    async with AsyncSessionLocal() as session:
        with pytest.raises(CraftCommandError) as exc: await CraftService(session).finish_craft(case["user"],job)
        assert exc.value.code=="CRAFT_COMPLETION_FAILED"
    failed=await snapshot(case,job)
    assert failed["job"][1]=="FAILED_RETRYABLE" and all(r[2]=="CRAFT_RESERVED" for r in failed["inputs"])
    assert not failed["outputs"] and not failed["journals"] and not failed["histories"]
    monkeypatch.setattr(CanonicalCraftingService,"_materialize_output",original)
    async with AsyncSessionLocal() as session:
        item=await CraftService(session).retry_craft(case["user"],job); await session.commit(); output=int(item.output_item_instance_id)
    done=await snapshot(case,job)
    assert len(done["outputs"])==len(done["journals"])==len(done["histories"])==1 and done["outputs"][0][1]==output
    assert all(r[2]=="CONSUMED" for r in done["inputs"]) and done["wallet"]==failed["wallet"]


@pytest.mark.asyncio
async def test_full_warehouse_completion_is_recoverable_single_output(async_session,test_user,test_client):
    case=await craft_case(async_session,test_user,duration=0)
    async with AsyncSessionLocal() as session:
        q=await CraftService(session).start_craft(case["user"],case["recipe"],case["inputs"],operation_key=str(uuid4())); job=int(q.id)
        for _ in range(100): await ItemOwnershipService(session).create_reward_item(case["user"],case["result"],provenance={"test":"full warehouse"})
        await session.commit()
    async with AsyncSessionLocal() as session:
        item=await CraftService(session).finish_craft(case["user"],job); output=int(item.output_item_instance_id); await session.commit()
    done=await snapshot(case,job); assert done["outputs"][0][4]=="OVERFLOW"
    async with AsyncSessionLocal() as session:
        owner=await session.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id==output))
        assert owner.owner_user_id==case["user"] and owner.location_type=="WAREHOUSE" and owner.warehouse_x is None and owner.version==1
        again=await CraftService(session).finish_craft(case["user"],job); assert again.output_item_instance_id==output
        await session.commit()
    assert await snapshot(case,job)==done
    overflow=await test_client.get("/inventory/overflow",headers=headers(case["user"]))
    assert overflow.status_code==200 and sum(r["item_instance_id"]==output for r in overflow.json())==1
    from tests.test_mvp_physical_trading import hero
    from app.services.equipment import EquipmentService
    async with AsyncSessionLocal() as session:
        filler=await session.scalar(select(InventorySlot.item_instance_id).where(InventorySlot.user_id==case["user"],InventorySlot.slot_index==0))
        hero_id=await hero(session,case["user"])
        # craft_case deliberately changed bonus_luck after creating the template.
        revision=await session.scalar(select(Item.property_revision).where(Item.id==case["result"]))
        await EquipmentService(session).equip_item_instance(
            hero_id,case["user"],filler,"artifact",1,expected_template_revision=revision)
        await session.commit()
    moved=await test_client.post("/inventory/move",headers=headers(case["user"]),json=dict(item_instance_id=output,expected_version=1,warehouse_x=0,warehouse_y=0))
    assert moved.status_code==200,moved.text
    async with AsyncSessionLocal() as session:
        owner=await session.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id==output))
        assert (owner.warehouse_x,owner.warehouse_y,owner.version)==(0,0,2)
        again=await CraftService(session).finish_craft(case["user"],job)
        assert again.output_item_instance_id==output
        await session.commit()
    assert await snapshot(case,job)==done


@pytest.mark.asyncio
async def test_two_finish_calls_and_actual_worker_create_one_completion(async_session,test_user,monkeypatch):
    case=await craft_case(async_session,test_user,duration=0)
    async with AsyncSessionLocal() as session:
        q=await CraftService(session).start_craft(case["user"],case["recipe"],case["inputs"],operation_key=str(uuid4())); job=int(q.id); await session.commit()
    entered,release=asyncio.Event(),asyncio.Event()
    original=CanonicalCraftingService._materialize_output
    async def hold_output(self,queue,*args,**kwargs):
        if int(queue.id)==job:
            entered.set()
            await asyncio.wait_for(release.wait(),10)
        return await original(self,queue,*args,**kwargs)
    monkeypatch.setattr(CanonicalCraftingService,"_materialize_output",hold_output)
    pids=[]
    async def finish():
        async with AsyncSessionLocal() as session:
            pids.append(await session.scalar(text_query("SELECT pg_backend_pid()")))
            item=await CraftService(session).finish_craft(case["user"],job); await session.commit(); return int(item.output_item_instance_id)
    async def worker():
        async with AsyncSessionLocal() as session: return await run_craft_completion_batch(session,batch_size=100,worker_id="mvp05-focused")
    worker_task=asyncio.create_task(worker())
    await asyncio.wait_for(entered.wait(),10)
    tasks=[asyncio.create_task(finish()),asyncio.create_task(finish())]
    try:
        waiting=0
        for _ in range(100):
            async with AsyncSessionLocal() as observer:
                waiting=await observer.scalar(text_query("SELECT count(*) FROM pg_stat_activity WHERE pid=ANY(:pids) AND wait_event_type='Lock'"),dict(pids=pids)) if pids else 0
            if waiting==2: break
            await asyncio.sleep(0.02)
        assert waiting==2,"Both real finish transactions must wait on worker-owned queue row lock"
    finally:
        release.set()
        first,second,work=await asyncio.gather(*tasks,worker_task)
    assert first==second
    result=await snapshot(case,job)
    assert result["job"][1]=="COMPLETED" and len(result["outputs"])==len(result["journals"])==len(result["histories"])==1
