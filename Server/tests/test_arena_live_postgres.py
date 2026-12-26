"""Production HTTP/SQL checks, only using the project's guarded disposable PG fixture."""
import asyncio
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.core.config import settings
from app.database.models.combat_execution import CombatExecutionJob
from app.database.session import AsyncSessionLocal
from app.main import app
from app.services import arena_policy
from app.services.battle_execution.contract import ExecutionPolicy, checksum, validate_contract
from tests.test_combat_v2_hardening import _user, _hero
from tests.test_equipment_physical_integrity import headers
from tests.test_stage2_consent import arena_case, view, vote

pytestmark = pytest.mark.asyncio


def configure(monkeypatch):
    monkeypatch.setattr(settings, "ARENA_TACTICAL_POLICY", arena_policy.VERSION)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", "")
    monkeypatch.setattr(app.state, "battle_execution_policy", ExecutionPolicy(enabled=True), raising=False)
    monkeypatch.setattr(app.state, "battle_execution_automatic_duels_only", False, raising=False)


async def players(db):
    result=[]
    for _ in range(2):
        user=await _user(db, "arena_"+uuid4().hex[:8])
        hero=await _hero(db, owner_id=user.id, name=uuid4().hex[:8])
        result.append((user.id, hero.id))
    await db.commit()
    return result


async def assert_frozen(room_id, stances):
    async with AsyncSessionLocal() as db:
        [job]=(await db.scalars(select(CombatExecutionJob).where(CombatExecutionJob.room_id == room_id))).all()
        assert job.state=="QUEUED" and checksum(job.payload)==job.input_checksum
        validate_contract(job.payload)
        assert job.payload["arena_policy"]["version"]==arena_policy.VERSION
        assert {a["hero_id"]:a["order_stance"] for a in job.payload["initial_state"]["participants"]}==stances
        return job.job_id


async def cancel(client,room_id,uid):
    r=await client.post(f"/battle/room/{room_id}/cancel-execution",headers=headers(uid),json={})
    assert r.status_code==200,r.text
    async with AsyncSessionLocal() as db:
        assert await db.scalar(text(
            "SELECT count(*) FROM hero_activity_claims WHERE kind='room' AND operation_id=:r"
        ),{"r":str(room_id)})==0
        assert await db.scalar(text("select count(*) from wallet_reconciliation"))==0


async def test_two_queue_tickets_auto_admit_once_with_distinct_orders(async_session,test_client,monkeypatch):
    configure(monkeypatch)
    (a,h1),(b,h2)=await players(async_session)
    url="/battle/queue/submit"
    body=dict(hero_id=h1,expected_owner_epoch=1,operation_key=str(uuid4()),arena_approach="protect")
    before=await test_client.post(url,headers=headers(a),json=body)
    assert before.status_code==200,before.text
    async def lookup(actor, operation):
        response=await test_client.get("/battle/queue/operation/"+operation["operation_key"], headers=headers(actor))
        assert response.status_code==200,response.text
        return response.json()
    waiting=await lookup(a,body)
    assert waiting==dict(state="WAITING",queue_id=before.json()["queue_id"],hero_id=h1)
    assert await lookup(b,body)==dict(state="PENDING",queue_id=None,hero_id=None)
    options=await test_client.get("/battle/arena-options",headers=headers(a))
    assert options.status_code==200,options.text
    [own]=options.json()["roster"]
    assert own["id"]==h1 and own["owner_epoch"]==1 and own["owner_id"]==a
    assert own["activity"]=="queue" and not own["available_for_gameplay"]
    assert (await test_client.post(url,headers=headers(a),json=dict(body,arena_approach="pressure"))).status_code==409
    other=dict(hero_id=h2,expected_owner_epoch=1,operation_key=str(uuid4()),arena_approach="pressure")
    first,again=await asyncio.gather(*(test_client.post(url,headers=headers(b),json=other) for _ in range(2)))
    assert first.status_code==again.status_code==200,[first.text,again.text]
    assert first.json()==again.json()
    rid=first.json()["matched_room_id"]
    # Neither a lost response nor an exact replay of either submit can
    # change the earlier actor's receipt or point them at a later room.
    assert await lookup(a,body)==dict(waiting,state="ASSIGNED",room_id=rid)
    assert await lookup(b,other)==dict(state="ASSIGNED",queue_id=first.json()["queue_id"],hero_id=h2,room_id=rid)
    assert (await test_client.post(url,headers=headers(a),json=body)).json()==before.json()
    await assert_frozen(rid,{h1:"defense",h2:"attack"})
    cancelled=await test_client.post("/battle/queue/cancel",headers=headers(a),json={"queue_id":before.json()["queue_id"]})
    assert cancelled.json()["cancelled_count"]==0
    await cancel(test_client,rid,a)
    assert await lookup(a,body)==dict(waiting,state="ASSIGNED",room_id=rid)
    [released]=(await test_client.get("/battle/arena-options",headers=headers(a))).json()["roster"]
    assert released["activity"] is None and released["available_for_gameplay"]


