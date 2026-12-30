"""Owned-UNIT PostgreSQL lifecycle fixtures; controlled time is not live expiry."""
import asyncio
import copy
import hashlib
from datetime import datetime, timedelta, timezone
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import HTTPException
import pytest
from sqlalchemy import func, select, text

from app.core.config import settings
from app.core import mvp_raid_profile as local
from app.database.models.user import User
from app.database.models.raid_canonical import (
    RaidBossIncarnation, RaidCatalogVersion, RaidHeroReservation, RaidLifecycleLease,
    RaidLifecycleTransition, RaidOutbox, RaidRewardSettlement, RaidSettlementEffect,
    RaidTicketReservation,
)
from app.database.models.sponsorship import SponsorContextBinding
from app.database.session import AsyncSessionLocal
from app.services import raid_lifecycle as lifecycle
from app.services.mvp_raid_input import boss_definition
from app.services.raid_lifecycle import RaidIncarnationService, RaidLifecycleWorkerService, RaidRoomService
from tests.test_mvp07_raid_execution import cleanup_local_raids, ready_votes, start_case
from tests.test_mvp09_raid_sponsorship import raid_fixture
from tests.test_crafting_completion import _fixture as crafting_fixture
from tests.test_sponsorship import active_campaign, operator, reset_ads


NOW = datetime(2026, 11, 10, 12, tzinfo=timezone.utc)
FINANCIAL = ("users", "heroes", "item_instances", "item_ownership", "inventory_slots", "currency_transactions")


async def rows(db, tables):
    return {name: list((await db.scalars(text('SELECT row_to_json(x)::text FROM "' + name
        + '" x ORDER BY row_to_json(x)::text'))).all()) for name in tables}


async def history(db, monkeypatch, *, seconds_until_due=0):
    """Reuse accepted saved-history fixture; no simulated fight/award is claimed."""
    case = await raid_fixture(db)
    user = await db.get(User, case["users"][0])
    _, material, _, _ = await crafting_fixture(db, user, duration=2, quantity=1)
    for key, value in dict(MVP_RAID_PROFILE=local.PROFILE, MVP_RAID_MATERIAL_TEMPLATE_ID=material.id,
            MVP_RAID_OWNED_DATA_DIRECTORY=str(local.OWNED_DATA), MVP_RAID_ACTIVATION_ID=str(uuid4()),
            RAID_V2_ENABLED=True, RAID_WRITES_ENABLED=True, RAID_WORKER_ENABLED=True,
            COMBAT_V2_AUTHORITY_MODE="full_authority", COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY=False).items():
        monkeypatch.setattr(settings, key, value)
    definition = boss_definition(await local.material_snapshot(db))
    catalog = await db.get(RaidCatalogVersion, case["identity"].catalog_version_id)
    catalog.catalog_key = local.PROFILE; catalog.is_active = True
    catalog.policy_snapshot = {"local_profile": local.marker()}
    for key, value in definition.items():
        setattr(case["identity"], key, copy.deepcopy(value))
    incarnation = case["incarnation"]
    incarnation.balance_policy_version = definition["balance_policy_version"]
    incarnation.open_operation_key = f"{local.PROFILE}:initial:{case['identity'].id}"
    incarnation.defeated_at = NOW - timedelta(seconds=86400 - seconds_until_due)
    incarnation.respawn_at = NOW + timedelta(seconds=seconds_until_due)
    settlement = RaidRewardSettlement(id=str(uuid4()), room_id=case["room"].id,
        combat_linkage_id=case["linkage"].id, outcome="RAIDERS_VICTORY",
        policy_version="UNIT-existing-receipt", input_snapshot={}, result_snapshot={},
        settlement_business_key=uuid4().hex, state="COMPLETED", completed_at=NOW-timedelta(days=1))
    db.add(settlement); await db.commit()
    case["settlement"] = settlement
    monkeypatch.setattr(lifecycle, "now_utc", lambda: NOW)
    return case


