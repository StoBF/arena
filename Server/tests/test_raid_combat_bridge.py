"""Guarded PostgreSQL smoke gates for the Phase 2D bridge."""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text

from app.core.config import settings
from app.database.models.raid_canonical import (
    CanonicalRaidRoom, RaidBossIdentity, RaidBossIncarnation,
    RaidCatalogVersion, RaidCanonicalRoomState, RaidCombatLinkage,
    RaidCombatLinkageStatus, RaidLifecycleLease, RaidLifecycleLeaseStatus, RaidRoomLockSnapshot,
)
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.arena.arena_loader import load_default_arena_definition
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.raid_combat_bridge import (
    RaidCombatBridgeError, RaidCombatBridgeService, RaidCombatInputAdapter,
)
from app.services.raid_lifecycle import RaidLifecycleWorkerService, now_utc


@pytest_asyncio.fixture(autouse=True)
async def cleanup_bridge_rows(async_session):
    yield
    await async_session.rollback()
    if async_session.bind.dialect.name == "postgresql":
        await async_session.execute(text("TRUNCATE TABLE combat_v2_battle_events, combat_v2_battle_checkpoints, combat_v2_replay_manifests, combat_v2_battle_participants, combat_v2_battles, raid_lifecycle_leases, raid_lifecycle_transitions, raid_room_lock_snapshots, raid_combat_linkages, raid_canonical_rooms, raid_boss_incarnations, raid_boss_identities, raid_catalog_versions RESTART IDENTITY CASCADE"))
        await async_session.commit()


def _snapshot(*, user_id: int, hero_id: int, team: str = "a", slot: int = 0, name: str = "Hero", combatant_id: str | None = None, attack_power: int = 10, max_hp: int = 100) -> dict:
    return CombatantSnapshot(
        combatant_id=combatant_id or f"hero:{hero_id}", hero_id=hero_id, user_id=user_id,
        team_id=team, slot_index=slot, display_name=name, primary_role="VANGUARD",
        health_base=100, stamina_base=100, defense_base=10, vision_base=10,
        speed_base=10, agility_base=10, luck_base=5, willpower_base=5,
        max_hp=max_hp, starting_hp=max_hp, starting_stamina=100, accuracy=100,
        evasion=0, critical_chance_pct=0, critical_resistance_pct=0,
        armor_efficiency=1, trauma_resistance_pct=0, recovery_speed=1,
        initiative=1, vision_range_cm=1000, attack_power=10,
        move_speed_cm_per_tick=20, basic_attack_range_cm=180,
        basic_attack_interval_ticks=10, preferred_range_cm=220,
        occupancy_radius_cm=45, order_stance="attack", order_primary_action="engage",
        snapshot_diagnostics={"actor_type": "player_hero" if team == "a" else "raid_boss"},
    ).model_dump(mode="json") | {"attack_power": attack_power}


