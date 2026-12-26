"""Guarded PostgreSQL Phase 2E contribution/settlement gates."""
from __future__ import annotations

import hashlib
import json
from decimal import Decimal
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import func, select, text

from app.core.config import settings
from app.database.models.combat_v2 import (
    CombatV2Battle, CombatV2BattleCheckpoint, CombatV2BattleEvent,
    CombatV2BattleParticipant, CombatV2ReplayManifest,
)
from app.database.models.raid_canonical import (
    CanonicalRaidRoom, RaidBossIdentity, RaidBossIncarnation,
    RaidCatalogVersion, RaidCombatLinkage, RaidContributionSnapshot,
    RaidLifecycleLease, RaidOutbox, RaidRewardSettlement,
    RaidRoomLockSnapshot, RaidSettlementEffect,
)
from app.database.models.hero import Hero, HeroRole
from app.database.models.models import Item, ItemInstance, ItemOwnership, ItemLocationState, ItemType
from app.services.combat_v2.arena.arena_loader import load_default_arena_definition
from app.services.raid_contribution import RaidContributionService, RaidContributionError
from app.services.raid_reward_settlement import RaidRewardSettlementService, RaidSettlementError
from app.services.raid_settlement_worker import RaidSettlementWorkerService


@pytest_asyncio.fixture(autouse=True)
async def cleanup_phase2e(async_session):
    yield
    await async_session.rollback()
    if async_session.bind.dialect.name == "postgresql":
        # Exercise the actual transition trigger before the test-only catalog
        # truncation, which would otherwise bypass per-hero claim release.
        await async_session.execute(text("""
            UPDATE raid_hero_reservations SET state='RELEASED', released_at=clock_timestamp(),
                terminal_at=clock_timestamp(), release_reason='fixture teardown'
            WHERE state <> 'RELEASED'
        """))
        await async_session.commit()
        await async_session.execute(text("TRUNCATE TABLE currency_transactions, raid_outbox, raid_settlement_effects, raid_reward_settlements, raid_contribution_snapshots, combat_v2_battle_events, combat_v2_battle_checkpoints, combat_v2_replay_manifests, combat_v2_battle_participants, combat_v2_battles, raid_lifecycle_leases, raid_room_lock_snapshots, raid_combat_linkages, raid_canonical_rooms, raid_boss_incarnations, raid_boss_identities, raid_catalog_versions RESTART IDENTITY CASCADE"))
        await async_session.commit()


def _policy(*, effect_type: str = "CURRENCY") -> dict:
    entry = {"key": "personal-currency", "scope": "PERSONAL", "effect_type": effect_type, "base_amount": 100, "guaranteed": True, "contribution_scaled": True}
    return {"schema_version": 1, "version": "raid-reward-v1", "entries": [entry], "contribution_probability_cap": 0.75}