async def successor_count(db, case):
    return await db.scalar(select(func.count()).select_from(RaidBossIncarnation).where(
        RaidBossIncarnation.boss_identity_id == case["identity"].id))


@pytest.mark.asyncio
async def test_before_deadline_worker_and_admin_intent_cannot_admit_early(async_session, monkeypatch):
    case = await history(async_session, monkeypatch, seconds_until_due=1)
    predecessor = await rows(async_session, ("raid_boss_incarnations",))
    result = await RaidLifecycleWorkerService(async_session).run_once(at=NOW+timedelta(days=7))
    assert result["opened"] == 0 and await successor_count(async_session, case) == 1
    duplicate = await RaidIncarnationService(async_session).schedule(None,
        identity_id=case["identity"].id, operation_key="different-admin-intent")
    assert duplicate.id == case["incarnation"].id
    with pytest.raises(lifecycle.RaidLifecycleError, match="alive incarnation"):
        await RaidRoomService(async_session).create({"id": case["users"][0]},
            incarnation_id=duplicate.id, category="SOLO", idempotency_key=uuid4().hex)
    await async_session.rollback()
    assert await rows(async_session, ("raid_boss_incarnations",)) == predecessor


@pytest.mark.asyncio
@pytest.mark.parametrize("overdue_seconds", [0, 7 * 86400])
async def test_due_worker_opens_one_without_catchup_chain_or_spawn_rewards(async_session, monkeypatch, overdue_seconds):
    case = await history(async_session, monkeypatch, seconds_until_due=-overdue_seconds)
    old_id, boss_id = case["incarnation"].id, case["identity"].id
    before = await rows(async_session, FINANCIAL + ("raid_canonical_rooms", "raid_combat_linkages",
        "raid_room_lock_snapshots", "raid_reward_settlements", "raid_settlement_effects", "raid_outbox"))
    predecessor = (await async_session.execute(text("SELECT to_jsonb(r) FROM raid_boss_incarnations r WHERE id=:id"), {"id": old_id})).scalar_one()
    assert (await RaidLifecycleWorkerService(async_session).run_once())["opened"] == 1
    current = await RaidIncarnationService(async_session).current(boss_id)
    assert current.id != old_id and current.incarnation_sequence == 2 and lifecycle._value(current.state) == "ALIVE"
    key = f"{local.PROFILE}:successor:{old_id}"
    assert current.open_operation_key == key and current.id == str(uuid5(NAMESPACE_URL, "raid-incarnation:" + key))
    assert current.deterministic_respawn_seed == hashlib.sha256(f"{boss_id}:2:{case['identity'].balance_policy_version}".encode()).hexdigest()
    assert current.boss_state_snapshot["predecessor_incarnation_id"] == old_id
    for _ in range(3):
        assert (await RaidLifecycleWorkerService(async_session).run_once())["opened"] == 0
    assert await successor_count(async_session, case) == 2
    assert await rows(async_session, before) == before
    assert (await async_session.execute(text("SELECT to_jsonb(r) FROM raid_boss_incarnations r WHERE id=:id"), {"id": old_id})).scalar_one() == predecessor


@pytest.mark.asyncio
async def test_concurrent_real_transactions_serialize_one_successor(async_session, monkeypatch):
    case = await history(async_session, monkeypatch)
    boss_id = case["identity"].id
    await async_session.rollback()
    barrier = asyncio.Event()
    async def attempt():
        async with AsyncSessionLocal() as db:
            await barrier.wait()
            row = await RaidIncarnationService(db).schedule_due_local_successor(identity_id=boss_id)
            return row.id, row.incarnation_sequence
    tasks = [asyncio.create_task(attempt()), asyncio.create_task(attempt())]
    barrier.set()
    results = await asyncio.gather(*tasks)
    assert results[0] == results[1] and results[0][1] == 2
    assert await async_session.scalar(select(func.count()).select_from(RaidBossIncarnation).where(RaidBossIncarnation.boss_identity_id == boss_id)) == 2
    assert await async_session.scalar(select(func.count()).select_from(RaidLifecycleTransition).where(
        RaidLifecycleTransition.operation_key.like("transition:%:successor:%"))) == 1


