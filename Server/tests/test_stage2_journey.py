"""Full, committed Stage 2 execution paths on the guarded PostgreSQL fixture."""
import asyncio
from copy import deepcopy
from dataclasses import fields
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.core.config import settings
from app.database.models.battle_room import BattleRoomMode
from app.database.models.combat_execution import CombatExecutionJob
from app.database.models.hero import HeroStats
from app.database.session import AsyncSessionLocal
from app.services.battle_execution.contract import ExecutionPolicy, ExecutionError, checksum, validate_contract
from app.services.battle_execution.execution import execute, InfrastructureAbort
from app.services.battle_execution.planning import submit_locked_room
from app.services.battle_execution.store import ExecutionStore
from app.services.raid_combat_bridge import RaidCombatBridgeService
from tests.test_combat_v2_hardening import _room
from tests.test_equipment_physical_integrity import setup, headers
from tests.test_stage2_profiles import healthy
from tests.test_mvp07_raid_integrity import isolated_raid_target

pytestmark = pytest.mark.asyncio


def evidence(name, value):
    directory = os.getenv("STAGE2_EVIDENCE_DIRECTORY")
    if directory:
        root = Path(directory).resolve()
        assert root == Path(__file__).resolve().parents[2] / "artifacts/stage2-20261218"
        target = root / (name+"-"+uuid4().hex[:8]+".json")
        target.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf-8")


async def get(client, path, uid):
    response = await client.get(path, headers=headers(uid))
    assert response.status_code == 200, (path, response.status_code, response.text[:220])
    return response.json()


async def run_job(job_id, *, handoff):
    from app.services.combat_v2.runtime_factory import CombatRuntimeFactory
    from app.schemas.combat_v2_replay import InitialBattleState
    async with AsyncSessionLocal() as db:
        job = await db.get(CombatExecutionJob, job_id)
        policy = ExecutionPolicy(**{f.name:job.policy_json[f.name] for f in fields(ExecutionPolicy)})
        assert job.policy_checksum == policy.sha256 and checksum(job.payload) == job.input_checksum
        source_hash = job.source_sha256
        invalid = deepcopy(job.payload)
        invalid["physical_sources"][0]["profile_pin"]["profile"]["derived"]["attack_power"] += 1
        with pytest.raises(ExecutionError):
            validate_contract(invalid, require_current_source=False)
        await db.execute(text("""SELECT pg_sleep(GREATEST(0,EXTRACT(epoch FROM eligible_at-clock_timestamp())))
                                 FROM combat_execution_jobs WHERE job_id=:job"""), {"job":job_id})

    async def claim_and_start():
        async with AsyncSessionLocal.begin() as db:
            lease = await ExecutionStore(db,policy).claim("qa-two",source_sha256=source_hash)
            assert lease and lease.job_id == job_id
        async with AsyncSessionLocal.begin() as db:
            store = ExecutionStore(db,policy)
            await store.start(lease)
            return lease, await store.load_payload(lease), await store.load_prefix(lease)

    lease, payload, prefix = await claim_and_start()
    initial = InitialBattleState.model_validate(payload["initial_state"])
    roster, _ = CombatRuntimeFactory.create_runtime_roster(initial)
    for source in payload["physical_sources"]:
        card = source["profile_pin"]["profile"]
        actor = next(c for c in roster.values() if c.snapshot.hero_id == source["hero_id"])
        assert (actor.stamina, actor.snapshot.stamina_base, actor.snapshot.attack_power, actor.hp) == (
            card["resources"]["stamina"]["starting"],card["resources"]["stamina"]["maximum"],
            card["derived"]["attack_power"],card["resources"]["hp"]["starting"])
    if handoff:
        partial = []
        def stop_after_prefix(events):
            partial.extend(events)
            raise InfrastructureAbort("QA_HANDOFF")
        with pytest.raises(InfrastructureAbort):
            await asyncio.to_thread(execute,payload,secret=lease.secret,on_prefix=stop_after_prefix,prefix_interval_ticks=1)
        assert partial
        async with AsyncSessionLocal.begin() as db:
            await ExecutionStore(db,policy).prefix(lease,partial)
        async with AsyncSessionLocal.begin() as db:
            await ExecutionStore(db,policy).fail(lease,"QA_HANDOFF")
        stale = lease
        lease, restored, prefix = await claim_and_start()
        assert restored == payload and prefix == partial and lease.generation == stale.generation+1
        async with AsyncSessionLocal() as db:
            with pytest.raises(ExecutionError,match="STALE_EXECUTION_FENCE"):
                await ExecutionStore(db,policy).start(stale)
    # Match the dispatcher's independent heartbeats while the CPU worker is
    # detached. Never hold the SQL transaction open during simulation.
    task = asyncio.create_task(asyncio.to_thread(execute,payload,secret=lease.secret,prior_prefix=prefix))
    beats = 0
    try:
        while not task.done():
            done, _ = await asyncio.wait([task], timeout=policy.heartbeat_seconds)
            if not done:
                async with AsyncSessionLocal.begin() as db:
                    await ExecutionStore(db,policy).heartbeat(lease)
                beats += 1
    finally:
        artifact, metrics = await task
    assert metrics["prefix_verified"] and artifact["body"]["simulation_result"]["events"][:len(prefix)] == prefix
    observation = artifact["body"]["observation"]
    assert observation["battle_uuid"] == initial.battle_uuid
    async with AsyncSessionLocal.begin() as db:
        await ExecutionStore(db,policy).stage(lease,artifact)
    async with AsyncSessionLocal.begin() as db:
        store = ExecutionStore(db,policy)
        await store.finalize(lease)
        await store.confirm_finalization(lease)
    return payload, dict(generation=lease.generation,heartbeats=beats,prefix_count=len(prefix),prefix_checksum=checksum(prefix),
                         trace_count=len(observation["records"]),truncated=observation["truncated"])