async def _completed_fixture(async_session, test_user, *, outcome: str = "RAIDERS_VICTORY", reward_policy: dict | None = None):
    suffix = uuid4().hex
    arena = load_default_arena_definition()
    hero = await async_session.scalar(select(Hero).where(Hero.id == 700001))
    if hero is None:
        hero = Hero(id=700001, owner_id=test_user.id, name="Phase 2E Hero", primary_role=HeroRole.VANGUARD)
        async_session.add(hero)
        await async_session.flush()
    catalog = RaidCatalogVersion(id=str(uuid4()), catalog_key=f"phase2e-{suffix}", version=1, is_active=True, policy_snapshot={})
    identity = RaidBossIdentity(id=str(uuid4()), catalog_version=catalog, canonical_code=f"phase2e-{suffix}", display_name="Phase 2E Boss", category="SOLO", max_clans=1, max_heroes=5, arena_family="solo", balance_policy_version="v1", policy_snapshot={})
    incarnation = RaidBossIncarnation(id=str(uuid4()), boss_identity_id=identity.id, incarnation_sequence=1, state="DEFEATED" if outcome == "RAIDERS_VICTORY" else "ALIVE", deterministic_respawn_seed="seed", boss_state_snapshot={}, balance_policy_version="v1", arena_family="solo")
    room = CanonicalRaidRoom(id=str(uuid4()), incarnation_id=incarnation.id, creator_user_id=test_user.id, raid_leader_user_id=test_user.id, room_category="SOLO", state="COMPLETED", state_version=3, room_idempotency_key=f"room-{suffix}", clan_count_required=1, hero_count_required=1, is_active_challenge=False)
    payload = {"snapshot_version": 1, "combatants": [], "participants": [{"hero_id": 700001, "user_id": test_user.id, "clan_id": None}], "boss_state": {"identity_id": identity.id, "incarnation_id": incarnation.id, "level": 1, "evolution_tier": 0}, "contribution_policy": {"schema_version": 1, "version": "raid-contribution-v1", "weights": {"damage": 1.0}, "minimum_share": 0.01}, "reward_policy": reward_policy or _policy()}
    lock = RaidRoomLockSnapshot(id=str(uuid4()), room_id=room.id, snapshot_version=1, snapshot_checksum=hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest(), snapshot_json=payload, rng_seed="seed", arena_id=arena.arena_id, arena_version=str(arena.arena_version), arena_checksum=arena.checksum, contribution_policy_version="raid-contribution-v1", reward_policy_version="raid-reward-v1")
    linkage = RaidCombatLinkage(id=str(uuid4()), room_id=room.id, logical_operation_key=f"link-{suffix}", combat_battle_uuid=str(uuid4()), attempt_number=1, max_attempts=3, status="COMPLETED", outcome=outcome)
    async_session.add_all([catalog, identity])
    await async_session.flush()
    async_session.add(incarnation)
    await async_session.flush()
    async_session.add(room)
    await async_session.flush()
    async_session.add_all([lock, linkage])
    await async_session.flush()
    battle = CombatV2Battle(battle_uuid=linkage.combat_battle_uuid, room_id=None, mode="one_v_one", arena_id=arena.arena_id, status="completed", sim_version="phase2e", engine_version="combat-v2", event_schema_version=1, replay_schema_version=1, checkpoint_schema_version=1, arena_schema_version=1, arena_checksum=arena.checksum, tick_rate=10, seed_fingerprint="seed", snapshot_checksum=lock.snapshot_checksum, winner_team="a", total_ticks=10, total_events=2, summary_json={"status": "completed", "winner_team": "a", "total_ticks": 10, "total_events": 2})
    async_session.add(battle)
    await async_session.flush()
    async_session.add_all([
        CombatV2BattleParticipant(battle_id=battle.id, combatant_id="hero:700001", hero_id=700001, user_id=test_user.id, team_id="a", slot_index=0, display_name="Hero", primary_role="VANGUARD", spawn_x_cm=-100, spawn_z_cm=0, spawn_facing_deg=0, snapshot_json={}),
        CombatV2BattleParticipant(battle_id=battle.id, combatant_id="raid-boss:test", hero_id=900000, user_id=900000, team_id="b", slot_index=0, display_name="Boss", primary_role="raid_boss", spawn_x_cm=100, spawn_z_cm=0, spawn_facing_deg=180, snapshot_json={}),
    ])
    async_session.add_all([
        CombatV2BattleEvent(battle_id=battle.id, seq=0, tick=1, time_ms=100, phase="ENGAGEMENT", event_type="DAMAGE", event_schema_version=1, actor_combatant_id="hero:700001", primary_target_combatant_id="raid-boss:test", target_ids_json=["raid-boss:test"], payload_json={"amount": 80, "remaining_hp": 0, "missed": False, "dodged": False}),
        CombatV2BattleEvent(battle_id=battle.id, seq=1, tick=10, time_ms=1000, phase="END", event_type="BATTLE_ENDED", event_schema_version=1, actor_combatant_id=None, target_ids_json=[], payload_json={"winner_team": "a", "end_reason": "boss_defeated"}),
    ])
    async_session.add(CombatV2BattleCheckpoint(battle_id=battle.id, tick=10, seq_after=2, checkpoint_schema_version=1, combatant_states_json=[{"combatant_id": "hero:700001", "state": "active"}, {"combatant_id": "raid-boss:test", "state": "dead"}], arena_state_json={}, metadata_json={}))
    manifest = CombatV2ReplayManifest(battle_id=battle.id, battle_uuid=battle.battle_uuid, room_id=None, schema_version=1, replay_schema_version=1, event_schema_version=1, checkpoint_schema_version=1, engine_version="combat-v2", arena_schema_version=1, arena_checksum=arena.checksum, initial_state_json={}, manifest_json={"summary": {"status": "completed", "winner_team": "a"}, "event_count": 2, "checkpoint_ticks": [10]}, presentation_defaults_json={})
    async_session.add(manifest)
    await async_session.commit()
    return linkage