@pytest.mark.asyncio
async def test_locked_authority_reloads_stale_identity_and_incarnation(async_session, monkeypatch):
    case = await history(async_session, monkeypatch)
    boss_id, old_id = case["identity"].id, case["incarnation"].id
    async with AsyncSessionLocal() as other:
        row = await other.get(RaidBossIncarnation, old_id)
        row.respawn_at = NOW+timedelta(seconds=60)
        await other.commit()
    service = RaidIncarnationService(async_session)
    assert await service.schedule_due_local_successor(identity_id=boss_id) is None
    assert case["incarnation"].respawn_at == NOW+timedelta(seconds=60)
    async with AsyncSessionLocal() as other:
        row = await other.get(RaidBossIncarnation, old_id); row.respawn_at = NOW
        from app.database.models.raid_canonical import RaidBossIdentity
        identity = await other.get(RaidBossIdentity, boss_id); identity.canonical_code = "unrelated-after-read"
        await other.commit()
    assert await service.schedule_due_local_successor(identity_id=boss_id) is None
    assert case["identity"].canonical_code == "unrelated-after-read"
    assert await async_session.scalar(select(func.count()).select_from(RaidBossIncarnation).where(
        RaidBossIncarnation.boss_identity_id == boss_id)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("after_commit", [False, True])
async def test_actual_rollback_or_lost_ack_retry_reuses_durable_identity(async_session, monkeypatch, after_commit):
    case = await history(async_session, monkeypatch)
    boss_id = case["identity"].id
    original = lifecycle._commit
    async def failure(db):
        await db.flush()
        if after_commit:
            await original(db)
        raise RuntimeError("UNIT lost ACK" if after_commit else "UNIT precommit failure")
    monkeypatch.setattr(lifecycle, "_commit", failure)
    with pytest.raises(RuntimeError, match="UNIT"):
        await RaidIncarnationService(async_session).schedule_due_local_successor(identity_id=boss_id)
    monkeypatch.setattr(lifecycle, "_commit", original)
    assert await async_session.scalar(select(func.count()).select_from(RaidBossIncarnation).where(
        RaidBossIncarnation.boss_identity_id == boss_id)) == (2 if after_commit else 1)
    await async_session.rollback()
    async with AsyncSessionLocal() as restarted:
        row = await RaidIncarnationService(restarted).schedule_due_local_successor(identity_id=boss_id)
        assert row.incarnation_sequence == 2
        again = await RaidIncarnationService(restarted).schedule_due_local_successor(identity_id=boss_id)
        assert row.id == again.id
    assert await async_session.scalar(select(func.count()).select_from(RaidLifecycleTransition).where(
        RaidLifecycleTransition.operation_key.like("transition:%:successor:%"))) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("state", ["SCHEDULED", "ALIVE", "RESPAWN_PENDING"])
async def test_existing_valid_successor_prevents_another(async_session, monkeypatch, state):
    case = await history(async_session, monkeypatch)
    service = RaidIncarnationService(async_session)
    current = await service.schedule_due_local_successor(identity_id=case["identity"].id)
    current.state = state; await async_session.commit()
    assert (await service.schedule_due_local_successor(identity_id=case["identity"].id)).id == current.id
    assert await successor_count(async_session, case) == 2


@pytest.mark.asyncio
async def test_later_genuine_defeat_shape_allows_only_its_next_due_cycle(async_session, monkeypatch):
    case = await history(async_session, monkeypatch)
    service = RaidIncarnationService(async_session)
    next_row = await service.schedule_due_local_successor(identity_id=case["identity"].id)
    next_id, boss_id = next_row.id, case["identity"].id
    # Dedicated later-cycle fixture, not a second live victory or award.
    next_row.state = "DEFEATED"; next_row.defeated_at = NOW-timedelta(days=1)
    next_row.respawn_at = NOW
    later = await raid_fixture(async_session)
    later["room"].incarnation_id = next_id
    later_settlement = RaidRewardSettlement(id=str(uuid4()), room_id=later["room"].id,
        combat_linkage_id=later["linkage"].id, outcome="RAIDERS_VICTORY", policy_version="UNIT",
        input_snapshot={}, result_snapshot={}, settlement_business_key=uuid4().hex, state="COMPLETED")
    async_session.add(later_settlement); await async_session.commit()
    row = await service.schedule_due_local_successor(identity_id=boss_id)
    assert row.incarnation_sequence == 3 and row.boss_state_snapshot["predecessor_incarnation_id"] == next_id
    assert (await service.schedule_due_local_successor(identity_id=boss_id)).id == row.id
    assert await async_session.scalar(select(func.count()).select_from(RaidBossIncarnation).where(RaidBossIncarnation.boss_identity_id == boss_id)) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("blocker", ["room", "reservation", "ticket", "execution", "missing_settlement",
    "settlement", "effect", "outbox", "claimed_lease", "quarantined_lease", "incarnation_claim"])
async def test_unresolved_predecessor_obligations_block_without_repair(async_session, monkeypatch, blocker):
    case = await history(async_session, monkeypatch)
    if blocker == "room": case["room"].state = "QUARANTINED"
    elif blocker == "reservation":
        row = await async_session.get(RaidHeroReservation, case["participants"][0].reservation_id); row.state = "PREPARING"
    elif blocker == "ticket":
        async_session.add(RaidTicketReservation(id=str(uuid4()), room_id=case["room"].id,
            reservation_id=case["participants"][0].reservation_id, user_id=case["users"][0],
            reservation_business_key=uuid4().hex, state="RESERVED"))
    elif blocker == "execution": case["linkage"].status = "PENDING"
    elif blocker == "missing_settlement": await async_session.delete(case["settlement"])
    elif blocker == "settlement": case["settlement"].state = "FAILED_RETRYABLE"
    elif blocker == "effect":
        async_session.add(RaidSettlementEffect(id=str(uuid4()), settlement_id=case["settlement"].id,
            effect_key=uuid4().hex, effect_type="RESOURCE", payload_snapshot={}, state="PENDING"))
    elif blocker == "outbox":
        async_session.add(RaidOutbox(id=str(uuid4()), event_key=uuid4().hex, event_type="UNIT",
            aggregate_type="raid_settlement", aggregate_id=case["settlement"].id, payload_snapshot={}, state="PENDING"))
    elif blocker.endswith("lease"):
        async_session.add(RaidLifecycleLease(id=str(uuid4()), lease_key=uuid4().hex,
            subject_type="settlement", subject_id=case["linkage"].id, owner_id="UNIT-other-worker",
            status="QUARANTINED" if blocker.startswith("quarantined") else "CLAIMED",
            lease_expires_at=NOW+timedelta(seconds=60), heartbeat_at=NOW))
    else: case["incarnation"].current_challenge_room_id = case["room"].id
    await async_session.commit()
    before = await rows(async_session, ("raid_boss_incarnations", "raid_canonical_rooms", "raid_hero_reservations",
        "raid_combat_linkages", "raid_reward_settlements", "raid_settlement_effects", "raid_outbox", "raid_lifecycle_leases"))
    assert await RaidIncarnationService(async_session).schedule_due_local_successor(identity_id=case["identity"].id) is None
    assert await rows(async_session, before) == before


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["default", "foreign", "unrelated", "changed_content"])
async def test_default_foreign_unrelated_or_changed_content_cannot_spawn(async_session, monkeypatch, scope):
    case = await history(async_session, monkeypatch)
    if scope == "default": monkeypatch.setattr(settings, "MVP_RAID_PROFILE", "")
    elif scope == "foreign": monkeypatch.setattr(settings, "MVP_RAID_OWNED_DATA_DIRECTORY", "D:/unowned")
    elif scope == "unrelated": case["identity"].canonical_code = "another-boss"
    else:
        policy = copy.deepcopy(case["identity"].policy_snapshot); policy["respawn_seconds"] = 1
        case["identity"].policy_snapshot = policy
    await async_session.commit()
    before = await rows(async_session, ("raid_boss_incarnations", "raid_boss_identities", "raid_lifecycle_transitions"))
    if scope == "changed_content":
        with pytest.raises(lifecycle.RaidLifecycleError, match="approved local boss"):
            await RaidIncarnationService(async_session).schedule_due_local_successor(identity_id=case["identity"].id)
    elif scope == "foreign":
        # A rejected profile is an explicit error, never a silent "nothing to do".
        with pytest.raises(HTTPException) as failure:
            await RaidIncarnationService(async_session).schedule_due_local_successor(identity_id=case["identity"].id)
        assert failure.value.status_code == 503
        assert failure.value.detail["code"] == "MVP_RAID_PROFILE_REJECTED"
    else:
        assert await RaidIncarnationService(async_session).schedule_due_local_successor(identity_id=case["identity"].id) is None
    assert await rows(async_session, before) == before


