"""Integration tests for the isolated successor patch against disposable PostgreSQL.

These tests require the owned UNIT database that the raid profile accepts; they
must not be run against the retained demo database.
"""
import asyncio
import copy
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select, text

from app.core.config import settings
from app.database.models.raid_canonical import RaidBossIncarnation
from app.database.session import AsyncSessionLocal
from app.services.raid_lifecycle import RaidIncarnationService, RaidLifecycleWorkerService, RaidRoomService, ActorContext
from tests.test_mvp09b_raid_successor import FINANCIAL, NOW, history, rows
from tests.test_mvp07_raid_execution import cleanup_local_raids, ready_votes, start_case


@pytest.mark.asyncio
async def test_opt_in_concurrent_successor_is_one_new_r2_without_mutating_history(async_session, monkeypatch):
    case = await history(async_session, monkeypatch)
    monkeypatch.setenv("MVP_WARDEN_R2_SUCCESSOR", "explicit-local-r2-v1")
    old_id, identity_id = case["incarnation"].id, case["identity"].id
    before = await rows(async_session, FINANCIAL + ("raid_room_lock_snapshots", "combat_v2_replay_manifests", "raid_reward_settlements"))
    predecessor = (await async_session.execute(text("SELECT to_jsonb(r) FROM raid_boss_incarnations r WHERE id=:id"), {"id": old_id})).scalar_one()
    identity_before = copy.deepcopy(case["identity"].policy_snapshot)
    await async_session.rollback()
    barrier = asyncio.Event()
    async def create():
        async with AsyncSessionLocal() as db:
            await barrier.wait()
            current = await RaidIncarnationService(db).schedule_due_local_successor(identity_id=identity_id)
            return current.id, current.incarnation_sequence
    tasks = [asyncio.create_task(create()), asyncio.create_task(create())]
    barrier.set()
    both = await asyncio.gather(*tasks)
    assert both[0] == both[1] and both[0][1] == 2
    current = await async_session.get(RaidBossIncarnation, both[0][0])
    assert current.balance_policy_version == "mvp-vault-warden-r2"
    assert current.boss_identity_id == identity_id
    plan = current.boss_state_snapshot["warden_r2_candidate"]
    assert plan["activation_permitted"] is False
    assert current.boss_state_snapshot["boss_definition"]["reward_policy"] == identity_before["reward_policy"]
    assert await rows(async_session, before) == before
    assert (await async_session.execute(text("SELECT to_jsonb(r) FROM raid_boss_incarnations r WHERE id=:id"), {"id": old_id})).scalar_one() == predecessor
    await async_session.refresh(case["identity"])
    assert case["identity"].policy_snapshot == identity_before
    # Simulate a later naturally due defeat, then a fresh worker without the
    # original process environment: r2 must remain sticky for this identity.
    await async_session.execute(text("UPDATE raid_boss_incarnations SET state='DEFEATED', defeated_at=:defeated, respawn_at=:respawn WHERE id=:id"), {"id": current.id, "defeated": NOW - timedelta(days=2), "respawn": NOW - timedelta(days=1)})
    await async_session.commit()
    monkeypatch.delenv("MVP_WARDEN_R2_SUCCESSOR", raising=False)
    # This synthetic defeat has no victory linkage; bypass only that gate for
    # the sticky-revision check. The preceding real predecessor was gated.
    async def already_settled(_service, _predecessor):
        return []
    monkeypatch.setattr(RaidIncarnationService, "_successor_blockers", already_settled)
    async with AsyncSessionLocal() as restarted:
        next_r2 = await RaidIncarnationService(restarted).schedule_due_local_successor(identity_id=identity_id)
        assert next_r2.balance_policy_version == "mvp-vault-warden-r2"
        assert next_r2.incarnation_sequence == 3
        assert next_r2.boss_identity_id == identity_id
        same = await RaidIncarnationService(restarted).schedule_due_local_successor(identity_id=identity_id)
        assert same.id == next_r2.id


