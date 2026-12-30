"""Focused actual owned-UNIT Raid contracts; synthetic setup is not player proof."""
import asyncio
import copy
import json
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text

from app.core.config import settings
from app.core import mvp_raid_profile as local_raid
from app.database.models.hero import Hero
from app.database.models.raid_canonical import (
    CanonicalRaidRoom, RaidBossIdentity, RaidBossIncarnation, RaidCombatLinkage,
    RaidHeroReservation, RaidRoomLockSnapshot, RaidCatalogVersion, RaidLifecycleLease,
)
from app.database.models.combat_v2 import CombatV2Battle, CombatV2BattleEvent, CombatV2ReplayManifest
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services.combat_v2.hero_combat_input import RaidProjectionContext
from app.services.combat_v2.raid_profile_contract import RaidAdmissionError
from app.services.combat_v2.skill_compiler import compile_hero_skills
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from app.services.equipment import EquipmentService
from app.services.item_ownership import ItemOwnershipService
from app.services.mvp_pulse_catalogue import install_mvp_pulses
from app.services.mvp_raid_input import boss_definition, project_saved_hero
from app.services.raid_combat_bridge import RaidCombatBridgeService, RaidCombatInputAdapter
from app.services.raid_lifecycle import (
    ActorContext, RaidCatalogService, RaidIncarnationService, RaidLifecycleError,
    RaidLifecycleWorkerService, RaidRoomService, now_utc,
)
from tests.test_crafting_completion import _fixture
from tests.test_hero_generation_integrity import account
from tests.test_mvp07_raid_integrity import isolated_raid_target


@pytest_asyncio.fixture(autouse=True)
async def cleanup_local_raids(async_session):
    yield
    await async_session.rollback()
    # TRUNCATE CASCADE does not run the row-level activity projection trigger.
    await async_session.execute(text("""
        UPDATE raid_hero_reservations SET state='RELEASED', released_at=clock_timestamp(),
            terminal_at=clock_timestamp(), release_reason='fixture teardown'
        WHERE state <> 'RELEASED'
    """))
    await async_session.commit()
    await async_session.execute(text("TRUNCATE TABLE raid_lifecycle_leases, raid_lifecycle_transitions, raid_catalog_versions CASCADE"))
    await async_session.commit()


