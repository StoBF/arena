"""Independent connections and an actual Windows practice child on isolated PG."""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
import platform
from pathlib import Path
import time
from uuid import uuid4

import psutil
import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.database.models.hero import Hero, HeroStats
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services import service_delivery
from app.services.battle_execution.contract import ExecutionPolicy
from app.services.battle_execution.training_worker import (
    HOST, LostClaim, TrainingWorker, _identity, _lock, _stopped, training_turn,
)

pytestmark = pytest.mark.asyncio


def evidence(name, value):
    directory = os.getenv("STAGE3_EVIDENCE_DIRECTORY")
    if directory:
        path = Path(directory).resolve()
        assert path == Path(__file__).resolve().parents[2] / "artifacts/stage3-20261219"
        (path / ("worker-" + name + "-" + str(time.time_ns()) + ".json")).write_text(
            json.dumps(value, indent=2, default=str), encoding="utf-8")


async def fixture():
    """Only setup: explicitly owned account and the existing entitlement primitive."""
    async with AsyncSessionLocal() as db, db.begin():
        assert db.bind.dialect.name == "postgresql"
        assert await db.scalar(text("select current_database()")) == db.bind.url.database
        name = "worker_" + uuid4().hex[:12]
        actor = User(username=name, email=name+"@example.com", balance=Decimal("0"))
        db.add(actor)
        await db.flush()
        hero = Hero(owner_id=actor.id,name=name,primary_role="STRIKER",hero_generation_level=1,
                    current_hp=140,stats=HeroStats(health=100,stamina=100,defense=10,willpower=5))
        db.add(hero)
        await db.flush()
        intent, offer, sid = (str(uuid4()) for _ in range(3))
        operation = (await service_delivery.reserve_intro(db,actor.id,intent,hero.id,1))["operation_id"]
        params = dict(sid=sid,intent=intent,offer=offer,actor=actor.id,hero=hero.id,operation=operation)
        await db.execute(text("""INSERT INTO training_offers(id,owner_id,hero_id,owner_epoch,
            fingerprint,expires_at) VALUES(:offer,:actor,:hero,1,repeat('0',64),clock_timestamp()+interval '60 seconds')"""),params)
        await db.execute(text("""INSERT INTO training_sessions(id,operation_id,offer_id,owner_id,hero_id,
            owner_epoch,intent_id,fingerprint,input_json) VALUES(:sid,:operation,:offer,:actor,:hero,
            1,:intent,repeat('0',64),'{}'::jsonb)"""),params)
        return params


async def abandon(claim):
    """Test cleanup through the real delivery finalizer, not DELETE / TRUNCATE."""
    async with AsyncSessionLocal() as db, db.begin():
        current = await _lock(db,claim)
        attempt = await db.scalar(text("SELECT attempt FROM service_deliveries WHERE id=:id"),
                                  {"id":current["operation_id"]})
        await service_delivery.finalize_delivery(db,current["operation_id"],attempt,
            "technical",reason="confirmed_worker_non_delivery")
        await db.execute(text("""UPDATE training_sessions SET state='FAILED',last_error='confirmed_worker_non_delivery',
            finished_at=clock_timestamp(),lease_expires_at=NULL,heartbeat_at=NULL,process_pid=NULL,
            process_created_at=NULL,process_host=NULL,worker_id=NULL,attempt_id=NULL WHERE id=:id"""),
            {"id":claim["id"]})


async def wait_expiry(claim):
    # This is PostgreSQL's actual lease deadline. It does not impose race order.
    async with AsyncSessionLocal() as db:
        await db.execute(text("""SELECT pg_sleep(GREATEST(0,EXTRACT(epoch FROM lease_expires_at-clock_timestamp())))
                                 FROM training_sessions WHERE id=:id"""), {"id":claim["id"]})


