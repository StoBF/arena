"""Controlled PostgreSQL and native worker experiments. No service state is inferred from logs."""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import platform
import time
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.database.models.hero import Hero, HeroStats
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services.battle_execution.contract import ExecutionPolicy
from app.services.battle_execution.training_compute import digest as wire_digest
from app.services.battle_execution.training_worker import TrainingWorker, LostClaim
from app.services.combat_v2.profile_catalog import digest
from app.services.hero_training import availability, accept
from tests.test_stage3_worker import book_lesson, finish_technical

pytestmark=pytest.mark.asyncio


def evidence(tag,record):
    root=os.environ.get("STAGE31_EVIDENCE_DIRECTORY")
    if not root:
        return
    root=Path(root).resolve()
    assert root.parent==Path(__file__).resolve().parents[2]/"artifacts" and root.name.startswith("stage3_1-")
    p=root/("queue-"+tag+"-"+str(time.time_ns())+".json")
    with p.open("x",encoding="utf-8") as out:
        json.dump(record,out,indent=2,default=str)


async def fixed_lesson(monkeypatch):
    # Repeated, independently admitted runs in TWO disposable databases can
    # compare the same natural ID, name, attributes, profile and sealed protocol.
    monkeypatch.setattr(settings,"ARENA_TRAINING_ENABLED",True)
    async with AsyncSessionLocal.begin() as db:
        name="qa"+uuid4().hex[:12]
        actor=User(username=name,email=name+"@example.com",balance=Decimal("0"))
        db.add(actor)
        await db.flush()
        hero=Hero(name="Recovery",owner_id=actor.id,current_hp=140,hero_generation_level=1,
            primary_role="STRIKER",stats=HeroStats(health=100,stamina=100,defense=10,
                agility=10,vision=10,speed=10,luck=5,willpower=5))
        db.add(hero)
        await db.flush()
        uid,hid=actor.id,hero.id
    async with AsyncSessionLocal.begin() as db:
        offer=await availability(db,uid,hid)
        assert offer["eligible"] and offer["quota"]=="AVAILABLE"
    key=str(uuid4())
    async with AsyncSessionLocal.begin() as db:
        row=await accept(db,uid,hid,offer["offer"]["id"],key)
    return dict(sid=row["id"],uid=uid,hid=hid,offer=offer["offer"]["id"],key=key)


async def lesson_state(params):
    async with AsyncSessionLocal() as db:
        return (await db.execute(text("""select t.state,t.block_index,t.attempts,t.generation,t.last_error,
            i.state as quota,d.state as receipt,d.attempt,t.process_pid,t.report,
            extract(epoch from t.first_started_at-t.created_at)::float8 as waiting,
            extract(epoch from t.finished_at-t.created_at)::float8 as elapsed,
            (select count(*) from training_blocks where session_id=t.id) as blocks,
            (select coalesce(sum(pg_column_size(result)),0) from training_blocks where session_id=t.id) as bytes,
            (select count(*) from hero_activity_claims where hero_id=t.hero_id) as claims,
            (select count(*) from hero_progress_events where hero_id=t.hero_id) as effects,
            (select coalesce(sum(mastery),0) from hero_progress_events where hero_id=t.hero_id) as mastery,
            (select coalesce(sum(battle_xp),0) from hero_progress_events where hero_id=t.hero_id) as xp,
            (select count(*) from service_outbox where operation_id=t.operation_id and event_type='DELIVERED') as deliveries,
            (select count(*) from service_outbox where operation_id=t.operation_id and event_type='FAILED') as failures,
            (select count(*) from wallet_postings where debit_account='user:'||t.owner_id
                or credit_account='user:'||t.owner_id) as postings,
            (select count(*) from wallet_holds where user_id=t.owner_id) as holds
            from training_sessions t join introductory_claims i on i.operation_id=t.operation_id
            join service_deliveries d on d.id=t.operation_id where t.id=:sid"""),params)).mappings().one()


async def checks():
    async with AsyncSessionLocal() as db:
        counts={}
        for view in ("training_reconciliation","hero_progress_reconciliation","wallet_reconciliation",
                     "hero_activity_reconciliation","service_delivery_reconciliation","fatal_case_reconciliation"):
            counts[view]=await db.scalar(text("select count(*) from "+view))
        assert not any(counts.values())
        return counts