async def raid_case(session, client, monkeypatch, *, locked=True, equipped=True, profile_fixture=False):
    """Normal generated heroes plus explicit test-only recipe/gear/catalog rows."""
    a, ah = await account(session)
    b, bh = await account(session)
    user = await session.get(User, b)
    recipe, material, artifact, _ = await _fixture(session, user, duration=2, quantity=1)
    artifact.bonus_luck = 1
    if profile_fixture:
        for field in ("health","defense","luck","speed","agility","intelligence"):
            setattr(artifact, "bonus_"+field, 0)
        artifact.bonus_strength, artifact.bonus_endurance = 5, 3
    await session.commit()
    for key, value in dict(MVP_RAID_PROFILE=local_raid.PROFILE,
            MVP_RAID_MATERIAL_TEMPLATE_ID=material.id,
            MVP_RAID_OWNED_DATA_DIRECTORY=str(local_raid.OWNED_DATA),
            MVP_RAID_ACTIVATION_ID=str(uuid4()), RAID_V2_ENABLED=True,
            RAID_WRITES_ENABLED=True, RAID_WORKER_ENABLED=True,
            RAID_COMBAT_BRIDGE_ENABLED=True, COMBAT_V2_AUTHORITY_MODE="full_authority",
            COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY=False).items():
        monkeypatch.setattr(settings, key, value)
    await install_mvp_pulses(session)
    await session.commit()
    heroes = []
    for headers in (ah, bh):
        response = await client.post("/heroes/generate", headers=dict(headers, **{"Idempotency-Key": str(uuid4())}),
            json={"locale": "en", "boost_amount": 0})
        assert response.status_code == 200, response.text
        heroes.append(response.json()["id"])
    if profile_fixture:
        saved = await session.get(Hero, heroes[1], populate_existing=True)
        saved.hero_generation_level = 1
        saved.max_hp_override = None
        saved.current_hp = 140
        for field, value in dict(health=100, stamina=100, defense=10, agility=10,
                                 vision=10, speed=10, luck=5, willpower=5).items():
            setattr(saved.stats, field, value)
        await session.commit()
    item = None
    if equipped:
        item = await ItemOwnershipService(session).create_reward_item(b, artifact.id,
            provenance={"test": "MVP07 fixture only, no player grant"})
        await session.commit()
        await session.refresh(artifact, ["property_revision"])
        await EquipmentService(session).equip_item_instance(heroes[1], b, item.item_instance_id,
            "artifact", expected_version=item.version, expected_template_revision=artifact.property_revision)
        await session.commit()
    material_snapshot = await local_raid.material_snapshot(session)
    definition = boss_definition(material_snapshot)
    admin = ActorContext(a, "admin", "ADMIN")
    publication = await RaidCatalogService(session).publish(admin, operation_key=str(uuid4()),
        catalog_key=local_raid.PROFILE, bosses=[definition], policy_snapshot={"local_profile": local_raid.marker()})
    identity = await session.scalar(select(RaidBossIdentity).where(RaidBossIdentity.catalog_version_id == publication.catalog_version_id))
    incarnation = await RaidIncarnationService(session).schedule(admin, identity_id=identity.id, operation_key=str(uuid4()))
    await RaidIncarnationService(session).open_due(admin, incarnation_id=incarnation.id, operation_key=str(uuid4()))
    actors = [ActorContext(a), ActorContext(b)]
    room = await RaidRoomService(session).create(actors[0], incarnation_id=incarnation.id,
        category="SOLO", idempotency_key=str(uuid4()))
    joins = []
    for actor, hid in zip(actors, heroes):
        key = str(uuid4())
        participant = await RaidRoomService(session).join(actor, room_id=room.id, hero_id=hid, operation_key=key)
        joins.append((participant.id, key))
    result = dict(users=[a,b], headers=[ah,bh], heroes=heroes, actors=actors,
        room=room.id, incarnation=incarnation.id, identity=identity.id,
        definition=definition, joins=joins, material=material.id, recipe=recipe.id,
        artifact=artifact.id, equipped_instance=item.item_instance_id if item else None)
    if locked:
        await RaidRoomService(session).queue(actors[0], room_id=room.id, operation_key=str(uuid4()))
        worker = await RaidLifecycleWorkerService(session).run_once()
        assert worker["claimed"] == 1
        lock = await RaidRoomService(session).lock(actors[0], room_id=room.id, operation_key=str(uuid4()))
        result["lock"] = lock.id
        result["votes"] = await ready_votes(session, room.id)
    return result


async def ready_votes(session, room_id):
    """Ready is bound to the exact lock and to each hero's readiness version."""
    return dict((await session.execute(text("""
        SELECT hero_id,readiness_state_version FROM raid_room_participants
         WHERE room_id=:room AND participant_state='ACTIVE'
    """), {"room": room_id})).all())


async def start_case(session, case):
    for actor, hid in zip(case["actors"], case["heroes"]):
        await RaidRoomService(session).ready(actor, room_id=case["room"], hero_id=hid,
            ready=True, operation_key=str(uuid4()), expected_readiness_version=case["votes"][hid],
            expected_lock_id=case["lock"])
    return await RaidRoomService(session).start(case["actors"][0], room_id=case["room"], operation_key=str(uuid4()), early=True)


