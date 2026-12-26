"""Real PostgreSQL admission/claim tests. Never point at retained player data."""
import asyncio
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import select, text
from app.database.session import AsyncSessionLocal
from app.database.models.combat_execution import CombatExecutionJob
from app.services.battle_execution.contract import ExecutionPolicy, ExecutionError, build_contract, checksum, source_identity
from app.services.battle_execution.store import ExecutionStore
from tests.test_combat_v2_phase1 import _initial_state, _manifest

POLICY = ExecutionPolicy(enabled=True, max_running=2, max_heavy=2, max_queued=8, lease_seconds=60)


@pytest.fixture(autouse=True)
async def clear_jobs(async_session, monkeypatch):
    monkeypatch.setenv("FIXED_BETTING_ENABLED", "false")
    await async_session.execute(text("TRUNCATE combat_execution_jobs CASCADE"))
    await async_session.execute(text("UPDATE combat_execution_budget SET policy_checksum=NULL, policy_json=NULL"))
    await async_session.commit()


async def enqueue(db, arena="arena_skirmish_v2", policy=POLICY):
    initial = _initial_state(battle_uuid=str(uuid4()))
    from app.services.combat_v2.arena.arena_loader import load_arena_definition
    definition = load_arena_definition(arena)
    initial = initial.model_copy(update={"arena_id": arena, "arena_checksum": definition.checksum, "arena_version": definition.arena_version})
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    manifest = CombatV2RoomBridge(db)._build_prepared_manifest(initial)
    payload = await asyncio.to_thread(build_contract, initial, manifest, max_ticks=10)
    job = await ExecutionStore(db, policy).create(payload, checksum(payload), job_id=str(uuid4()))
    await db.commit()
    return job.job_id


@pytest.mark.asyncio
async def test_busy_arena_skipped_global_limit_and_retry_fence(async_session):
    first = await enqueue(async_session)
    second = await enqueue(async_session)
    third = await enqueue(async_session, "relay_station_v1")
    sha = source_identity()["sha256"]
    async def claim(owner):
        async with AsyncSessionLocal() as db:
            result = await ExecutionStore(db, POLICY).claim(owner, source_sha256=sha)
            await db.commit()
            return result
    leases = await asyncio.gather(claim("worker-a"), claim("worker-b"), claim("worker-c"))
    accepted = [lease for lease in leases if lease]
    assert {lease.job_id for lease in accepted} == {first, third}
    assert len(accepted) == 2 and all(lease.job_id != second for lease in accepted)
    async with AsyncSessionLocal() as db:
        report = await ExecutionStore(db, POLICY).queue()
        assert report["running"] == 2 and report["queued"] == 1
        assert len({job["arena_key"] for job in report["active_jobs"]}) == 2
        await ExecutionStore(db, POLICY).fail(next(x for x in accepted if x.job_id == first), "TEST_RETRY")
        await db.commit()
    resumed = await claim("worker-d")
    assert resumed.job_id == second  # Retry joins the tail, stable FIFO among eligible jobs.
    async with AsyncSessionLocal() as db:
        with pytest.raises(ExecutionError, match="STALE_EXECUTION_FENCE"):
            await ExecutionStore(db, POLICY).start(next(x for x in accepted if x.job_id == first))


@pytest.mark.asyncio
async def test_pending_bound_is_explicit_and_preserves_identity(async_session):
    policy = replace(POLICY, max_queued=1)
    original = await enqueue(async_session, policy=policy)
    with pytest.raises(ExecutionError, match="EXECUTION_QUEUE_FULL"):
        await enqueue(async_session, policy=policy)
    await async_session.rollback()
    assert await async_session.get(CombatExecutionJob, original)


@pytest.mark.asyncio
async def test_database_rejects_duplicate_active_arena(async_session):
    first = await enqueue(async_session)
    second = await enqueue(async_session)
    # A rogue SQL claimant cannot bypass the shared Python admission mutex.
    await async_session.execute(text("UPDATE combat_execution_jobs SET state='LEASED' WHERE job_id=:id"), {"id": first})
    await async_session.commit()
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError, match="uq_execution_active_arena"):
        await async_session.execute(text("UPDATE combat_execution_jobs SET state='LEASED' WHERE job_id=:id"), {"id": second})
    await async_session.rollback()