@pytest.mark.asyncio
async def test_catalog_current_successor_old_replay_and_new_intent_binding(async_session, test_client, monkeypatch, operator):
    case = await history(async_session, monkeypatch)
    old_id, old_room, boss_id = case["incarnation"].id, case["room"].id, case["identity"].id
    _, campaign, _ = await active_campaign(test_client, operator[1], placements=[
        "raid_room_card", "raid_arena_wall", "raid_result_credit", "raid_replay_overlay"], locales=["en"])
    old = await test_client.post("/sponsorship/presentations", headers=case["headers"][0],
        json={"context":"raid", "raid_room_id":old_room, "locale":"en"})
    assert old.status_code == 200
    old_binding = await rows(async_session, ("sponsor_context_bindings",))
    await RaidLifecycleWorkerService(async_session).run_once()
    current = await RaidIncarnationService(async_session).current(boss_id)
    response = await test_client.get(f"/raid-v2/bosses/{boss_id}")
    assert response.status_code == 200, response.text
    detail = response.json()
    assert detail["boss"]["current_incarnation_id"] == current.id
    assert detail["current_incarnation"]["incarnation_sequence"] == 2
    calendar = (await test_client.get("/raid-v2/calendar")).json()
    assert next(r for r in calendar if r["id"] == current.id)["availability"] == "OPEN"
    assert next(r for r in calendar if r["id"] == old_id)["is_current"] is False
    saved = await test_client.get(f"/raid-v2/rooms/{old_room}/replay", headers=case["headers"][0])
    assert saved.status_code == 200 and saved.json()["battle_uuid"] == case["battle"].battle_uuid
    old_intent = await RaidRoomService(async_session).create({"id":case["users"][0]},
        incarnation_id=old_id, category="SOLO", idempotency_key=case["room"].room_idempotency_key)
    assert old_intent.id == old_room
    new = await RaidRoomService(async_session).create({"id":case["users"][0]},
        incarnation_id=current.id, category="SOLO", idempotency_key=uuid4().hex)
    prepared = await test_client.post("/sponsorship/presentations", headers=case["headers"][0],
        json={"context":"raid", "raid_room_id":new.id, "locale":"en"})
    assert prepared.status_code == 200, prepared.text
    binding = await async_session.scalar(select(SponsorContextBinding).where(SponsorContextBinding.context_key == "raid:"+new.id))
    assert binding is not None and binding.room_id is None and binding.assignments["raid_room_card"] == campaign["id"]
    assert new.id != old_room and new.incarnation_id != old_id and new.locked_at is None
    after_bindings = await rows(async_session, old_binding)
    assert all(row in after_bindings["sponsor_context_bindings"] for row in old_binding["sponsor_context_bindings"])