@pytest.mark.asyncio
async def test_committed_input_uses_saved_abilities_equipment_and_frozen_boss(async_session, test_client, monkeypatch):
    case = await raid_case(async_session, test_client, monkeypatch)
    linkage = await start_case(async_session, case)
    value = await RaidCombatInputAdapter(async_session).build(linkage)
    assert value.initial_state.mode == "raid" and value.initial_state.combat_profile == "raid_full_hero_v2"
    assert (value.initial_state.schema_version, value.initial_state.replay_schema_version,
        value.initial_state.event_schema_version, value.initial_state.checkpoint_schema_version,
        value.initial_state.anatomy_version) == (3,3,2,2,2)
    loaded = await CombatSnapshotBuilder(async_session)._load_roster_heroes(case["heroes"])
    for hid in case["heroes"]:
        snap = next(p for p in value.initial_state.participants if p.hero_id == hid and p.team_id == "a")
        compiled, _ = compile_hero_skills(hero=loaded[hid], tick_rate=10)
        assert [s.model_dump() for s in snap.skills] == [s.model_dump() for s in compiled]
        assert snap.hero_stat_contract["innate"]["luck"] == loaded[hid].stats.luck
        assert snap.hero_stat_contract["equipment"]["luck"] == int(hid == case["heroes"][1])
        assert snap.luck_base == loaded[hid].stats.luck + int(hid == case["heroes"][1])
        assert snap.equipment_bonus == {}  # effective primary values already include it once
    identity = await async_session.get(RaidBossIdentity, case["identity"])
    identity.policy_snapshot = {"boss_combatant": {"unsupported": "later content"}}
    await async_session.commit()
    monkeypatch.setattr(settings, "MVP_RAID_PROFILE", "")
    repeated = await RaidCombatInputAdapter(async_session).build(linkage)
    assert repeated.canonical_bytes == value.canonical_bytes
    assert value.initial_state.participants[-1].snapshot_diagnostics["actor_type"] == "raid_boss"
    assert value.initial_state.participants[-1].max_hp == 229


@pytest.mark.asyncio
@pytest.mark.parametrize("payload", [{"unsupported_flight": True}, {"catalog_id": -1}])
async def test_local_input_rejects_unsupported_mechanics_and_wrong_provenance(async_session, test_client, monkeypatch, payload):
    case = await raid_case(async_session, test_client, monkeypatch, locked=False, equipped=False)
    loaded = await CombatSnapshotBuilder(async_session)._load_roster_heroes(case["heroes"])
    hero = loaded[case["heroes"][0]]
    hero.skills[0].payload_json = json.dumps(payload)
    with pytest.raises(RaidAdmissionError):
        project_saved_hero(hero, RaidProjectionContext(0, None))
    assert json.loads(hero.skills[0].payload_json) == payload
    await async_session.rollback()


@pytest.mark.asyncio
async def test_membership_intent_foreign_hero_and_five_total_capacity(async_session, test_client, monkeypatch):
    case = await raid_case(async_session, test_client, monkeypatch, locked=False, equipped=False)
    foreign, _ = await account(async_session)
    with pytest.raises(RaidLifecycleError) as denied:
        await RaidRoomService(async_session).queue(ActorContext(foreign), room_id=case["room"], operation_key=str(uuid4()))
    assert denied.value.status_code == 403
    await async_session.rollback()
    with pytest.raises(RaidLifecycleError) as mismatch:
        await RaidRoomService(async_session).join(case["actors"][1], room_id=case["room"],
            hero_id=case["heroes"][0], operation_key=case["joins"][0][1])
    assert mismatch.value.code == "RAID_OPERATION_KEY_CONFLICT"
    await async_session.rollback()
    with pytest.raises(RaidLifecycleError) as owner:
        await RaidRoomService(async_session).join(case["actors"][1], room_id=case["room"], hero_id=case["heroes"][0], operation_key=str(uuid4()))
    assert owner.value.code == "RAID_HERO_OWNERSHIP_FORBIDDEN"
    await async_session.rollback()
    for index in range(4):
        response = await test_client.post("/heroes/generate", headers=case["headers"][index%2], json={"locale":"en","boost_amount":0})
        assert response.status_code == 200, response.text
        hid = response.json()["id"]
        if index < 3:
            await RaidRoomService(async_session).join(case["actors"][index%2], room_id=case["room"], hero_id=hid, operation_key=str(uuid4()))
        else:
            with pytest.raises(RaidLifecycleError) as full:
                await RaidRoomService(async_session).join(case["actors"][index%2], room_id=case["room"], hero_id=hid, operation_key=str(uuid4()))
            assert full.value.code == "RAID_ROOM_FULL"
            await async_session.rollback()
    assert await async_session.scalar(text("SELECT count(*) FROM raid_room_participants WHERE room_id=:room"), {"room":case["room"]}) == 5