async def practice_effects():
    async with AsyncSessionLocal() as db:
        return list((await db.execute(text("""select (select count(*) from combat_execution_jobs),
           (select count(*) from battle_results),(select count(*) from combat_execution_outbox),
           (select count(*) from wallet_postings)"""))).one())


async def _completion(monkeypatch, crash):
    policy=ExecutionPolicy(enabled=True,max_running=1,lease_seconds=45,heartbeat_seconds=2)
    case=await fixed_lesson(monkeypatch)
    before=await practice_effects()
    started=time.perf_counter()
    first=TrainingWorker(AsyncSessionLocal,"qa-initial",policy)
    resumed=TrainingWorker(AsyncSessionLocal,"qa-restart",policy)
    worker=first
    record=dict(crash=crash,started=datetime.now(timezone.utc).isoformat(),host=platform.platform(),
                first=first.metrics,resumed=resumed.metrics,blocks=[],before=before)
    try:
        # Simulate a lost response at the commit boundary by replaying the
        # exact request; the responder must find the same durable session.
        async with AsyncSessionLocal.begin() as db:
            repeated=await accept(db,case["uid"],case["hid"],case["offer"],case["key"])
            assert repeated["id"]==case["sid"]
        stale=None
        while True:
            lease=await worker._claim()
            assert lease and lease.id==case["sid"]
            if crash and lease.generation==2:
                stale=lease
                task=asyncio.create_task(worker._work(lease))
                async def wait_started():
                    while not task.done():
                        now=await lesson_state(case)
                        if now.state=="RUNNING" and now.generation==2:
                            return now
                    raise AssertionError("controlled interrupt did not reach running")
                now=await asyncio.wait_for(wait_started(),30)
                assert now.blocks==now.block_index==1 and worker.process.pid==now.process_pid
                record["killed_owned_pid"]=worker.process.pid
                worker.process.kill()
                await asyncio.wait_for(task,30)
                interrupted=await lesson_state(case)
                record["interrupted"]=dict(interrupted)
                assert interrupted.state=="QUEUED" and interrupted.attempts==1 and interrupted.blocks==1
                await first.shutdown()
                worker=resumed
                continue
            t=time.perf_counter()
            await worker._work(lease)
            now=await lesson_state(case)
            record["blocks"].append([lease.generation,now.block_index,round(time.perf_counter()-t,4),now.state])
            assert now.last_error is None and now.block_index==lease.block_index+1
            if stale is not None:
                with pytest.raises(LostClaim):
                    await first._complete(stale,"0"*64,{})
                record["late_generation_rejected"]=True
                stale=None
            if now.state=="COMPLETED":
                break
            assert now.state=="QUEUED" and now.blocks<128
        # A failed ACK after a terminal commit may not replay payment or write
        # even one block. The same applies to a late error from this attempt.
        with pytest.raises(LostClaim):
            await worker._retry(lease,"test_lost_final_ack")
        with pytest.raises(LostClaim):
            await worker._complete(lease,"0"*64,{})
        final=await lesson_state(case)
        assert final==now
        assert final.blocks==final.block_index==lease.input_json["protocol"]["blocks"]
        assert final.quota=="CONSUMED" and final.receipt=="DELIVERED"
        assert final.deliveries==final.effects==1 and final.mastery==final.report["mastery"]
        assert final.xp==final.claims==final.holds==final.postings==final.failures==0
        async with AsyncSessionLocal() as db:
            rows=(await db.execute(text("""select block_index,generation,result,output_digest from training_blocks
                where session_id=:sid order by block_index"""),case)).all()
            prior=[]
            for i,(index,generation,result,out) in enumerate(rows):
                assert i==index and result["next_block"]==i+1 and wire_digest(result)==out
                assert prior==result["rows"][:len(prior)]
                prior=result["rows"]
            assert digest(prior)==final.report["evidence_digest"]
            artifact=await db.scalar(text("select artifact from hero_policy_versions where session_id=:sid"),case)
            assert result["candidate"]==artifact
            record["hashes"]=dict(snapshot=digest(lease.input_json["snapshot"]),protocol=digest(lease.input_json["protocol"]),
                episodes=digest(prior),policy=digest(artifact),report=digest(final.report),last_block=wire_digest(result))
        record.update(after=await practice_effects(),final=dict(final),lost_accept=True,lost_final=True,
            count=len(prior),elapsed=time.perf_counter()-started,checks=await checks())
        assert record["before"]==record["after"]
    finally:
        await first.shutdown()
        await resumed.shutdown()
        record["stopped"]=all(w.process is None for w in (first,resumed))
        evidence("resume" if crash else "uninterrupted",record)