async def verify_finished(params):
    async with AsyncSessionLocal() as db:
        state = (await db.execute(text("""SELECT t.state,i.state,
             (SELECT count(*) FROM training_blocks WHERE session_id=t.id),
             (SELECT count(*) FROM hero_activity_claims WHERE hero_id=t.hero_id),
             (SELECT count(*) FROM service_outbox WHERE operation_id=t.operation_id AND event_type='FAILED'),
             (SELECT count(*) FROM wallet_postings WHERE credit_account='user:'||t.owner_id)
             FROM training_sessions t JOIN introductory_claims i ON i.operation_id=t.operation_id
             WHERE t.id=:sid"""),params)).one()
        assert tuple(state)==("FAILED","RELEASED",0,0,1,0)
        for view in ("training_reconciliation","hero_progress_reconciliation",
                     "hero_activity_reconciliation","wallet_reconciliation",
                     "service_delivery_reconciliation","fatal_case_reconciliation"):
            assert await db.scalar(text(f"SELECT count(*) FROM {view}"))==0
        return tuple(state)


async def test_two_dispatchers_one_claim_and_cancelled_process_takeover():
    case = await fixture()
    policy = ExecutionPolicy(enabled=True,lease_seconds=8,heartbeat_seconds=1,max_running=1)
    first,second = (TrainingWorker(AsyncSessionLocal,"reused-worker",policy) for _ in range(2))
    try:
        # Force two claimers to an identical pre-claim boundary.
        ready = asyncio.Barrier(2)
        async def take(worker):
            await ready.wait()
            return await worker._claim()
        a,b = await asyncio.wait_for(asyncio.gather(take(first),take(second)),timeout=15)
        assert bool(a) != bool(b)
        if b:
            first,second=second,first
        old = a or b
        assert old["generation"] == 1 and old["id"] == case["sid"]
        child = await first._child()
        pid = child.pid
        birth = datetime.fromtimestamp(psutil.Process(pid).create_time(),timezone.utc)
        async with AsyncSessionLocal() as db, db.begin():
            await _lock(db,old)
            await service_delivery.start_delivery(db,case["operation"],1)
            await db.execute(text("""UPDATE training_sessions SET state='RUNNING',
                 first_started_at=clock_timestamp(),started_at=clock_timestamp(),
                 process_pid=:pid,process_created_at=:birth,process_host=:host WHERE id=:sid"""),
                 {**case,"pid":pid,"birth":birth,"host":HOST})
        await first._heartbeat(old)
        async with AsyncSessionLocal() as db:
            running = (await db.execute(text("SELECT * FROM training_sessions WHERE id=:sid"),case)).mappings().one()
            assert not _stopped(running)
            assert not _stopped({**running,"process_host":"not-this-host"})
            assert await training_turn(db)
        await wait_expiry(old)
        assert not await second.recover(), "A live expired owner must not be displaced"
        assert await second._claim() is None
        child.kill()  # only this fixture's process handle
        await child.wait()
        assert await second.recover()
        replacement = await second._claim()
        assert replacement["generation"]==2 and replacement["attempt_id"]!=old["attempt_id"]
        with pytest.raises(LostClaim):
            await first._heartbeat(old)
        with pytest.raises(LostClaim):
            await first._retry(old,"stale error")
        async with AsyncSessionLocal() as db:
            row=(await db.execute(text("SELECT * FROM training_sessions WHERE id=:sid"),case)).mappings().one()
            assert _identity(row)==_identity(replacement)
            assert await db.scalar(text("SELECT state FROM introductory_claims WHERE operation_id=:operation"),case)=="HELD"
        await abandon(replacement)
        result=await verify_finished(case)
        evidence("recovery",dict(pid=pid,exit=child.returncode,
            generation=[old["generation"],replacement["generation"]],same_worker=True,
            live_expired_blocked=True,stale_rejected=True,after=result,first=first.metrics,second=second.metrics))
    finally:
        await first.shutdown()
        await second.shutdown()