@pytest.mark.asyncio
async def test_concurrent_ready_start_has_one_committed_encounter(async_session, test_client, monkeypatch):
    case = await raid_case(async_session, test_client, monkeypatch)
    async def ready(actor, hid):
        async with AsyncSessionLocal() as db:
            return await RaidRoomService(db).ready(actor, room_id=case["room"], hero_id=hid, ready=True,
                operation_key=str(uuid4()), expected_readiness_version=case["votes"][hid], expected_lock_id=case["lock"])
    await asyncio.gather(*(ready(a,h) for a,h in zip(case["actors"], case["heroes"])))
    async def start():
        async with AsyncSessionLocal() as db:
            return (await RaidRoomService(db).start(case["actors"][0], room_id=case["room"], operation_key=str(uuid4()), early=True)).id
    first, second = await asyncio.gather(start(), start())
    assert first == second
    assert await async_session.scalar(select(func.count()).select_from(RaidCombatLinkage).where(RaidCombatLinkage.room_id==case["room"])) == 1


@pytest.mark.asyncio
async def test_local_workers_leave_unrelated_incarnation_room_linkage_and_lease_untouched(async_session, test_client, monkeypatch):
    case = await raid_case(async_session, test_client, monkeypatch)
    catalog = RaidCatalogVersion(id=str(uuid4()), catalog_key="unrelated-unit-fixture", version=1, is_active=False, policy_snapshot={})
    identity = RaidBossIdentity(id=str(uuid4()), catalog_version=catalog, canonical_code="unrelated-unit-fixture",
        display_name="Unrelated", category="SOLO", max_clans=1, max_heroes=5, arena_family="solo",
        balance_policy_version="legacy-fixture", policy_snapshot={})
    async_session.add_all([catalog, identity]); await async_session.flush()
    incarnation = RaidBossIncarnation(id=str(uuid4()), boss_identity_id=identity.id,
        incarnation_sequence=1, state="SCHEDULED", deterministic_respawn_seed="unrelated",
        boss_state_snapshot={}, balance_policy_version="legacy-fixture", arena_family="solo")
    async_session.add(incarnation); await async_session.flush()
    room = CanonicalRaidRoom(id=str(uuid4()), incarnation_id=incarnation.id,
        creator_user_id=case["users"][0], raid_leader_user_id=case["users"][0], room_category="SOLO",
        state="PREPARING", state_version=1, room_idempotency_key=str(uuid4()),
        clan_count_required=1, hero_count_required=1, capacity_snapshot={"max_heroes":5},
        preparing_last_activity_at=now_utc()-timedelta(hours=1))
    async_session.add(room); await async_session.flush()
    linkage = RaidCombatLinkage(id=str(uuid4()), room_id=room.id, logical_operation_key=str(uuid4()), status="PENDING")
    lease = RaidLifecycleLease(id=str(uuid4()), lease_key=str(uuid4()), subject_type="INCARNATION",
        subject_id=incarnation.id, owner_id="unrelated", status="CLAIMED", lease_expires_at=now_utc()-timedelta(minutes=1), heartbeat_at=now_utc()-timedelta(minutes=2))
    async_session.add_all([linkage, lease]); await async_session.commit()
    before = (await async_session.execute(text("SELECT to_jsonb(r) FROM raid_canonical_rooms r WHERE id=:id"), {"id":room.id})).scalar_one()
    assert await RaidCombatBridgeService(async_session).claim_pending() is None
    value = await RaidLifecycleWorkerService(async_session).run_once()
    assert value == dict(opened=0, expired=0, recovered_leases=0, claimed=0)
    await async_session.refresh(incarnation); await async_session.refresh(linkage); await async_session.refresh(lease)
    assert incarnation.state.value == "SCHEDULED" and linkage.status.value == "PENDING" and lease.status.value == "CLAIMED"
    assert (await async_session.execute(text("SELECT to_jsonb(r) FROM raid_canonical_rooms r WHERE id=:id"), {"id":room.id})).scalar_one() == before