@pytest.mark.asyncio
async def test_raid_bridge_builds_byte_identical_input(async_session, test_user, monkeypatch):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Phase 2D evidence requires PostgreSQL")
    monkeypatch.setattr(settings, "RAID_WRITES_ENABLED", True)
    monkeypatch.setattr(settings, "RAID_V2_ENABLED", True)
    monkeypatch.setattr(settings, "RAID_COMBAT_BRIDGE_ENABLED", True)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    suffix = uuid4().hex
    arena = load_default_arena_definition()
    catalog = RaidCatalogVersion(id=str(uuid4()), catalog_key=f"bridge-{suffix}", version=1, is_active=True, policy_snapshot={})
    canonical_code = f"boss-{suffix}"
    identity = RaidBossIdentity(id=str(uuid4()), catalog_version=catalog, canonical_code=canonical_code, display_name="Bridge Boss", category="SOLO", max_clans=1, max_heroes=5, arena_family="solo", balance_policy_version="v1", policy_snapshot={"boss_combatant": _snapshot(user_id=9000001, hero_id=9000001, team="b", name="Boss", combatant_id="ignored"), "presentation_boss_key": "raid_boss.oscar_creature_v1", "progression_policy": {"xp": 1}})
    async_session.add_all([catalog, identity]); await async_session.flush()
    incarnation = RaidBossIncarnation(id=str(uuid4()), boss_identity_id=identity.id, incarnation_sequence=1, state="CHALLENGED", deterministic_respawn_seed="seed", boss_state_snapshot={}, balance_policy_version="v1", arena_family="solo")
    room = CanonicalRaidRoom(id=str(uuid4()), incarnation_id=incarnation.id, creator_user_id=test_user.id, raid_leader_user_id=test_user.id, room_category="SOLO", state="STARTING", state_version=1, room_idempotency_key=f"room-{suffix}", clan_count_required=1, hero_count_required=1, is_active_challenge=True)
    payload = {"room_id": room.id, "incarnation_id": incarnation.id, "snapshot_version": 1, "combatants": [_snapshot(user_id=test_user.id, hero_id=700001)]}
    checksum = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    lock = RaidRoomLockSnapshot(id=str(uuid4()), room_id=room.id, snapshot_version=1, snapshot_checksum=checksum, snapshot_json=payload, rng_seed="seed", arena_id=arena.arena_id, arena_version=str(arena.arena_version), arena_checksum=arena.checksum, contribution_policy_version="v1", reward_policy_version="v1")
    linkage = RaidCombatLinkage(id=str(uuid4()), room_id=room.id, logical_operation_key=f"start-{suffix}", status="PENDING", attempt_number=1, max_attempts=3)
    async_session.add(incarnation); await async_session.flush()
    async_session.add(room); await async_session.flush()
    async_session.add_all([lock, linkage]); await async_session.commit()
    adapter = RaidCombatInputAdapter(async_session)
    first = await adapter.build(linkage)
    second = await adapter.build(linkage)
    assert first.canonical_bytes == second.canonical_bytes
    assert first.input_checksum == second.input_checksum
    assert first.initial_state.participants[-1].snapshot_diagnostics["actor_type"] == "raid_boss"
    assert first.initial_state.participants[-1].snapshot_diagnostics["canonical_boss_code"] == canonical_code
    assert first.initial_state.participants[-1].snapshot_diagnostics["presentation_boss_key"] == "raid_boss.oscar_creature_v1"
    # A deterministic adapter-only snapshot is not permission to run it.
    from app.services.battle_execution.contract import ExecutionError
    from app.services.battle_execution.raid_admission import enqueue_raid
    with pytest.raises(ExecutionError) as rejected:
        await enqueue_raid(async_session, linkage, first.initial_state)
    assert rejected.value.code == "EXECUTION_RESERVATION_MISMATCH"
    assert rejected.value.detail == "Missing frozen Raid sources"


@pytest.mark.asyncio
async def test_raid_bridge_rejects_missing_boss(async_session, test_user, monkeypatch):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Phase 2D evidence requires PostgreSQL")
    monkeypatch.setattr(settings, "RAID_WRITES_ENABLED", True); monkeypatch.setattr(settings, "RAID_V2_ENABLED", True); monkeypatch.setattr(settings, "RAID_COMBAT_BRIDGE_ENABLED", True); monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority"); monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    suffix = uuid4().hex; arena = load_default_arena_definition(); catalog = RaidCatalogVersion(id=str(uuid4()), catalog_key=f"missing-{suffix}", version=1, is_active=True, policy_snapshot={}); identity = RaidBossIdentity(id=str(uuid4()), catalog_version=catalog, canonical_code=f"missing-{suffix}", display_name="Missing", category="SOLO", max_clans=1, max_heroes=5, arena_family="solo", balance_policy_version="v1", policy_snapshot={}); async_session.add(catalog); await async_session.flush(); async_session.add(identity); await async_session.flush()
    incarnation = RaidBossIncarnation(id=str(uuid4()), boss_identity_id=identity.id, incarnation_sequence=1, state="CHALLENGED", deterministic_respawn_seed="seed", boss_state_snapshot={}, balance_policy_version="v1", arena_family="solo"); async_session.add(incarnation); await async_session.flush(); room = CanonicalRaidRoom(id=str(uuid4()), incarnation_id=incarnation.id, creator_user_id=test_user.id, raid_leader_user_id=test_user.id, room_category="SOLO", state="STARTING", state_version=1, room_idempotency_key=f"room-{suffix}", clan_count_required=1, hero_count_required=1, is_active_challenge=True); async_session.add(room); await async_session.flush(); payload={"combatants": [_snapshot(user_id=test_user.id, hero_id=700002)]}; checksum=hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest(); lock=RaidRoomLockSnapshot(id=str(uuid4()), room_id=room.id, snapshot_version=1, snapshot_checksum=checksum, snapshot_json=payload, rng_seed="seed", arena_id=arena.arena_id, arena_version="1", arena_checksum=arena.checksum, contribution_policy_version="v1", reward_policy_version="v1"); linkage=RaidCombatLinkage(id=str(uuid4()), room_id=room.id, logical_operation_key=f"start-{suffix}", status="PENDING", attempt_number=1, max_attempts=3); async_session.add_all([lock, linkage]); await async_session.commit()
    with pytest.raises(RaidCombatBridgeError) as exc:
        await RaidCombatInputAdapter(async_session).build(linkage)
    assert exc.value.code == "RAID_BOSS_DEFINITION_MISSING"


