"""Separate full-roster and bounded Raid pressure, through real ownership and consent."""
from dataclasses import fields
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.database.models.battle_room import BattleRoomMode
from app.database.session import AsyncSessionLocal
from app.main import app
from app.services.battle_execution.contract import ExecutionPolicy
from app.services.battle_execution.store import ExecutionStore
from app.services.battle_execution.training_worker import TrainingWorker
from app.services.raid_combat_bridge import RaidCombatBridgeService
from tests.test_combat_v2_hardening import _room, _hero, _user
from tests.test_mvp07_raid_integrity import isolated_raid_target
from tests.test_mvp07_raid_execution import raid_case, start_case
from tests.test_stage2_consent import vote, view
from tests.test_stage3_worker import book_lesson, finish_technical
from tests.test_stage3_1_queue import evidence, checks, _row, bench_policy


@pytest.mark.asyncio
@pytest.mark.parametrize("kind",["five","raid"])
async def test_ready_team_or_raid_precedes_new_practice(async_session,test_client,monkeypatch,kind):
    case=await book_lesson(monkeypatch)
    if kind=="five":
        people=[await _user(async_session,"qa"+uuid4().hex[:8]) for _ in range(2)]
        teams=[[(await _hero(async_session,owner_id=actor.id,name=f"Roster{idx}-{i}",
                  stamina=100,health=65,defense=8)).id for i in range(5)] for idx,actor in enumerate(people)]
        a,b=[actor.id for actor in people]
        room=await _room(async_session,creator_id=a,mode=BattleRoomMode.five_v_five,
            team_a_ids=[a],team_b_ids=[b],team_a_hero_ids=teams[0],team_b_hero_ids=teams[1])
        room.planning_ends_at=datetime.now(timezone.utc).replace(tzinfo=None)+timedelta(minutes=5)
        await async_session.commit()
        path=f"/battle/room/{room.id}"
        monkeypatch.setattr(app.state,"battle_execution_policy",bench_policy(),raising=False)
        monkeypatch.setattr(app.state,"battle_execution_automatic_duels_only",False,raising=False)
        for uid in (a,b):
            proof,_=await view(test_client,path,uid)
            response=await vote(test_client,path,uid,True,proof)
            assert response.status_code==200
        job_id=response.json()["execution"]["job_id"]
    else:
        raid=await raid_case(async_session,test_client,monkeypatch,profile_fixture=True)
        link=await start_case(async_session,raid)
        async with AsyncSessionLocal() as db:
            admitted=await RaidCombatBridgeService(db).run_once()
            assert admitted.id==link.id
            job_id=await db.scalar(text("select job_id from combat_execution_jobs where battle_uuid=:b"),
                                   {"b":admitted.combat_battle_uuid})
    async with AsyncSessionLocal() as db:
        raw=(await db.execute(text("""select policy_json,source_sha256,payload->'initial_state'->>'mode' as mode,
            cost_class,pg_sleep(greatest(0,extract(epoch from eligible_at-clock_timestamp())))
            from combat_execution_jobs where job_id=:job and state='QUEUED'"""),{"job":job_id})).one()
    policy=ExecutionPolicy(**{f.name:raw.policy_json[f.name] for f in fields(ExecutionPolicy)})
    worker=TrainingWorker(AsyncSessionLocal,"qa-pressure",policy)
    try:
        assert await worker._claim() is None
        async with AsyncSessionLocal.begin() as db:
            lease=await ExecutionStore(db,policy).claim("qa-"+kind,source_sha256=raw.source_sha256)
            assert lease and lease.job_id==job_id
        async with AsyncSessionLocal.begin() as db:
            await ExecutionStore(db,policy).start(lease)
        assert await worker._claim() is None
        async with AsyncSessionLocal.begin() as db:
            await ExecutionStore(db,policy).heartbeat(lease)
        async with AsyncSessionLocal.begin() as db:
            await ExecutionStore(db,policy).fail(lease,"QA_MODE_PRESSURE",retryable=False)
        row=await _row(job_id)
        assert row.state=="TECHNICAL_CANCELLED" and row.awards==0
        if kind=="raid":
            async with AsyncSessionLocal() as db:
                closed=await RaidCombatBridgeService(db).run_once()
                assert closed.id==link.id and closed.last_error_code=="RAID_EXECUTION_CANCELLED"
        disposed=await finish_technical(worker,case,0)
        async with AsyncSessionLocal() as db:
            assert not await db.scalar(text("select count(*) from hero_activity_claims"))
        evidence("pressure-"+kind,dict(mode=raw.mode,cost=raw.cost_class,priority_confirmed=True,
            sql=dict(row),practice=disposed,checks=await checks()))
    finally:
        await worker.shutdown()