@pytest.mark.asyncio
async def test_normal_room_lock_and_bridge_freeze_r2_and_reject_runtime_drift(async_session, test_client, monkeypatch):
    from app.services.mvp_pulse_catalogue import install_mvp_pulses
    from app.services.raid_combat_bridge import RaidCombatInputAdapter, RaidCombatBridgeError, RaidCombatBridgeService
    from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
    from app.services import vault_warden_incarnation_v2 as verifier
    case = await history(async_session, monkeypatch)
    monkeypatch.setenv("MVP_WARDEN_R2_SUCCESSOR", "explicit-local-r2-v1")
    monkeypatch.setattr(settings, "RAID_COMBAT_BRIDGE_ENABLED", True)
    # The real kernel runs inside execute(); the default queue is tested elsewhere.
    monkeypatch.setattr(settings, "BOUNDED_RAID_EXECUTION_ENABLED", False)
    await install_mvp_pulses(async_session)
    await async_session.commit()
    hero_ids = []
    for headers in case["headers"][:2]:
        response = await test_client.post("/heroes/generate", headers=dict(headers, **{"Idempotency-Key": str(uuid4())}),
                                          json={"locale": "en", "boost_amount": 0})
        assert response.status_code == 200, response.text
        hero_ids.append(response.json()["id"])
    # Strong synthetic fixtures in the disposable database exercise the victory
    # settlement path; they are not representative balance evidence.
    await async_session.execute(text("UPDATE hero_stats SET health=300, stamina=200, defense=80, vision=30, speed=30, agility=30, willpower=30 WHERE hero_id = ANY(:ids)"), {"ids": hero_ids})
    await async_session.execute(text("UPDATE heroes AS h SET current_hp = COALESCE(h.max_hp_override, s.health + 2 * s.defense + 3 * s.willpower + 5 * h.hero_generation_level) FROM hero_stats AS s WHERE h.id = s.hero_id AND h.id = ANY(:ids)"), {"ids": hero_ids})
    await async_session.commit()
    await RaidLifecycleWorkerService(async_session).run_once()
    current = await RaidIncarnationService(async_session).current(case["identity"].id)
    assert current.balance_policy_version == "mvp-vault-warden-r2"
    actors = [ActorContext(user_id) for user_id in case["users"][:2]]
    room = await RaidRoomService(async_session).create(actors[0], incarnation_id=current.id,
        category="SOLO", idempotency_key=str(uuid4()))
    for actor, hero_id in zip(actors, hero_ids):
        await RaidRoomService(async_session).join(actor, room_id=room.id, hero_id=hero_id, operation_key=str(uuid4()))
    await RaidRoomService(async_session).queue(actors[0], room_id=room.id, operation_key=str(uuid4()))
    assert (await RaidLifecycleWorkerService(async_session).run_once())["claimed"] == 1
    lock = await RaidRoomService(async_session).lock(actors[0], room_id=room.id, operation_key=str(uuid4()))
    assert lock.arena_id == "vault_warden_lair_v1"
    assert str(lock.arena_version) == "1"
    assert lock.snapshot_json["boss_state"]["content_revision"] == "mvp-vault-warden-r2"
    assert lock.snapshot_json["boss_definition"] == current.boss_state_snapshot["boss_definition"]
    linkage = await start_case(async_session, {"room": room.id, "actors": actors, "heroes": hero_ids,
        "lock": lock.id, "votes": await ready_votes(async_session, room.id)})
    first = await RaidCombatInputAdapter(async_session).build(linkage)
    second = await RaidCombatInputAdapter(async_session).build(linkage)
    assert (first.initial_state.arena_id, first.initial_state.arena_version, first.initial_state.arena_checksum) == (
        lock.arena_id, int(lock.arena_version), lock.arena_checksum)
    assert first.canonical_bytes == second.canonical_bytes
    boss = first.initial_state.participants[-1]
    assert boss.snapshot_diagnostics["content_revision"] == "mvp-vault-warden-r2"
    assert {skill.skill_code for skill in boss.skills} == {"vault_breaker", "stone_sweep", "fault_slam"}
    original_fingerprint = verifier._runtime_fingerprint
    monkeypatch.setattr(verifier, "_runtime_fingerprint", lambda: "changed-runtime")
    with pytest.raises(RaidCombatBridgeError, match="Frozen r2"):
        await RaidCombatInputAdapter(async_session).build(linkage)
    monkeypatch.setattr(verifier, "_runtime_fingerprint", original_fingerprint)
    financial_before = await rows(async_session, FINANCIAL)
    result = await RaidCombatBridgeService(async_session).execute(linkage.id)
    assert str(result.status) == "COMPLETED"
    duplicate = await RaidCombatBridgeService(async_session).execute(linkage.id)
    assert duplicate.combat_battle_uuid == result.combat_battle_uuid
    battle = await async_session.scalar(select(CombatV2Battle).where(CombatV2Battle.battle_uuid == result.combat_battle_uuid))
    assert battle is not None and battle.status == "completed"
    manifests = list((await async_session.scalars(select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id))).all())
    assert len(manifests) == 1
    assert await rows(async_session, FINANCIAL) == financial_before
    assert result.outcome == "RAIDERS_VICTORY"
    from app.services.raid_reward_settlement import RaidRewardSettlementService
    monkeypatch.setattr(settings, "RAID_SETTLEMENT_ENABLED", True)
    settlement = await RaidRewardSettlementService(async_session).settle(linkage.id)
    after_first = await rows(async_session, ("item_instances", "item_ownership", "inventory_slots", "currency_transactions"))
    repeated = await RaidRewardSettlementService(async_session).settle(linkage.id)
    assert settlement.id == repeated.id and settlement.state == "COMPLETED"
    assert int(settlement.result_snapshot["effect_count"]) >= 1
    assert await rows(async_session, after_first) == after_first