async def _admitted_raid(db, client, monkeypatch, worker):
    """An ordinary Raid whose battle is frozen in the shared queue, not yet fought."""
    from app.database.models.combat_execution import CombatExecutionJob
    from app.database.session import AsyncSessionLocal
    from app.services.raid_lifecycle import ActorContext, RaidRoomService
    from tests.test_raid_lifecycle import admin
    from tests.test_stage2_consent import view, vote
    from tests.test_stage2_profiles import healthy

    if db.bind.dialect.name != "postgresql":
        pytest.skip("Bounded Raid evidence requires PostgreSQL")
    for flag in ("RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED",
                 "BOUNDED_RAID_EXECUTION_ENABLED"):
        monkeypatch.setattr(settings, flag, True)
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)

    uid, hid, _ = await healthy(db)
    suffix = uuid4().hex
    catalog = RaidCatalogVersion(id=str(uuid4()), catalog_key=suffix, version=1, is_active=False, policy_snapshot={})
    boss = RaidBossIdentity(id=str(uuid4()), catalog_version=catalog, canonical_code=suffix,
        display_name="Bridge Boss", category="SOLO", max_clans=1, max_heroes=5,
        arena_family="solo", balance_policy_version="v1", policy_snapshot={
            "boss_combatant": _snapshot(user_id=900002, hero_id=900002, team="b", name="Boss",
                                         attack_power=1, max_hp=20),
            "progression_policy": {"xp": 1}})
    db.add_all([catalog, boss])
    await db.flush()
    incarnation = RaidBossIncarnation(id=str(uuid4()), boss_identity_id=boss.id, incarnation_sequence=1,
        state="ALIVE", deterministic_respawn_seed=suffix, boss_state_snapshot={},
        balance_policy_version="v1", arena_family="solo")
    db.add(incarnation)
    await db.commit()
    service = RaidRoomService(db)
    actor = ActorContext(uid, "user")
    room = await service.create(actor, incarnation_id=incarnation.id, category="SOLO", idempotency_key=str(uuid4()))
    await service.join(actor, room_id=room.id, hero_id=hid, operation_key=str(uuid4()))
    await service.queue(actor, room_id=room.id, operation_key=str(uuid4()))
    await service.claim_next(admin(), incarnation_id=incarnation.id, operation_key=str(uuid4()))
    await service.lock(actor, room_id=room.id, operation_key=str(uuid4()))
    url = f"/raid-v2/rooms/{room.id}"
    token, _ = await view(client, url, uid, hid)
    ready = await vote(client, url, uid, True, token, hero=hid)
    assert ready.status_code == 200, ready.text
    link = await service.start(actor, room_id=room.id, operation_key=str(uuid4()), early=True)
    async with AsyncSessionLocal() as reader:
        admitted = await RaidCombatBridgeService(reader, worker_id=worker).run_once()
        assert admitted is not None and admitted.id == link.id
        assert admitted.status == RaidCombatLinkageStatus.IN_PROGRESS.value, admitted.last_error_code
        assert admitted.combat_battle_uuid
        job_id = await reader.scalar(select(CombatExecutionJob.job_id).where(
            CombatExecutionJob.battle_uuid == admitted.combat_battle_uuid))
        assert job_id
    return link, job_id, hid