async def verify_history(client, payload, uid, hid, other, name, proof, *, raid=None):
    battle = payload["battle_uuid"]
    base = f"/heroes/{hid}/combat-profile?battle_uuid={battle}"
    card = await get(client, base, uid)
    source = next(s for s in payload["physical_sources"] if s["hero_id"] == hid)
    assert card == {**source["profile_pin"]["profile"],"battle_uuid":battle}
    assert (await client.get(base,headers=headers(other))).status_code == 404
    async def history():
        if raid:
            return await get(client, f"/raid-v2/rooms/{raid}/replay",uid)
        room_id=payload["reservation"]["room_id"]
        envelope=await get(client, f"/battle/room/{room_id}/replay-manifest",uid)
        for endpoint in ("events","checkpoints"):
            response=await get(client,f"/combat-replays/{battle}/{endpoint}",uid)
            envelope[endpoint]=response[endpoint]
        return envelope
    result = await history()
    assert result["manifest"]["initial_state"] == payload["initial_state"]
    assert result["events"] and result["checkpoints"]
    assert not any(key in json.dumps(result) for key in ('"profile_pin"', '"physical_sources"', '"item_instance_id"', '"ownership_version"'))
    if name=="arena":
        iid=source["items"][0]
        body=dict(item_instance_id=iid["item_instance_id"],expected_version=iid["ownership_version"])
        response=await client.post("/equipment/unequip",headers=headers(uid),json=body)
        assert response.status_code == 200,response.text[:250]
        async with AsyncSessionLocal.begin() as db:
            await db.execute(text("UPDATE items SET bonus_strength=15 WHERE id=:i"),{"i":iid["template_item_id"]})
            await db.execute(text("UPDATE heroes SET owner_id=:buyer WHERE id=:h"),{"h":hid,"buyer":other})
        assert (await client.get(f"/heroes/{hid}/combat-profile?mode=one_v_one",headers=headers(uid))).status_code==404
        assert (await client.get(base,headers=headers(other))).status_code==404
    if name=="full-raid":
        async with AsyncSessionLocal.begin() as db:
            await db.execute(text("UPDATE skills_catalog SET display_name=display_name || ' vNext'"))
    assert await get(client,base,uid) == card
    assert await history() == result
    evidence("replay-"+name,result)
    evidence("proof-"+name,dict(**proof,battle_uuid=battle,mode=card["mode"],ruleset=card["ruleset"],
         profile=card["fingerprint"],content=card["content_revision"],events=len(result["events"]),
         checkpoints=len(result["checkpoints"]),public_checksum=checksum(result),private_source_not_exposed=True,
         initial_stamina=card["resources"]["stamina"]["starting"],attack=card["derived"]["attack_power"]))