async def test_deferred_fence_expires_after_write_before_commit():
    case = await fixture()
    policy = ExecutionPolicy(enabled=True,lease_seconds=5,heartbeat_seconds=1)
    worker = TrainingWorker(AsyncSessionLocal,"lease",policy)
    try:
        lease=await worker._claim()
        with pytest.raises(IntegrityError,match="STALE_TRAINING_FENCE"):
            async with AsyncSessionLocal() as db, db.begin():
                row=await _lock(db,lease)
                await db.execute(text("""UPDATE training_sessions SET state='QUEUED',
                    attempt_id=NULL,worker_id=NULL,lease_expires_at=NULL WHERE id=:id"""),{"id":row["id"]})
                await db.execute(text("SELECT pg_sleep(GREATEST(0,EXTRACT(epoch FROM cast(:t AS timestamptz)-clock_timestamp())))"),
                                 {"t":row["lease_expires_at"]})
        async with AsyncSessionLocal() as db:
            assert await db.scalar(text("SELECT state FROM training_sessions WHERE id=:sid"),case)=="LEASED"
        assert await worker.recover()
        next_claim=await worker._claim()
        assert next_claim["generation"]==2
        await abandon(next_claim)
        await verify_finished(case)
    finally:
        await worker.shutdown()


async def book_lesson(monkeypatch):
    from app.core.config import settings
    from app.services.hero_training import availability, accept
    monkeypatch.setattr(settings,"ARENA_TRAINING_ENABLED",True)
    async with AsyncSessionLocal() as db, db.begin():
        name = "cpu_" + uuid4().hex[:12]
        actor = User(username=name,email=name+"@example.com",balance=Decimal("0"))
        db.add(actor)
        await db.flush()
        hero = Hero(owner_id=actor.id,name=name,primary_role="STRIKER",hero_generation_level=1,current_hp=140,
            stats=HeroStats(health=100,stamina=100,defense=10,vision=10,speed=10,agility=10,luck=5,willpower=5))
        db.add(hero)
        await db.flush()
        uid,hid = actor.id,hero.id
    async with AsyncSessionLocal() as db, db.begin():
        offer = await availability(db,uid,hid)
        assert offer["eligible"] and offer["quota"]=="AVAILABLE"
    async with AsyncSessionLocal() as db, db.begin():
        row = await accept(db,uid,hid,offer["offer"]["id"],str(uuid4()))
    return dict(actor=uid,hero=hid,sid=row["id"])


async def finish_technical(worker, case, expected_blocks):
    from app.services.hero_training import fail_lesson
    claim=await worker._claim()
    assert claim["id"]==case["sid"]
    async with AsyncSessionLocal() as db, db.begin():
        row=await _lock(db,claim)
        await fail_lesson(db,row,"QA_CONFIRMED_NON_DELIVERY")
    async with AsyncSessionLocal() as db:
        state=(await db.execute(text("""SELECT t.state,i.state,t.block_index,
            (SELECT count(*) FROM training_blocks WHERE session_id=t.id),
            (SELECT count(*) FROM hero_progress_events WHERE hero_id=t.hero_id),
            (SELECT count(*) FROM hero_activity_claims WHERE hero_id=t.hero_id),
            (SELECT count(*) FROM service_outbox WHERE operation_id=t.operation_id AND event_type='FAILED')
            FROM training_sessions t JOIN introductory_claims i ON i.operation_id=t.operation_id
            WHERE t.id=:sid"""),case)).one()
        assert tuple(state)==("FAILED","RELEASED",expected_blocks,expected_blocks,0,0,1)
        return tuple(state)