@pytest.mark.asyncio
async def test_contribution_is_event_only_and_idempotent(async_session, test_user, monkeypatch):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Phase 2E authority requires PostgreSQL")
    linkage = await _completed_fixture(async_session, test_user)
    projection = await RaidContributionService(async_session).project(linkage.id)
    repeated = await RaidContributionService(async_session).project(linkage.id)
    assert projection.source_checksum == repeated.source_checksum
    assert projection.canonical_bytes == repeated.canonical_bytes
    assert len([row for row in projection.rows if row.scope_type == "HERO"]) == 1
    assert len([row for row in projection.rows if row.scope_type == "PLAYER" and row.eligible]) == 1
    assert await async_session.scalar(select(func.count()).select_from(RaidContributionSnapshot).where(
        RaidContributionSnapshot.combat_linkage_id == linkage.id)) == 3


@pytest.mark.asyncio
async def test_settlement_is_automatic_exactly_once(async_session, test_user, monkeypatch):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Phase 2E authority requires PostgreSQL")
    for name in ("RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED", "RAID_SETTLEMENT_ENABLED"):
        monkeypatch.setattr(settings, name, True)
    linkage = await _completed_fixture(async_session, test_user)
    before = Decimal(str(test_user.balance))
    settlement = await RaidRewardSettlementService(async_session).settle(linkage.id)
    duplicate = await RaidRewardSettlementService(async_session).settle(linkage.id)
    await async_session.refresh(test_user)
    assert settlement.id == duplicate.id
    assert (settlement.state.value if hasattr(settlement.state, "value") else settlement.state) == "COMPLETED"
    assert await async_session.scalar(select(func.count()).select_from(RaidRewardSettlement)) == 1
    assert await async_session.scalar(select(func.count()).select_from(RaidSettlementEffect)) == 1
    assert await async_session.scalar(select(func.count()).select_from(RaidOutbox)) == 2
    assert Decimal(str(test_user.balance)) == before + Decimal("100.00")


@pytest.mark.asyncio
async def test_settlement_worker_releases_completed_claim_lease(async_session, test_user, monkeypatch):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Phase 2H lease-release evidence requires PostgreSQL")
    for name in ("RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED", "RAID_SETTLEMENT_ENABLED", "RAID_SETTLEMENT_WORKER_ENABLED"):
        monkeypatch.setattr(settings, name, True)
    linkage = await _completed_fixture(async_session, test_user)
    settlement = await RaidSettlementWorkerService(async_session, worker_id="phase2h-settlement-release").run_once()
    assert settlement is not None and settlement.room_id == linkage.room_id
    lease = await async_session.scalar(select(RaidLifecycleLease).where(RaidLifecycleLease.lease_key == f"raid-settlement:{linkage.id}"))
    assert lease is not None and str(lease.status.value if hasattr(lease.status, "value") else lease.status) == "RELEASED"


@pytest.mark.asyncio
async def test_settlement_worker_releases_failed_lease_after_session_rollback(async_session, test_user, monkeypatch):
    """Rollback must not expire `linkage.id` before failed-lease cleanup."""
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Phase 2H lease-release evidence requires PostgreSQL")
    for name in ("RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED", "RAID_SETTLEMENT_ENABLED", "RAID_SETTLEMENT_WORKER_ENABLED"):
        monkeypatch.setattr(settings, name, True)
    linkage = await _completed_fixture(async_session, test_user)
    worker = RaidSettlementWorkerService(async_session, worker_id="phase2h-settlement-rollback")

    async def fail_after_claim(*_args, **_kwargs):
        await async_session.rollback()
        raise RuntimeError("injected post-claim rollback")

    monkeypatch.setattr(RaidRewardSettlementService, "settle", fail_after_claim)
    with pytest.raises(RuntimeError, match="post-claim rollback"):
        await worker.run_once()
    lease = await async_session.scalar(select(RaidLifecycleLease).where(RaidLifecycleLease.lease_key == f"raid-settlement:{linkage.id}"))
    assert lease is not None
    assert str(lease.status.value if hasattr(lease.status, "value") else lease.status) == "FAILED"