async def test_arena_transfer_pinned_replay_and_prefix(async_session, test_client):
    uid,hid,iid = await healthy(async_session)
    other,opponent,_,_=await setup(async_session,complete_grid=False)
    async_session.add(HeroStats(hero_id=opponent,health=60,speed=8,defense=6))
    await async_session.commit()
    room=await _room(async_session,creator_id=uid,mode=BattleRoomMode.one_v_one,
        team_a_ids=[uid],team_b_ids=[other],team_a_hero_ids=[hid],team_b_hero_ids=[opponent])
    room.ready_a,room.ready_b=[uid],[other]
    job=await submit_locked_room(async_session,room,ExecutionPolicy(enabled=True,lease_seconds=300))
    await async_session.commit()
    payload,proof=await run_job(job,handoff=True)
    await verify_history(test_client,payload,uid,hid,other,"arena",proof)


async def test_full_raid_frozen_composite(async_session,test_client,monkeypatch):
    from tests.test_mvp07_raid_execution import raid_case, start_case
    case=await raid_case(async_session,test_client,monkeypatch,profile_fixture=True)
    card=await get(test_client, f"/heroes/{case['heroes'][1]}/combat-profile?mode=raid",case["users"][1])
    assert (card["resources"]["stamina"]["starting"],card["derived"]["attack_power"]) == (108,11)
    link=await start_case(async_session,case)
    async with AsyncSessionLocal() as db:
        admitted=await RaidCombatBridgeService(db).run_once()
        assert admitted.id==link.id
        job=await db.scalar(select(CombatExecutionJob.job_id).where(
            CombatExecutionJob.battle_uuid==admitted.combat_battle_uuid))
    payload,proof=await run_job(job,handoff=False)
    async with AsyncSessionLocal() as db:
        result=await RaidCombatBridgeService(db).run_once()
        assert result.status=="COMPLETED"
    await verify_history(test_client,payload,case["users"][1],case["heroes"][1],case["users"][0],
                         "full-raid",proof,raid=case["room"])


async def test_real_five_player_rosters_use_the_same_card(async_session,test_client,monkeypatch):
    from app.main import app
    from tests.test_stage2_consent import vote, view
    from tests.test_combat_v2_hardening import _hero, _user
    from datetime import datetime, timezone, timedelta
    player,hero,_=await healthy(async_session)
    opponent=(await _user(async_session,"team"+uuid4().hex[:8])).id
    sides=[[hero],[]]
    for team,uid in enumerate((player,opponent)):
        while len(sides[team])<5:
            member=await _hero(async_session,owner_id=uid,name=f"Roster{team}-{len(sides[team])}",
                               stamina=100,health=65,defense=8)
            sides[team].append(member.id)
    room=await _room(async_session,creator_id=player,mode=BattleRoomMode.five_v_five,
        team_a_ids=[player],team_b_ids=[opponent],team_a_hero_ids=sides[0],team_b_hero_ids=sides[1])
    room.planning_ends_at=datetime.now(timezone.utc).replace(tzinfo=None)+timedelta(minutes=5)
    await async_session.commit()
    url=f"/battle/room/{room.id}"
    monkeypatch.setattr(app.state,"battle_execution_policy",ExecutionPolicy(enabled=True,lease_seconds=300),raising=False)
    monkeypatch.setattr(app.state,"battle_execution_automatic_duels_only",False,raising=False)
    before=await get(test_client,f"/heroes/{hero}/combat-profile?mode=five_v_five",player)
    for uid in (player,opponent):
        proof,_=await view(test_client,url,uid)
        response=await vote(test_client,url,uid,True,proof)
        assert response.status_code==200,response.text[:300]
    job=response.json()["execution"]["job_id"]
    payload,proof=await run_job(job,handoff=False)
    actual=next(p["profile_pin"]["profile"] for p in payload["physical_sources"] if p["hero_id"]==hero)
    assert len(payload["physical_sources"])==10
    for field in ("resources","stats","actions","derived","content_revision"):
        assert actual[field]==before[field]
    assert (actual["resources"]["stamina"]["starting"],actual["derived"]["attack_power"])==(100,11)
    await verify_history(test_client,payload,player,hero,opponent,"arena-five",proof)