@pytest.mark.asyncio
async def test_stale_bridge_cannot_release_or_submit_after_same_worker_takeover(async_session, test_client, monkeypatch):
    from app.services.raid_combat_bridge import RaidCombatBridgeError

    case = await raid_case(async_session, test_client, monkeypatch)
    linkage_id = (await start_case(async_session, case)).id
    key = "raid-combat-bridge:" + linkage_id
    async with AsyncSessionLocal() as first, AsyncSessionLocal() as second:
        old = RaidCombatBridgeService(first, worker_id="replica")
        new = RaidCombatBridgeService(second, worker_id="replica")
        assert (await old.claim_pending()).id == linkage_id
        async with AsyncSessionLocal.begin() as db:
            await db.execute(text("UPDATE raid_lifecycle_leases SET lease_expires_at=clock_timestamp() WHERE lease_key=:k"),
                             {"k": key})
        assert await RaidLifecycleWorkerService(second).recover_expired_leases() == 1
        assert (await new.claim_pending()).id == linkage_id
        assert not await old.heartbeat(linkage_id)
        assert not await old.release_lease(linkage_id, failed=True)
        with pytest.raises(RaidCombatBridgeError) as error:
            await old.execute(linkage_id)
        assert error.value.code == "RAID_BRIDGE_STALE_ATTEMPT"
        await first.rollback()
        assert await new.heartbeat(linkage_id)
        assert await new.release_lease(linkage_id)
    async with AsyncSessionLocal() as db:
        assert (await db.get(RaidCombatLinkage, linkage_id)).combat_battle_uuid is None
        assert await db.scalar(text(
            "SELECT count(*) FROM hero_activity_claims WHERE operation_id=:r"), {"r":case["room"]}) == 2


@pytest.mark.asyncio
async def test_bounded_raid_worker_exact_room_and_one_nonfatal_result(async_session, test_client, monkeypatch):
    """Default deployed bridge: submission is not a completed simulation."""
    from app.database.models.combat_execution import CombatExecutionJob
    from app.services.battle_execution.contract import ExecutionError, ExecutionPolicy
    from app.services.battle_execution.execution import execute
    from app.services.battle_execution.store import ExecutionStore
    from app.services.physical_loadout import verify_execution_sources

    assert settings.BOUNDED_RAID_EXECUTION_ENABLED
    case = await raid_case(async_session, test_client, monkeypatch)
    linkage_id = (await start_case(async_session, case)).id
    async with AsyncSessionLocal() as db:
        admitted = await RaidCombatBridgeService(db).run_once()
        assert admitted.id == linkage_id
        job = await db.scalar(select(CombatExecutionJob).where(
            CombatExecutionJob.battle_uuid == admitted.combat_battle_uuid))
        assert job is not None and job.state == "QUEUED"
        with pytest.raises(ExecutionError, match="EXECUTION_RESERVATION_MISMATCH"):
            await verify_execution_sources(db, {**job.payload, "battle_uuid": str(uuid4())})
        from dataclasses import fields
        policy = ExecutionPolicy(**{f.name: job.policy_json[f.name] for f in fields(ExecutionPolicy)})
        assert policy.sha256 == job.policy_checksum
        job_id, source_hash = job.job_id, job.source_sha256
    async with AsyncSessionLocal.begin() as db:
        await db.execute(text("""
            SELECT pg_sleep(GREATEST(0, EXTRACT(epoch FROM eligible_at - clock_timestamp())))
              FROM combat_execution_jobs WHERE job_id=:job
        """), {"job": job_id})
        store = ExecutionStore(db, policy)
        lease = await store.claim("raid-runner", source_sha256=source_hash)
        assert lease and lease.job_id == job_id
    async with AsyncSessionLocal.begin() as db:
        store = ExecutionStore(db, policy)
        await store.start(lease)
        payload = await store.load_payload(lease)
    artifact, metrics = await asyncio.to_thread(execute, payload, secret=lease.secret)
    assert metrics["events"] > 0
    async with AsyncSessionLocal.begin() as db:
        await ExecutionStore(db, policy).stage(lease, artifact)
    async with AsyncSessionLocal.begin() as db:
        store = ExecutionStore(db, policy)
        await store.finalize(lease)
        await store.confirm_finalization(lease)
    async with AsyncSessionLocal() as db:
        result = await RaidCombatBridgeService(db).run_once()
        assert result.id == linkage_id and result.status == "COMPLETED"
    async with AsyncSessionLocal() as db:
        assert await RaidCombatBridgeService(db).run_once() is None
        assert (await db.get(CombatExecutionJob, job_id)).state == "COMPLETED"
        assert await db.scalar(text(
            "SELECT count(*) FROM hero_activity_claims WHERE operation_id=:r"), {"r":case["room"]}) == 0
        assert await db.scalar(text(
            "SELECT count(*) FROM raid_lifecycle_transitions WHERE room_id=:r AND operation='RAID_COMBAT_FINALIZED'"
        ), {"r":case["room"]}) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("terminal", ["ordinary", "time_limit_defeat", "technical_cancel"])