async def test_uninterrupted(monkeypatch):
    await _completion(monkeypatch,False)


async def test_resume_to_delivery(monkeypatch):
    await _completion(monkeypatch,True)


async def test_exhausted_attempts_release_once(monkeypatch):
    case=await fixed_lesson(monkeypatch)
    before=await practice_effects()
    worker=TrainingWorker(AsyncSessionLocal,"qa-terminal",ExecutionPolicy(enabled=True,max_running=1))
    try:
        for i in range(1,4):
            lease=await worker._claim()
            assert lease.attempts==i and lease.id==case["sid"]
            await worker._retry(lease,"TEST_TERMINAL_FAILURE")
            with pytest.raises(LostClaim):
                await worker._retry(lease,"TEST_DUPLICATE")
        final=await lesson_state(case)
        assert final.state==final.receipt=="FAILED" and final.quota=="RELEASED"
        assert final.failures==1 and final.attempts==3 and final.last_error=="TEST_TERMINAL_FAILURE"
        assert final.blocks==final.claims==final.effects==final.deliveries==final.holds==final.postings==0
        assert before==await practice_effects()
        assert await worker._claim() is None
        evidence("exhausted",dict(final=dict(final),checks=await checks()))
    finally:
        await worker.shutdown()


async def _queue_job(db,client,monkeypatch,policy):
    from app.main import app
    from tests.test_equipment_physical_integrity import headers
    monkeypatch.setattr(app.state,"battle_execution_policy",policy,raising=False)
    monkeypatch.setattr(app.state,"battle_execution_automatic_duels_only",True,raising=False)
    monkeypatch.setattr(settings,"COMBAT_V2_AUTHORITY_MODE","full_authority")
    monkeypatch.setattr(settings,"COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY",False)
    actors=[]
    for side in range(2):
        name="qa"+uuid4().hex[:12]
        actor=User(username=name,email=name+"@example.com",nickname=name,role="user",balance=1000,reserved=0)
        db.add(actor)
        await db.flush()
        hero=Hero(name="Test "+str(side),owner_id=actor.id,current_hp=140,hero_generation_level=1,
            primary_role="STRIKER",stats=HeroStats(health=100,stamina=100,defense=10,
                agility=10,vision=10,speed=10,luck=5,willpower=5))
        db.add(hero)
        await db.flush()
        actors.append((headers(actor.id),hero.id))
    await db.commit()
    (a,left),(b,right)=actors
    async def probe():
        started=time.perf_counter()
        response=await client.get(f"/heroes/{left}/combat-profile?mode=one_v_one",headers=a)
        assert response.status_code==200
        return time.perf_counter()-started
    await probe()
    start=time.perf_counter()
    create=await client.post("/battle/room/create",headers=a,json={"mode":"one_v_one","hero_ids":[left],
        "expected_owner_epochs":{str(left):1}})
    assert create.status_code==200,(create.status_code,str(create.json().get("detail"))[:140])
    rid=create.json()["id"]
    join=await client.post(f"/battle/room/{rid}/join",headers=b,json={"hero_ids":[right],
        "expected_owner_epochs":{str(right):1}})
    assert join.status_code==200,(join.status_code,str(join.json().get("detail"))[:140])
    admission=time.perf_counter()-start
    async with AsyncSessionLocal() as read:
        job=(await read.execute(text("""select job_id,queued_at,eligible_at,source_sha256 from combat_execution_jobs
            where room_id=:r"""),dict(r=rid))).mappings().one()
    return job,probe,admission