async def test_queue_operation_assignment_vs_cancellation(async_session,test_client,monkeypatch):
    configure(monkeypatch)
    (a,h1),(b,h2)=await players(async_session)
    base="/battle/queue"
    one=dict(hero_id=h1,expected_owner_epoch=1,operation_key=str(uuid4()))
    two=dict(hero_id=h2,expected_owner_epoch=1,operation_key=str(uuid4()))
    entry=await test_client.post(base+"/submit",headers=headers(a),json=one)
    assert entry.status_code==200,entry.text
    q=entry.json()["queue_id"]
    async def status(actor,body):
        response=await test_client.get(base+"/operation/"+body["operation_key"],headers=headers(actor))
        assert response.status_code==200,response.text
        return response.json()
    stopped,matched,observed=await asyncio.gather(
        test_client.post(base+"/cancel",headers=headers(a),json={"queue_id":q}),
        test_client.post(base+"/submit",headers=headers(b),json=two), status(a,one))
    assert stopped.status_code==matched.status_code==200
    finished=await status(a,one)
    assert observed["state"] in ("WAITING",finished["state"])
    assert finished["queue_id"]==q and finished["hero_id"]==h1
    if stopped.json()["cancelled_count"]:
        assert finished["state"]=="CANCELLED" and "room_id" not in finished
        assert (await status(b,two))["state"]=="WAITING"
        response=await test_client.post(base+"/cancel",headers=headers(b),json={"queue_id":matched.json()["queue_id"]})
        assert response.json()["cancelled_count"]==1
    else:
        assert finished["state"]=="ASSIGNED"
        assert finished["room_id"]==(await status(b,two))["room_id"]==matched.json()["matched_room_id"]
        await cancel(test_client,finished["room_id"],a)


async def test_join_retries_do_not_replace_frozen_orders(async_session,test_client,monkeypatch):
    configure(monkeypatch)
    (a,h1),(b,h2)=await players(async_session)
    def body(h,p):return dict(hero_ids=[h],expected_owner_epochs={str(h):1},arena_approach=p)
    reply=await test_client.post("/battle/room/create",headers=headers(a),json=body(h1,"pressure"))
    assert reply.status_code==200,reply.text
    rid=reply.json()["id"]
    path=f"/battle/room/{rid}/join"
    ids=[]
    for _ in range(2):
        join=await test_client.post(path,headers=headers(b),json=body(h2,"protect"))
        assert join.status_code==200,join.text
        assert join.json()["arena_approaches"]=={str(h2):"protect"}
        ids.append(join.json()["execution"]["job_id"])
    assert ids[0]==ids[1]==await assert_frozen(rid,{h1:"attack",h2:"defense"})
    assert (await test_client.post(path,headers=headers(b),json=body(h2,"pressure"))).status_code==409
    await cancel(test_client,rid,a)


async def test_edited_order_invalidates_pending_ready_and_hides_targets(async_session,test_client,monkeypatch):
    configure(monkeypatch)
    url,uid,enemy,heroes=await arena_case(async_session)
    old,_=await view(test_client,url,uid)
    hid=heroes[0][0]
    target=str(heroes[1][1])
    order=await test_client.post(url+"/order",headers=headers(uid),json={
        "hero_id":hid,"stance":"defense","primary_action":"basic_attack","primary_target":target})
    assert order.status_code==200,order.text
    fresh,ready=await view(test_client,url,uid)
    assert not ready and fresh!=old
    expired=await vote(test_client,url,uid,True,old)
    assert expired.status_code==409 and expired.json()["detail"]["code"]=="READINESS_STALE"
    view_enemy=(await test_client.get(url,headers=headers(enemy))).json()
    assert next(row for row in view_enemy["orders"] if row["hero_id"]==hid)=={"hero_id":hid,"stance":"defense"}
    assert (await vote(test_client,url,uid,True,fresh)).status_code==200
    token,_=await view(test_client,url,uid)
    assert (await vote(test_client,url,uid,False,token)).status_code==200
    assert (await vote(test_client,url,uid,True,token)).status_code==409
    assert (await test_client.post(url+"/cancel",headers=headers(uid),json={})).status_code==200