async def test_real_kernel_nonfatal_terminal_releases_and_reuses_one_package(async_session, test_client, monkeypatch, terminal):
    # These fault injections target the original synchronous persistence service.
    # The independent test above goes through the default bounded execution store.
    monkeypatch.setattr(settings, "BOUNDED_RAID_EXECUTION_ENABLED", False)
    case = await raid_case(async_session, test_client, monkeypatch)
    linkage = await start_case(async_session, case)
    before = (await async_session.execute(text("SELECT to_jsonb(h) FROM heroes h WHERE id=ANY(:ids) ORDER BY id"), {"ids":case["heroes"]})).scalars().all()
    boss = await async_session.get(RaidBossIdentity, case["identity"])
    progression = (boss.current_xp, boss.current_level, boss.evolution_tier, boss.state_version)
    if terminal == "time_limit_defeat":
        from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
        original = CombatV2SimulationPersistenceService.run_and_persist
        async def bounded(self, initial_state, **kwargs):
            return await original(self, initial_state, max_ticks=1)
        monkeypatch.setattr(CombatV2SimulationPersistenceService, "run_and_persist", bounded)
    elif terminal == "technical_cancel":
        from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
        def fault(self, context):
            raise RuntimeError("Controlled UNIT simulation failure; no victory")
        monkeypatch.setattr(CombatV2SimulationKernel, "_process_tick", fault)
    result = await RaidCombatBridgeService(async_session).execute(linkage.id)
    battle = await async_session.scalar(select(CombatV2Battle).where(CombatV2Battle.battle_uuid==result.combat_battle_uuid))
    assert battle is not None
    if terminal == "technical_cancel":
        assert str(result.outcome) == "TECHNICAL_FAILURE" and str(result.status) == "FAILED_TERMINAL"
        assert battle.status == "cancelled" and battle.winner_team is None
    else:
        assert str(result.status) == "COMPLETED" and battle.status == "completed"
        if terminal == "time_limit_defeat":
            assert str(result.outcome) == "BOSS_VICTORY" and battle.winner_team == "b"
        duplicate = await RaidCombatBridgeService(async_session).execute(linkage.id)
        assert duplicate.combat_battle_uuid == result.combat_battle_uuid
    after = (await async_session.execute(text("SELECT to_jsonb(h) FROM heroes h WHERE id=ANY(:ids) ORDER BY id"), {"ids":case["heroes"]})).scalars().all()
    assert after == before
    await async_session.refresh(boss)
    assert (boss.current_xp, boss.current_level, boss.evolution_tier, boss.state_version) == progression
    assert await async_session.scalar(select(func.count()).select_from(RaidHeroReservation).where(RaidHeroReservation.room_id==case["room"], RaidHeroReservation.state!="RELEASED")) == 0
    assert await async_session.scalar(text("SELECT count(*) FROM raid_lifecycle_transitions WHERE operation='BOSS_PROGRESSION_APPLIED'")) == 0
    assert await async_session.scalar(select(func.count()).select_from(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id==battle.id)) == 1
    if terminal == "ordinary":
        assert await async_session.scalar(select(func.count()).select_from(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id==battle.id, CombatV2BattleEvent.event_type=="DAMAGE")) > 0