@pytest.mark.asyncio
async def test_successor_two_generated_heroes_normal_lock_runs_real_kernel_once(async_session, test_client, monkeypatch):
    """Controlled due history, then real sequence2 admission/input/kernel/package."""
    from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
    from app.services.mvp_pulse_catalogue import install_mvp_pulses
    from app.services.raid_combat_bridge import RaidCombatBridgeService
    case = await history(async_session, monkeypatch)
    monkeypatch.setattr(settings, "RAID_COMBAT_BRIDGE_ENABLED", True)
    # The real kernel runs inside this call. The default queue and its worker
    # process have their own test in test_mvp07_raid_execution.py.
    monkeypatch.setattr(settings, "BOUNDED_RAID_EXECUTION_ENABLED", False)
    await install_mvp_pulses(async_session); await async_session.commit()
    heroes = []
    for headers in case["headers"][:2]:
        response = await test_client.post("/heroes/generate", headers=dict(headers, **{"Idempotency-Key":str(uuid4())}),
            json={"locale":"en", "boost_amount":0})
        assert response.status_code == 200, response.text
        heroes.append(response.json()["id"])
    await RaidLifecycleWorkerService(async_session).run_once()
    current = await RaidIncarnationService(async_session).current(case["identity"].id)
    assert current.incarnation_sequence == 2
    actors = [lifecycle.ActorContext(uid) for uid in case["users"][:2]]
    room = await RaidRoomService(async_session).create(actors[0], incarnation_id=current.id,
        category="SOLO", idempotency_key=uuid4().hex)
    for actor, hero_id in zip(actors, heroes):
        await RaidRoomService(async_session).join(actor, room_id=room.id, hero_id=hero_id, operation_key=uuid4().hex)
    await RaidRoomService(async_session).queue(actors[0], room_id=room.id, operation_key=uuid4().hex)
    assert (await RaidLifecycleWorkerService(async_session).run_once())["claimed"] == 1
    lock = await RaidRoomService(async_session).lock(actors[0], room_id=room.id, operation_key=uuid4().hex)
    assert current.boss_state_snapshot["predecessor_incarnation_id"] == case["incarnation"].id
    assert lock.snapshot_json["boss_state"]["incarnation_id"] == current.id
    assert "predecessor_incarnation_id" not in lock.snapshot_json["boss_state"]
    assert "predecessor_respawn_at" not in lock.snapshot_json["boss_state"]
    linkage = await start_case(async_session, {"room":room.id,"actors":actors,"heroes":heroes,
        "lock":lock.id,"votes":await ready_votes(async_session, room.id)})
    before = await rows(async_session, FINANCIAL)
    result = await RaidCombatBridgeService(async_session).execute(linkage.id)
    assert str(result.status) == "COMPLETED" and str(result.outcome) in ("RAIDERS_VICTORY", "BOSS_VICTORY")
    again = await RaidCombatBridgeService(async_session).execute(linkage.id)
    assert again.combat_battle_uuid == result.combat_battle_uuid
    battle = await async_session.scalar(select(CombatV2Battle).where(CombatV2Battle.battle_uuid == result.combat_battle_uuid))
    assert battle.status == "completed"
    assert await async_session.scalar(select(func.count()).select_from(CombatV2ReplayManifest).where(
        CombatV2ReplayManifest.battle_id == battle.id)) == 1
    assert await rows(async_session, FINANCIAL) == before
    assert await async_session.scalar(select(func.count()).select_from(RaidHeroReservation).where(
        RaidHeroReservation.room_id == room.id, RaidHeroReservation.state != "RELEASED")) == 0