@pytest.mark.asyncio
async def test_boss_victory_never_creates_settlement(async_session, test_user, monkeypatch):
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Phase 2E authority requires PostgreSQL")
    for name in ("RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED", "RAID_SETTLEMENT_ENABLED"):
        monkeypatch.setattr(settings, name, True)
    linkage = await _completed_fixture(async_session, test_user, outcome="BOSS_VICTORY")
    with pytest.raises(RaidSettlementError) as exc:
        await RaidRewardSettlementService(async_session).settle(linkage.id)
    assert exc.value.code == "RAID_SETTLEMENT_NOT_ELIGIBLE"
    assert await async_session.scalar(select(func.count()).select_from(RaidRewardSettlement)) == 0


@pytest.mark.asyncio
async def test_raid_physical_reward_full_warehouse_uses_canonical_overflow_and_is_idempotent(
    async_session, test_user, test_user_token, test_client, monkeypatch
):
    """Permanent Raid canary for the 100-cell Warehouse boundary."""
    if async_session.bind.dialect.name != "postgresql":
        pytest.skip("Phase 2E authority requires PostgreSQL")
    for name in ("RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED", "RAID_SETTLEMENT_ENABLED"):
        monkeypatch.setattr(settings, name, True)
    template = await async_session.scalar(select(Item).limit(1))
    if template is None:
        template = Item(name="Phase 2G overflow reward", description="Operational overflow fixture", type=ItemType.weapon, slot_type="weapon")
        async_session.add(template)
        await async_session.flush()
    # Fill every canonical 5x20 cell with physical ownership rows.  No legacy
    # stash aggregate is consulted by ItemOwnershipService.
    for slot in range(100):
        instance = ItemInstance(owner_user_id=test_user.id, template_item_id=template.id, stack_qty=1)
        async_session.add(instance)
        await async_session.flush()
        async_session.add(ItemOwnership(
            item_instance_id=instance.id, owner_user_id=test_user.id,
            location_type=ItemLocationState.WAREHOUSE.value,
            warehouse_x=slot % 5, warehouse_y=slot // 5, version=1,
            provenance_snapshot={"fixture": "phase2g-full-warehouse"},
        ))
    await async_session.commit()
    policy = _policy(effect_type="PHYSICAL_ITEM")
    policy["entries"][0].update({"item_template_id": int(template.id), "contribution_scaled": False})
    linkage = await _completed_fixture(async_session, test_user, reward_policy=policy)
    settlement = await RaidRewardSettlementService(async_session).settle(linkage.id)
    repeated = await RaidRewardSettlementService(async_session).settle(linkage.id)
    await async_session.refresh(settlement)
    assert settlement.id == repeated.id
    assert await async_session.scalar(select(func.count()).select_from(RaidRewardSettlement)) == 1
    assert await async_session.scalar(select(func.count()).select_from(RaidSettlementEffect)) == 1
    ownership = await async_session.scalar(
        select(ItemOwnership).where(ItemOwnership.provenance_snapshot["room_id"].as_string() == linkage.room_id).order_by(ItemOwnership.id.desc())
    )
    assert ownership is not None
    assert ownership.location_type == ItemLocationState.WAREHOUSE.value
    assert ownership.warehouse_x is None and ownership.warehouse_y is None
    provenance = dict(ownership.provenance_snapshot or {})
    for key in ("room_id", "battle_uuid", "settlement_id", "incarnation_id", "reward_policy_version"):
        assert provenance.get(key)
    response = await test_client.get("/inventory/overflow", headers={"Authorization": f"Bearer {test_user_token}"})
    assert response.status_code == 200
    assert any(int(row["item_instance_id"]) == int(ownership.item_instance_id) for row in response.json())