async def _row(job_id):
    async with AsyncSessionLocal() as db:
        return (await db.execute(text("""select j.job_id,j.generation,j.attempt_count,j.state,j.last_error,j.queued_at,
            j.eligible_at,a.started_at as lease,j.started_at,j.finished_at,
            extract(epoch from j.eligible_at-j.queued_at)::float8 as match_window_s,
            extract(epoch from a.started_at-j.eligible_at)::float8 as lease_wait_s,
            extract(epoch from j.started_at-a.started_at)::float8 as lease_to_start_s,
            extract(epoch from j.started_at-j.eligible_at)::float8 as eligible_to_start_s,
            extract(epoch from j.started_at-j.queued_at)::float8 as queue_age_s,
            extract(epoch from j.finished_at-j.queued_at)::float8 as completion_s,
            (select count(*) from battle_results b where b.room_id=j.room_id) as results,
            (select count(*) from hero_progress_events where kind='duel' and effect_id=j.battle_uuid) as awards
            from combat_execution_jobs j left join combat_execution_attempts a
            on a.job_id=j.job_id and a.generation=j.generation where j.job_id=:job"""),dict(job=job_id))).mappings().one()


def bench_policy():
    return ExecutionPolicy(enabled=True,max_running=1,max_heavy=1,
        max_queued=settings.AUTOMATIC_DUEL_MAX_QUEUED,lease_seconds=settings.BATTLE_EXECUTION_LEASE_SECONDS,
        heartbeat_seconds=5,prefix_interval_ticks=settings.BATTLE_EXECUTION_PREFIX_INTERVAL_TICKS,
        max_runtime_seconds=settings.BATTLE_EXECUTION_MAX_RUNTIME_SECONDS)


def hold_import(monkeypatch):
    # A quick computer imports before the match is due. The block then starts,
    # and a block which has begun is never preempted. So drop the answer of the
    # real import. The child says nothing more without work: the worker keeps
    # reading its pipe, as during a longer import, until it gives the slot up.
    from app.services.battle_execution import training_worker
    receive=training_worker._frame
    async def frame(stream):
        reply=await receive(stream)
        return await receive(stream) if reply.get("prepared") else reply
    monkeypatch.setattr(training_worker,"_frame",frame)