async def test_real_child_interrupted_then_restart_from_last_committed_block(monkeypatch):
    case=await book_lesson(monkeypatch)
    policy=ExecutionPolicy(enabled=True,max_running=1,lease_seconds=45,heartbeat_seconds=2)
    original=TrainingWorker(AsyncSessionLocal,"practice-owner",policy)
    victim=TrainingWorker(AsyncSessionLocal,"practice-owner",policy)
    successor=TrainingWorker(AsyncSessionLocal,"practice-owner",policy)
    async def current():
        async with AsyncSessionLocal() as db:
            return (await db.execute(text("SELECT * FROM training_sessions WHERE id=:sid"),case)).mappings().one()
    try:
        await original.tick()
        await asyncio.wait_for(original.task,timeout=300)
        saved=await current()
        assert saved.state=="QUEUED" and saved.block_index==1, (saved.state,saved.last_error)
        assert saved.continuation["next_block"]==1
        await original.shutdown()
        await victim.tick()
        async def running():
            while not victim.task.done():
                row=await current()
                if row.state=="RUNNING":
                    return row
            raise AssertionError("The controlled child never reached RUNNING")
        active=await asyncio.wait_for(running(),timeout=30)
        assert active.process_pid==victim.process.pid and active.continuation==saved.continuation
        victim.process.kill()
        await asyncio.wait_for(victim.task,timeout=30)
        interrupted=await current()
        assert interrupted.state=="QUEUED" and interrupted.attempts==1
        assert interrupted.block_index==1 and interrupted.continuation==saved.continuation
        await victim.shutdown()
        await successor.tick()
        await asyncio.wait_for(successor.task,timeout=300)
        resumed=await current()
        assert resumed.state=="QUEUED" and resumed.block_index==2, (resumed.state,resumed.last_error)
        assert resumed.generation==3 and resumed.continuation["next_block"]==2
        before=saved.continuation["rows"]
        assert resumed.continuation["rows"][:len(before)]==before
        with pytest.raises(LostClaim):
            await victim._complete(active,"0"*64,resumed.continuation)
        after=await finish_technical(successor,case,2)
        evidence("interrupted",dict(first=original.metrics,victim=victim.metrics,successor=successor.metrics,
            first_generation=saved.generation,killed_generation=active.generation,
            resumed_generation=resumed.generation,verified_retained_rows=len(before),
            stale_rejected=True,after=after))
    finally:
        await original.shutdown()
        await victim.shutdown()
        await successor.shutdown()