async def test_restricted_raid_preserves_its_snapshot_after_catalog_edit(async_session,test_client,monkeypatch):
    from app.database.models.raid_canonical import RaidCatalogVersion, RaidBossIdentity, RaidBossIncarnation
    from app.services.raid_lifecycle import ActorContext, RaidRoomService
    from tests.test_raid_lifecycle import admin
    from tests.test_raid_combat_bridge import _snapshot
    from tests.test_stage2_consent import vote, view
    for key in ("RAID_V2_ENABLED","RAID_WRITES_ENABLED","RAID_COMBAT_BRIDGE_ENABLED"):
        monkeypatch.setattr(settings,key,True)
    monkeypatch.setattr(settings,"COMBAT_V2_AUTHORITY_MODE","full_authority")
    monkeypatch.setattr(settings,"COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY",False)
    uid,hid,_=await healthy(async_session)
    other,*_=await setup(async_session,complete_grid=False)
    token=uuid4().hex
    catalog=RaidCatalogVersion(id=str(uuid4()),catalog_key=token,version=1,is_active=False,policy_snapshot={})
    boss=RaidBossIdentity(id=str(uuid4()),catalog_version=catalog,canonical_code=token,
        display_name="Controlled existing encounter",category="SOLO",max_clans=1,max_heroes=5,
        arena_family="solo",balance_policy_version="fixture-v1",policy_snapshot={
            "progression_policy":{"xp":0},
            "boss_combatant":_snapshot(user_id=9000001,hero_id=9000001,team="b",name="Boss",combatant_id="ignored")})
    async_session.add_all([catalog,boss])
    await async_session.flush()
    incarnation=RaidBossIncarnation(id=str(uuid4()),boss_identity_id=boss.id,incarnation_sequence=1,
        state="ALIVE",deterministic_respawn_seed=token,boss_state_snapshot={},
        balance_policy_version="fixture-v1",arena_family="solo")
    async_session.add(incarnation)
    await async_session.commit()
    service=RaidRoomService(async_session)
    actor=ActorContext(uid,"user")
    room=await service.create(actor,incarnation_id=incarnation.id,category="SOLO",idempotency_key=str(uuid4()))
    await service.join(actor,room_id=room.id,hero_id=hid,operation_key=str(uuid4()))
    await service.queue(actor,room_id=room.id,operation_key=str(uuid4()))
    await service.claim_next(admin(),incarnation_id=incarnation.id,operation_key=str(uuid4()))
    await service.lock(actor,room_id=room.id,operation_key=str(uuid4()))
    boss.policy_snapshot={"boss_combatant":{"unsupported":"changed after lock"}}
    await async_session.commit()
    url=f"/raid-v2/rooms/{room.id}"
    token,_=await view(test_client,url,uid,hid)
    assert (await vote(test_client,url,uid,True,token,hero=hid)).status_code==200
    link=await service.start(actor,room_id=room.id,operation_key=str(uuid4()),early=True)
    async with AsyncSessionLocal() as db:
        admitted=await RaidCombatBridgeService(db).run_once()
        assert admitted.id==link.id
        job=await db.scalar(select(CombatExecutionJob.job_id).where(
            CombatExecutionJob.battle_uuid==admitted.combat_battle_uuid))
        assert job, admitted.last_error_code
    payload,proof=await run_job(job,handoff=False)
    card=payload["physical_sources"][0]["profile_pin"]["profile"]
    assert card["ruleset"]=="raid_lock_v1_legacy"
    assert (card["resources"]["stamina"]["starting"],card["derived"]["attack_power"])==(100,10)
    async with AsyncSessionLocal() as db:
        result=await RaidCombatBridgeService(db).run_once()
        assert result.status=="COMPLETED"
    await verify_history(test_client,payload,uid,hid,other,"legacy-raid",proof,raid=room.id)


async def test_direct_room_private_snapshot_uses_original_holder(async_session,test_client):
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
    uid, hid, _ = await healthy(async_session)
    other, opponent, *_ = await setup(async_session, complete_grid=False)
    async_session.add(HeroStats(hero_id=opponent,health=60,speed=8,defense=6))
    await async_session.commit()
    room = await _room(async_session, creator_id=uid, mode=BattleRoomMode.one_v_one,
        team_a_ids=[uid], team_b_ids=[other], team_a_hero_ids=[hid], team_b_hero_ids=[opponent])
    room.ready_a,room.ready_b = [uid],[other]
    await async_session.commit()
    async with AsyncSessionLocal.begin() as db:
        prepared = await CombatV2RoomBridge(db).prepare_room_battle(room.id)
        assert "profile_pin" not in prepared.model_dump_json()
    route = f"/heroes/{hid}/combat-profile?battle_uuid={prepared.battle_uuid}"
    assert (await test_client.get(route,headers=headers(uid))).status_code==404
    async with AsyncSessionLocal() as db:
        await CombatV2SimulationPersistenceService(db).run_and_persist(prepared.initial_state)
        await db.commit()
    card = await get(test_client,route,uid)
    assert not card["advisory"] and card["resources"]["stamina"]["starting"]==100
    assert card["stats"]["stamina"]["effective"]==108
    assert (await test_client.get(route,headers=headers(other))).status_code==404