async def _bench_case(mode,number,async_session,test_client,monkeypatch,native):
    from app.services.battle_execution.dispatcher import Dispatcher
    from app.services.battle_execution.database import DatabaseTarget
    from app.services.battle_execution.store import ExecutionStore
    policy=bench_policy()
    url=async_session.bind.url
    target=DatabaseTarget(url.host,url.port,url.database,url.username)
    monkeypatch.setattr(settings,"ARENA_TRAINING_ENABLED",True)
    monkeypatch.setattr(settings,"ARENA_LEARNED_DODGE_ENABLED",True)
    dispatch=Dispatcher(database_url=url.render_as_string(hide_password=False),database_target=target,policy=policy)
    mixed=mode.startswith("mixed")
    warm=mode.endswith("warm")
    probes=task=None
    record=dict(mode=mode,index=number,native=native,database=target.database,
        utc=datetime.now(timezone.utc).isoformat(),policy=policy.as_dict())
    label="native" if native else "direct"
    try:
        await dispatch.verify()
        practice=dispatch.training
        record["practice"]=practice.metrics
        if mixed or warm:
            case=await book_lesson(monkeypatch)
            if warm:
                preload=await practice._claim()
                assert preload
                await practice._work(preload)
                assert practice.prepared and practice.metrics["blocks"]==1,practice.metrics
                if not mixed:
                    await finish_technical(practice,case,1)
                    await practice._stop()
            if mixed:
                block=await practice._claim()
                assert block and block.id==case["sid"]
        job,probe,record["admission_s"]=await _queue_job(async_session,test_client,monkeypatch,policy)
        record["enqueued"]=dict(job)
        # Match the original adverse ordering. In the second cold mixed
        # sample, exercise an import already in progress, not just late dispatch.
        lead=4 if mixed and not warm and number>3 else 0
        record["lead_s"]=lead
        async def wait_deadline(advance):
            async with AsyncSessionLocal() as db:
                await db.execute(text("""select pg_sleep(greatest(0,extract(epoch from eligible_at-clock_timestamp())-:lead))
                    from combat_execution_jobs where job_id=:job"""),dict(job=job.job_id,lead=advance))
        await wait_deadline(lead)
        if mixed and lead:
            hold_import(monkeypatch)
            task=asyncio.create_task(practice._work(block))
            await wait_deadline(0)
        start=time.perf_counter()
        record["eligibility_observed_ns"]=time.perf_counter_ns()
        async def reads():
            return [await probe() for _ in range(4)]
        probes=asyncio.create_task(reads())
        if mixed:
            if task is None:
                task=asyncio.create_task(practice._work(block))
            # The worker looks for a due match every 0.4 s. Without a limit, one
            # which ignores it would wait half an hour for the held import.
            await asyncio.wait_for(task,60)
            assert practice.process is None and practice.metrics["yields"]==1,practice.metrics
            if lead:
                # The slot was given up during the import, not before or after it.
                assert practice.metrics["launches"]==1,practice.metrics
                assert practice.metrics["imports_s"]==practice.metrics["blocks"]==0,practice.metrics
            assert await practice._claim() is None
        record["handoff_s"]=time.perf_counter()-start
        record["host_before_battle"]=dispatch.host_group.sample()
        assert record["host_before_battle"]["active_processes"]==0
        if native:
            # Real dispatcher, signed isolated job process, heartbeat and settlement.
            await dispatch.tick()
            assert job.job_id in dispatch.active,dict(await _row(job.job_id))
            record["launch_s"]=time.perf_counter()-start
            deadline=time.monotonic()+policy.max_runtime_seconds
            while dispatch.active:
                assert time.monotonic()<deadline
                await asyncio.sleep(.2)
                await dispatch._supervise_active()
            item=dispatch.history[-1]
            record["native_exit"]=item["returncode"]
            record["worker_resources"]=item["final_process_resources"]
            record["native_wall_s"]=item["wall"]
            record["native_peak_bytes"]=max([0]+[s["rss"] for s in item["samples"]])
            record["dispatch_timing"]=dispatch.launch_timings[-1]
            record["claim_timing"]=dispatch.claim_timings[-1]
            status=json.loads(item["stdout"].splitlines()[-1])
            record["worker_metrics"]=status.get("metrics")
            assert item["returncode"]==0 and status.get("committed")
        else:
            async with AsyncSessionLocal.begin() as db:
                lease=await ExecutionStore(db,policy).claim("qa-slot",source_sha256=job.source_sha256)
                assert lease and lease.job_id==job.job_id
            record["claim_commit_s"]=time.perf_counter()-start
            async with AsyncSessionLocal.begin() as db:
                await ExecutionStore(db,policy).start(lease)
            record["eligible_to_start_commit_s"]=time.perf_counter()-start
            async with AsyncSessionLocal.begin() as db:
                await ExecutionStore(db,policy).heartbeat(lease)
            async with AsyncSessionLocal.begin() as db:
                await ExecutionStore(db,policy).fail(lease,"QA_AFTER_START",retryable=False)
        record["api_s"]=await probes
        row=await _row(job.job_id)
        record["sql"]=dict(row)
        assert row.attempt_count==row.generation==1
        # A technical cancellation produces its own canonical receipt, not
        # an empty result table. It must not issue either actor any XP.
        assert (row.state,row.results,row.awards)==(
            ("COMPLETED",1,2) if native else ("TECHNICAL_CANCELLED",1,0))
        if mixed:
            await finish_technical(practice,case,int(warm))
        record.update(checks=await checks(),passed=True)
    finally:
        if probes:
            await asyncio.gather(probes,return_exceptions=True)
        if task:
            await asyncio.gather(task,return_exceptions=True)
        await dispatch.shutdown()
        evidence(label+"-"+str(number)+"-"+mode,record)


ORDER=("idle-cold","mixed-cold","mixed-warm","idle-warm","idle-warm","mixed-warm","mixed-cold","idle-cold")


@pytest.mark.parametrize("index,mode",list(enumerate(ORDER)))
async def test_ready_match_priority(async_session,test_client,monkeypatch,index,mode):
    await _bench_case(mode,index,async_session,test_client,monkeypatch,False)


@pytest.mark.parametrize("index,mode",list(enumerate(ORDER)))
async def test_real_native_duel(async_session,test_client,monkeypatch,index,mode):
    await _bench_case(mode,index,async_session,test_client,monkeypatch,True)