async def test_mixed_ready_arena_yields_only_current_practice_block(async_session,test_client,monkeypatch):
    """Same legal 1v1 submission twice. Measure admission and START, not match CPU.

    The test supervisor deliberately technical-cancels both jobs just after an
    acknowledged heartbeat. A match becoming ready after the practice claim
    must win before the cold learner imports, not one whole block later.
    """
    from app.core.config import settings
    from app.database.models.battle_room import BattleRoomMode
    from app.services.battle_execution.planning import submit_locked_room
    from app.services.battle_execution.store import ExecutionStore
    from tests.test_combat_v2_hardening import _room, _hero, _user
    from tests.test_equipment_physical_integrity import headers

    monkeypatch.setattr(settings,"ARENA_TRAINING_ENABLED",True)
    policy=ExecutionPolicy(enabled=True,max_running=settings.BATTLE_EXECUTION_MAX_RUNNING,
        max_heavy=settings.BATTLE_EXECUTION_MAX_HEAVY,max_queued=settings.AUTOMATIC_DUEL_MAX_QUEUED,
        lease_seconds=settings.BATTLE_EXECUTION_LEASE_SECONDS,heartbeat_seconds=5,
        prefix_interval_ticks=settings.BATTLE_EXECUTION_PREFIX_INTERVAL_TICKS,
        max_runtime_seconds=settings.BATTLE_EXECUTION_MAX_RUNTIME_SECONDS)
    a,b=[await _user(async_session,"bench_"+uuid4().hex[:8]) for _ in range(2)]
    left,right=[await _hero(async_session,owner_id=actor.id,name="Duel "+str(idx))
                for idx,actor in enumerate((a,b))]
    await async_session.commit()
    route=f"/heroes/{left.id}/combat-profile?mode=one_v_one"
    auth=headers(a.id)
    async def read_latency():
        begin=time.perf_counter()
        response=await test_client.get(route,headers=auth)
        assert response.status_code==200,response.status_code
        return round((time.perf_counter()-begin)*1000,3)

    async def sample(mixed):
        practice=TrainingWorker(AsyncSessionLocal,"bench-lesson",policy)
        if mixed:
            case=await book_lesson(monkeypatch)
            block=await practice._claim()
            assert block and block["id"]==case["sid"]
        room=await _room(async_session,creator_id=a.id,mode=BattleRoomMode.one_v_one,
            team_a_ids=[a.id],team_b_ids=[b.id],team_a_hero_ids=[left.id],team_b_hero_ids=[right.id])
        room.ready_a,room.ready_b=[a.id],[b.id]
        timer=time.perf_counter()
        job_id=await submit_locked_room(async_session,room,policy)
        await async_session.commit()
        admission_ms=(time.perf_counter()-timer)*1000
        async with AsyncSessionLocal() as db:
            job=(await db.execute(text("""SELECT source_sha256,EXTRACT(epoch FROM eligible_at-queued_at)
                FROM combat_execution_jobs WHERE job_id=:job"""),{"job":job_id})).one()
            # Preserve the actual SQL pre-match deadline; no synthetic clock.
            await db.execute(text("""SELECT pg_sleep(GREATEST(0,EXTRACT(epoch FROM eligible_at-clock_timestamp())))
                FROM combat_execution_jobs WHERE job_id=:job"""),{"job":job_id})
        async def take():
            async with AsyncSessionLocal() as db,db.begin():
                return await ExecutionStore(db,policy).claim("bench-arena",source_sha256=job[0])
        begin=time.perf_counter()
        cpu=time.process_time()
        start_wall=time.time()
        process=psutil.Process()
        rss=[process.memory_info().rss]
        async def probes():
            data=[]
            for _ in range(4):
                data.append(await read_latency())
                rss.append(process.memory_info().rss)
            return data
        task=asyncio.create_task(probes())
        try:
            if mixed:
                assert await take() is None, "A leased block owns the compute budget"
                practice.task=asyncio.create_task(practice._work(block))
                await asyncio.wait_for(practice.task,timeout=300)
                assert practice.metrics["blocks"]==practice.metrics["launches"]==0,practice.metrics
                assert practice.metrics["yields"]==1 and practice.process is None
                assert await practice._claim() is None, "The ready duel must win the next slot"
            lease=await take()
            assert lease and lease.job_id==job_id
            async with AsyncSessionLocal() as db,db.begin():
                await ExecutionStore(db,policy).start(lease)
            startup=(time.perf_counter()-begin)*1000
            samples=await task
            async with AsyncSessionLocal() as db,db.begin():
                store=ExecutionStore(db,policy)
                await store.heartbeat(lease)
            async with AsyncSessionLocal() as db,db.begin():
                await ExecutionStore(db,policy).fail(lease,"QA_AFTER_START",retryable=False)
            async with AsyncSessionLocal() as db:
                row=(await db.execute(text("""SELECT state, attempt_count, generation,
                    EXTRACT(epoch FROM started_at-queued_at),
                    EXTRACT(epoch FROM started_at-eligible_at),
                    EXTRACT(epoch FROM finished_at-created_at)
                    FROM combat_execution_jobs WHERE job_id=:job"""),{"job":job_id})).one()
                assert tuple(row[:3])==("TECHNICAL_CANCELLED",1,1)
                assert not await db.scalar(text(
                    "SELECT count(*) FROM hero_progress_events WHERE hero_id IN (:a,:b)"),
                    {"a":left.id,"b":right.id})
            if mixed:
                await finish_technical(practice,case,0)
            return dict(admission_ms=round(admission_ms,2),api_ms=samples,
                eligible_to_start_commit_ms=round(startup,2),sql_queue_s=float(row[3]),
                sql_eligible_to_start_s=float(row[4]),sql_to_cancel_s=float(row[5]),
                match_window_s=float(job[1]),wall_s=time.time()-start_wall,
                test_host_cpu_s=time.process_time()-cpu,observed_parent_peak_bytes=max(rss),
                generation=row[2],attempts=row[1],arena_heartbeats=1,
                arena_state=row[0],practice=practice.metrics)
        finally:
            await asyncio.gather(task,return_exceptions=True)
            await practice.shutdown()

    await read_latency()
    baseline=await sample(False)
    mixed=await sample(True)
    evidence("mixed",dict(baseline=baseline,mixed=mixed,arena_samples_each=1,
       profile_get_samples_each=4,policy=policy.as_dict(),host=platform.platform(),
       scope="Real PG commits + authenticated ASGI; controlled technical stops after Arena START, cold claim yielded before launch."))