async def _committed_package(db, client, monkeypatch, worker):
    """Stop at a real durable boundary: Combat committed, Raid not yet finalized."""
    from tests.test_stage2_journey import run_job

    link, job_id, hid = await _admitted_raid(db, client, monkeypatch, worker)
    payload, _ = await run_job(job_id, handoff=False)
    assert payload["physical_sources"][0]["hero_id"] == hid
    assert "arena_policy" not in payload
    await db.refresh(link)
    assert link.combat_battle_uuid == payload["battle_uuid"]
    assert link.status == RaidCombatLinkageStatus.IN_PROGRESS.value
    assert await db.scalar(text(
        "SELECT count(*) FROM raid_lifecycle_transitions WHERE operation_key=:key"
    ), {"key": f"raid-combat-finalized:{link.id}"}) == 0
    assert await db.scalar(text(
        "SELECT count(*) FROM combat_v2_battles b JOIN combat_v2_replay_manifests m ON m.battle_id=b.id "
        "WHERE b.battle_uuid=:uuid AND b.status='completed' AND m.manifest_json->'summary'->>'status'='completed'"
    ), {"uuid": link.combat_battle_uuid}) == 1
    return link


@pytest.mark.asyncio
async def test_raid_bridge_executes_one_authoritative_package(async_session, test_client, monkeypatch):
    linkage = await _committed_package(async_session, test_client, monkeypatch, "phase2h-bridge-release")
    bridge = RaidCombatBridgeService(async_session, worker_id="phase2h-bridge-release")
    result = await bridge.run_once()
    assert result is not None and result.id == linkage.id
    assert (result.status.value if hasattr(result.status, "value") else result.status) == "COMPLETED", result.last_error_code
    assert result.combat_battle_uuid
    lease = await async_session.scalar(select(RaidLifecycleLease).where(RaidLifecycleLease.lease_key == f"raid-combat-bridge:{linkage.id}"))
    assert lease is not None and lease.status == RaidLifecycleLeaseStatus.RELEASED.value
    duplicate = await RaidCombatBridgeService(async_session).execute(linkage.id)
    assert duplicate.combat_battle_uuid == result.combat_battle_uuid


@pytest.mark.asyncio
async def test_completed_package_recovers_after_bridge_worker_loss(async_session, test_client, monkeypatch):
    """Lose the worker after the real package commit, before Raid finalization."""
    monkeypatch.setattr(settings, "RAID_WORKER_ENABLED", True)
    linkage = await _committed_package(async_session, test_client, monkeypatch, "recover-first")
    # Only the lease expires: never undo a finalization or fabricate a reservation.
    lease = await async_session.scalar(select(RaidLifecycleLease).where(RaidLifecycleLease.lease_key == f"raid-combat-bridge:{linkage.id}"))
    assert lease is not None
    lease.owner_id = "lost-worker"
    lease.status = RaidLifecycleLeaseStatus.CLAIMED.value
    lease.lease_expires_at = now_utc() - timedelta(seconds=1)
    await async_session.commit()
    recovered = await RaidLifecycleWorkerService(async_session).recover_expired_leases()
    await async_session.refresh(linkage); await async_session.refresh(lease)
    assert recovered == 1
    assert linkage.status == RaidCombatLinkageStatus.FAILED_RETRYABLE.value
    assert linkage.last_error_code == "RAID_BRIDGE_LEASE_EXPIRED_AFTER_COMPLETED_PACKAGE"
    assert lease.status == RaidLifecycleLeaseStatus.RELEASED.value
    assert await RaidCombatBridgeService(async_session, worker_id="recover-final").run_once() is not None
    await async_session.refresh(linkage)
    assert linkage.status == RaidCombatLinkageStatus.COMPLETED.value, linkage.last_error_code
    battle_uuid = str(linkage.combat_battle_uuid)
    assert await async_session.scalar(text("SELECT COUNT(*) FROM combat_v2_battles WHERE battle_uuid=:uuid"), {"uuid": battle_uuid}) == 1
    assert await async_session.scalar(text("SELECT COUNT(*) FROM combat_v2_replay_manifests WHERE battle_id=(SELECT id FROM combat_v2_battles WHERE battle_uuid=:uuid)"), {"uuid": battle_uuid}) == 1
