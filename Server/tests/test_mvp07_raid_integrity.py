"""Bounded real-PG Raid/shared-ownership and canonical reward integrity checks."""
from uuid import uuid4

import pytest
from fastapi import HTTPException
from sqlalchemy import func, select

from app.database.models.raid_canonical import (
    CanonicalRaidRoom, RaidBossIdentity, RaidBossIncarnation, RaidCatalogVersion,
    RaidHeroReservation,
)
from app.services import hero_operational_state as operational
from tests.test_combat_v2_hardening import _hero
from tests.test_raid_contribution_reward import _completed_fixture, cleanup_phase2e


@pytest.fixture(autouse=True)
def isolated_raid_target(monkeypatch):
    """Pin these tests to the marked SCC fixture, never change the actual connection.

    Only the expected coordinates differ from the original owned UNIT fixture.
    require_owned still checks the live role, DB, port, PGDATA, revision and mode.
    """
    import os
    from sqlalchemy.engine import make_url
    from app.core import mvp_raid_profile as profile
    from tests import manual_control_startup_pg15 as fixture
    from tests.database_isolation import disposable_database_url

    target = make_url(disposable_database_url(os.environ.get("ARENA_TEST_DATABASE_URL"), postgres_only=True))
    if (target.host, target.port, target.username) != ("127.0.0.1", fixture.PORT, fixture.ROLE):
        return
    fixture.checked_root()
    monkeypatch.setattr(profile, "OWNED_PORT", fixture.PORT)
    monkeypatch.setattr(profile, "OWNED_ROLE", fixture.ROLE)
    monkeypatch.setattr(profile, "OWNED_DATA", fixture.DATA)
    monkeypatch.setattr(profile, "DATABASES", frozenset({target.database}))


async def reserved_case(session, user_id):
    """An ordinary owned Hero with one canonical PREPARING Raid reservation."""
    token = uuid4().hex
    hero = await _hero(session, owner_id=user_id, name="MVP07 reserved " + token)
    await session.refresh(hero, ["stats"])
    from app.domain.management_health import health_reference
    hero.current_hp = health_reference(hero).max_hp
    catalog = RaidCatalogVersion(id=str(uuid4()), catalog_key=token, version=1, is_active=False, policy_snapshot={})
    identity = RaidBossIdentity(id=str(uuid4()), catalog_version=catalog,
        canonical_code=token, display_name="Controlled integrity boss", category="SOLO",
        max_clans=1, max_heroes=5, arena_family="solo", balance_policy_version="fixture-v1", policy_snapshot={})
    session.add_all([catalog, identity])
    await session.flush()
    incarnation = RaidBossIncarnation(id=str(uuid4()), boss_identity_id=identity.id,
        incarnation_sequence=1, state="ALIVE", deterministic_respawn_seed=token,
        boss_state_snapshot={}, balance_policy_version="fixture-v1", arena_family="solo")
    session.add(incarnation)
    await session.flush()
    room = CanonicalRaidRoom(id=str(uuid4()), incarnation_id=incarnation.id,
        creator_user_id=user_id, raid_leader_user_id=user_id, room_category="SOLO",
        state="PREPARING", room_idempotency_key=token, clan_count_required=1,
        hero_count_required=1, capacity_snapshot={"max_heroes": 5})
    session.add(room)
    await session.flush()
    reservation = RaidHeroReservation(id=str(uuid4()), room_id=room.id,
        user_id=user_id, hero_id=hero.id, state="PREPARING",
        reservation_business_key=room.id+":"+str(hero.id))
    session.add(reservation)
    await session.commit()
    return hero, room, reservation


@pytest.mark.asyncio
@pytest.mark.parametrize("action", ["combat", "auction", "delete", "loadout"])
async def test_active_raid_reservation_blocks_shared_hero_mutations(async_session, test_user, action):
    hero, room, reservation = await reserved_case(async_session, test_user.id)
    validators = {
        "combat": operational.validate_hero_for_combat_engagement,
        "auction": operational.validate_hero_for_auction_listing,
        "delete": operational.validate_hero_for_deletion,
        "loadout": operational.validate_hero_for_loadout_change,
    }
    with pytest.raises(HTTPException) as denied:
        await validators[action](async_session, hero)
    assert denied.value.status_code in (400, 409)
    assert "raid" in str(denied.value.detail).lower()
    stored = await async_session.scalar(select(RaidHeroReservation).where(RaidHeroReservation.id == reservation.id))
    assert stored.state == "PREPARING" and stored.room_id == room.id


@pytest.mark.asyncio
async def test_own_raid_lock_exception_does_not_release_or_allow_other_room(async_session, test_user):
    hero, room, reservation = await reserved_case(async_session, test_user.id)
    await operational.validate_hero_for_raid_engagement(async_session, hero, allow_raid_room_id=room.id)
    with pytest.raises(HTTPException):
        await operational.validate_hero_for_raid_engagement(async_session, hero, allow_raid_room_id=str(uuid4()))
    reservation.state = "RELEASED"
    await async_session.commit()
    await operational.validate_hero_for_combat_engagement(async_session, hero)


@pytest.mark.asyncio
async def test_raid_full_health_uses_canonical_innate_reference(async_session, test_user):
    from app.domain.management_health import health_reference
    hero, room, _ = await reserved_case(async_session, test_user.id)
    maximum = health_reference(hero).max_hp
    from sqlalchemy.exc import IntegrityError
    if async_session.get_bind().dialect.name == "postgresql":
        with pytest.raises(IntegrityError, match="HERO_ACTIVITY_CONFLICT"):
            async with async_session.begin_nested():
                hero.current_hp = maximum - 1
                await async_session.flush()
        await async_session.refresh(hero)
    with async_session.no_autoflush:
        hero.current_hp = maximum - 1
        with pytest.raises(HTTPException) as denied:
            await operational.validate_hero_for_raid_engagement(async_session, hero, allow_raid_room_id=room.id)
    assert "full canonical health" in str(denied.value.detail)
    hero.current_hp = maximum
    await async_session.commit()
    await operational.validate_hero_for_raid_engagement(async_session, hero, allow_raid_room_id=room.id)


@pytest.mark.asyncio
@pytest.mark.parametrize("point", ["first_reward_effect", "settlement_before_commit"])
async def test_worker_precommit_failure_rolls_back_before_releasing_lease(async_session, test_user, monkeypatch, point):
    """Actual worker failure cleanup must never commit its failed business tx."""
    from app.core.config import settings
    from app.database.models.models import Item, ItemInstance
    from app.database.models.raid_canonical import RaidRewardSettlement, RaidSettlementEffect
    from app.database.session import AsyncSessionLocal
    from app.services.raid_reward_settlement import RaidRewardSettlementService
    from app.services.raid_settlement_worker import RaidSettlementWorkerService

    for name in ("RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED", "RAID_SETTLEMENT_ENABLED", "RAID_SETTLEMENT_WORKER_ENABLED"):
        monkeypatch.setattr(settings, name, True)
    template = Item(name="MVP07 rollback material " + uuid4().hex, type="material", slot_type="artifact")
    async_session.add(template)
    await async_session.flush()
    policy = dict(schema_version=1, version="raid-reward-v1", entries=[dict(
        key="physical-fixture", scope="PERSONAL", effect_type="PHYSICAL_ITEM",
        item_template_id=template.id, quantity=1, base_amount=0,
        guaranteed=True, contribution_scaled=False)], contribution_probability_cap=0.75)
    linkage = await _completed_fixture(async_session, test_user, reward_policy=policy)
    linkage_id, room_id, user_id = linkage.id, linkage.room_id, test_user.id

    def controlled_failure(stage):
        if stage == point:
            raise RuntimeError("MVP07 controlled pre-COMMIT failure")

    monkeypatch.setattr("app.services.raid_reward_settlement.phase2h_fault_inject", controlled_failure)
    worker = RaidSettlementWorkerService(async_session, worker_id="mvp07-rollback")
    with pytest.raises(RuntimeError, match="controlled pre-COMMIT"):
        await worker.run_once()
    async with AsyncSessionLocal() as observer:
        assert await observer.scalar(select(func.count()).select_from(RaidRewardSettlement).where(RaidRewardSettlement.room_id == room_id)) == 0, "Worker lease cleanup committed a failed settlement"
        assert await observer.scalar(select(func.count()).select_from(RaidSettlementEffect)) == 0
        assert await observer.scalar(select(func.count()).select_from(ItemInstance).where(ItemInstance.owner_user_id == user_id)) == 0

    monkeypatch.setattr("app.services.raid_reward_settlement.phase2h_fault_inject", lambda _: None)
    settled = await worker.run_once()
    assert settled is not None and settled.combat_linkage_id == linkage_id
    repeated = await RaidRewardSettlementService(async_session).settle(linkage_id)
    assert repeated.id == settled.id
    async with AsyncSessionLocal() as observer:
        assert await observer.scalar(select(func.count()).select_from(RaidRewardSettlement).where(RaidRewardSettlement.room_id == room_id)) == 1
        assert await observer.scalar(select(func.count()).select_from(RaidSettlementEffect)) == 1
        assert await observer.scalar(select(func.count()).select_from(ItemInstance).where(ItemInstance.owner_user_id == user_id)) == 1


def local_settings(monkeypatch, template_id):
    from app.core.config import settings
    from app.core.mvp_raid_profile import OWNED_DATA, PROFILE
    values = dict(MVP_RAID_PROFILE=PROFILE, MVP_RAID_MATERIAL_TEMPLATE_ID=template_id,
        MVP_RAID_OWNED_DATA_DIRECTORY=str(OWNED_DATA), MVP_RAID_ACTIVATION_ID=str(uuid4()),
        RAID_V2_ENABLED=True, RAID_WRITES_ENABLED=True, RAID_WORKER_ENABLED=True,
        RAID_COMBAT_BRIDGE_ENABLED=True, RAID_SETTLEMENT_ENABLED=True,
        RAID_SETTLEMENT_WORKER_ENABLED=True, COMBAT_V2_AUTHORITY_MODE="full_authority",
        COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY=False)
    for key, value in values.items():
        monkeypatch.setattr(settings, key, value)


async def local_terminal_case(session, user, monkeypatch):
    """Controlled completed-replay fixture: 3 heroes, 2 committed accounts.

    This isolates contribution/settlement; the separate execution tests and
    graphical encounter prove actual simulation and saved inputs.
    """
    import copy
    from app.database.models.combat_v2 import (
        CombatV2Battle, CombatV2BattleParticipant, CombatV2BattleEvent,
        CombatV2BattleCheckpoint, CombatV2ReplayManifest,
    )
    from app.database.models.raid_canonical import RaidRoomLockSnapshot, RaidRoomParticipant
    from app.services.mvp_raid_input import boss_definition, digest
    from app.services.pvp_material_reward import _material_identity
    from tests.test_crafting_completion import _fixture
    from tests.test_combat_v2_hardening import _user

    _, material, _, _ = await _fixture(session, user, duration=2, quantity=1)
    definition = boss_definition(await _material_identity(session, material.id))
    policy = definition["policy_snapshot"]["reward_policy"]
    linkage = await _completed_fixture(session, user, reward_policy=policy)
    other = await _user(session, "mvp07_second_contributor")
    extra = await _hero(session, owner_id=user.id, name="Second same-account contributor")
    foreign = await _hero(session, owner_id=other.id, name="Other-account contributor")
    room = await session.get(CanonicalRaidRoom, linkage.room_id)
    identity = await session.get(RaidBossIdentity, (await session.get(RaidBossIncarnation, room.incarnation_id)).boss_identity_id)
    identity.policy_snapshot = copy.deepcopy(definition["policy_snapshot"])
    lock = await session.scalar(select(RaidRoomLockSnapshot).where(RaidRoomLockSnapshot.room_id == room.id))
    payload = copy.deepcopy(lock.snapshot_json)
    payload["local_profile"] = definition["policy_snapshot"]["local_profile"]
    payload["participants"].extend([dict(hero_id=extra.id, user_id=user.id, clan_id=None), dict(hero_id=foreign.id, user_id=other.id, clan_id=None)])
    lock.snapshot_json, lock.reward_policy_version = payload, policy["version"]
    lock.snapshot_checksum = digest(payload)
    battle = await session.scalar(select(CombatV2Battle).where(CombatV2Battle.battle_uuid == linkage.combat_battle_uuid))
    battle.mode, battle.snapshot_checksum = "raid", lock.snapshot_checksum
    battle.total_events = 4
    battle.summary_json = dict(battle.summary_json, total_events=4)
    first_event = await session.scalar(select(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id, CombatV2BattleEvent.seq == 0))
    first_event.payload_json = dict(first_event.payload_json, remaining_hp=120)
    end = await session.scalar(select(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id, CombatV2BattleEvent.seq == 1))
    end.seq = 3
    await session.flush()
    for seq, hero, damage, remaining in ((1, extra, 50, 70), (2, foreign, 70, 0)):
        actor = "hero:" + str(hero.id)
        session.add(CombatV2BattleParticipant(battle_id=battle.id, combatant_id=actor,
            hero_id=hero.id, user_id=hero.owner_id, team_id="a", slot_index=seq,
            display_name=hero.name, primary_role="VANGUARD", spawn_x_cm=-100,
            spawn_z_cm=seq*100, spawn_facing_deg=0, snapshot_json={}))
        session.add(CombatV2BattleEvent(battle_id=battle.id, seq=seq, tick=seq+1,
            time_ms=(seq+1)*100, phase="ENGAGEMENT", event_type="DAMAGE", event_schema_version=1,
            actor_combatant_id=actor, primary_target_combatant_id="raid-boss:test",
            target_ids_json=["raid-boss:test"], payload_json={"amount": damage, "remaining_hp": remaining, "missed": False, "dodged": False}))
    checkpoint = await session.scalar(select(CombatV2BattleCheckpoint).where(CombatV2BattleCheckpoint.battle_id == battle.id))
    checkpoint.seq_after = 4
    checkpoint.combatant_states_json = list(checkpoint.combatant_states_json) + [dict(combatant_id="hero:"+str(h.id), state="active") for h in (extra, foreign)]
    manifest = await session.scalar(select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id))
    manifest.manifest_json = dict(manifest.manifest_json, event_count=4,
        summary=dict(manifest.manifest_json["summary"], total_events=4))
    for participant in payload["participants"]:
        reservation = RaidHeroReservation(id=str(uuid4()), room_id=room.id,
            hero_id=participant["hero_id"], user_id=participant["user_id"], state="RELEASED",
            reservation_business_key=room.id+":"+str(participant["hero_id"]))
        session.add(reservation)
        await session.flush()
        session.add(RaidRoomParticipant(id=str(uuid4()), room_id=room.id,
            user_id=participant["user_id"], hero_id=participant["hero_id"],
            reservation_id=reservation.id, operation_key=str(uuid4())))
    await session.commit()
    local_settings(monkeypatch, material.id)
    return dict(users=[user.id, other.id], heroes=[700001, extra.id, foreign.id],
        room=room.id, linkage=linkage.id, material=material.id, identity=identity.id)


@pytest.mark.asyncio
async def test_local_loot_is_once_per_committed_account_and_reads_are_inert(async_session, test_user, test_client, monkeypatch):
    import copy
    from decimal import Decimal
    from app.core.config import settings
    from app.database.models.models import ItemInstance
    from app.database.models.user import User
    from app.database.models.currency_transaction import CurrencyTransaction
    from app.database.models.raid_canonical import RaidSettlementEffect
    from app.services.raid_reward_settlement import RaidRewardSettlementService
    from tests.test_combat_v2_hardening import _user
    from tests.test_equipment_physical_integrity import headers
    case = await local_terminal_case(async_session, test_user, monkeypatch)
    service = RaidRewardSettlementService(async_session)
    settlement = await service.settle(case["linkage"])
    original_id = settlement.id
    effects = list((await async_session.scalars(select(RaidSettlementEffect).where(RaidSettlementEffect.settlement_id == original_id))).all())
    assert len(effects) == 2 and {row.user_id for row in effects} == set(case["users"])
    assert all(row.effect_type == "PHYSICAL_ITEM" for row in effects)
    before_count = await async_session.scalar(select(func.count()).select_from(ItemInstance))
    identity = await async_session.get(RaidBossIdentity, case["identity"])
    changed = copy.deepcopy(identity.policy_snapshot)
    changed["reward_policy"]["version"] = "future-catalog-policy"
    identity.policy_snapshot = changed
    await async_session.commit()
    monkeypatch.setattr(settings, "MVP_RAID_ACTIVATION_ID", str(uuid4()))
    monkeypatch.setattr(settings, "MVP_RAID_MATERIAL_TEMPLATE_ID", 2147483647)
    assert (await service.settle(case["linkage"])).id == original_id
    outsider = await _user(async_session, "mvp07_nonmember")
    await async_session.commit()
    for user_id in case["users"]:
        snapshots = []
        for _ in range(2):
            response = await test_client.get(f"/raid-v2/rooms/{case['room']}/rewards", headers=headers(user_id))
            assert response.status_code == 200, response.text
            body = response.json()
            assert body["status"] == "SETTLED" and len(body["effects"]) == 1
            effect = body["effects"][0]
            assert effect["user_id"] == effect["result"]["user_id"] == user_id
            assert effect["result"]["item_instance_id"] > 0 and effect["result"]["quantity"] == 1
            assert effect["result"]["ownership_version"] == 1
            assert effect["payload_snapshot"]["display_name"]
            snapshots.append(effect)
        assert snapshots[0] == snapshots[1]
    assert (await test_client.get(f"/raid-v2/rooms/{case['room']}/rewards", headers=headers(outsider.id))).status_code == 403
    assert await async_session.scalar(select(func.count()).select_from(ItemInstance)) == before_count
    assert await async_session.scalar(select(func.count()).select_from(CurrencyTransaction).where(CurrencyTransaction.user_id.in_(case["users"]))) == 0
    users = list((await async_session.scalars(select(User).where(User.id.in_(case["users"])).execution_options(populate_existing=True))).all())
    assert all(row.balance == Decimal("1000.00") and row.reserved == 0 for row in users)


@pytest.mark.asyncio
async def test_local_alloy_full_warehouse_is_canonical_overflow(async_session, test_user, monkeypatch):
    from app.database.models.models import ItemOwnership
    from app.services.item_ownership import ItemOwnershipService
    from app.services.raid_reward_settlement import RaidRewardSettlementService
    case = await local_terminal_case(async_session, test_user, monkeypatch)
    for _ in range(99):
        await ItemOwnershipService(async_session).create_reward_item(case["users"][0], case["material"])
    await async_session.commit()
    settled = await RaidRewardSettlementService(async_session).settle(case["linkage"])
    result = next(row for row in settled.result_snapshot["effects"] if row["user_id"] == case["users"][0])
    assert result["delivery"] == "overflow" and result["quantity"] == 1
    ownership = await async_session.scalar(select(ItemOwnership).where(ItemOwnership.item_instance_id == result["item_instance_id"]))
    assert ownership.location_type == "WAREHOUSE" and ownership.warehouse_x is None and ownership.warehouse_y is None
    assert (await RaidRewardSettlementService(async_session).settle(case["linkage"])).id == settled.id


@pytest.mark.asyncio
async def test_invalid_local_profile_never_falls_back_to_general_workers(async_session, monkeypatch):
    from app.core.config import settings
    from app.services.raid_settlement_worker import RaidSettlementWorkerService
    from app.services.raid_reward_settlement import RaidRewardOutboxService
    from app.services.raid_gate import require_compat_v2_write_enabled
    local_settings(monkeypatch, 1)
    monkeypatch.setattr(settings, "MVP_RAID_ACTIVATION_ID", "invalid")
    for service in (RaidSettlementWorkerService, RaidRewardOutboxService):
        with pytest.raises(HTTPException) as error:
            await service(async_session).claim_pending()
        assert error.value.detail["code"] == "MVP_RAID_PROFILE_REJECTED"
    with pytest.raises(HTTPException) as error:
        require_compat_v2_write_enabled()
    assert error.value.detail["code"] == "RAID_LEGACY_API_RETIRED"


@pytest.mark.asyncio
async def test_local_workers_do_not_retroactively_settle_or_deliver_unrelated_raid(async_session, test_user, monkeypatch):
    from app.database.models.raid_canonical import RaidOutbox, RaidRewardSettlement
    from app.services.raid_reward_settlement import RaidRewardSettlementService, RaidRewardOutboxService, RaidSettlementError
    from app.services.raid_settlement_worker import RaidSettlementWorkerService
    for key in ("RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED", "RAID_SETTLEMENT_ENABLED"):
        from app.core.config import settings
        monkeypatch.setattr(settings, key, True)
    linkage = await _completed_fixture(async_session, test_user)
    settled = await RaidRewardSettlementService(async_session).settle(linkage.id)
    # A different old victory is still unsettled; neither old policy is local.
    old = await _completed_fixture(async_session, test_user)
    local_settings(monkeypatch, 1)
    assert await RaidSettlementWorkerService(async_session).claim_pending() is None
    assert await RaidRewardOutboxService(async_session).claim_pending() is None
    with pytest.raises(RaidSettlementError) as rejected:
        await RaidRewardSettlementService(async_session).settle(old.id)
    assert rejected.value.code == "MVP_RAID_SCOPE_REJECTED"
    assert await async_session.scalar(select(func.count()).select_from(RaidRewardSettlement)) == 1
    rows = list((await async_session.scalars(select(RaidOutbox))).all())
    assert len(rows) == 2 and all(row.state == "PENDING" for row in rows)


@pytest.mark.asyncio
async def test_canonical_raid_flags_never_authorize_unfenced_parallel_room(async_session, test_user, test_client, monkeypatch):
    from app.core.config import settings
    from app.services.raid_boss.room_service import RoomService
    from app.services.raid_gate import require_v2_write_enabled
    from tests.test_equipment_physical_integrity import headers
    monkeypatch.setattr(settings, "MVP_RAID_PROFILE", "")
    monkeypatch.setattr(settings, "RAID_V2_ENABLED", True)
    monkeypatch.setattr(settings, "RAID_WRITES_ENABLED", True)
    require_v2_write_enabled()
    for path in ("start", "lock", "ready?hero_id=1"):
        response = await test_client.post("/raid-rooms/1/" + path, headers=headers(test_user.id))
        assert response.status_code == 410 and response.json()["detail"]["code"] == "RAID_LEGACY_API_RETIRED"
    with pytest.raises(HTTPException) as retired:
        await RoomService(async_session).join_room(1, test_user.id, 1)
    assert retired.value.status_code == 410


@pytest.mark.asyncio
async def test_local_profile_keeps_parallel_compatibility_writers_closed(async_session, test_user, test_client, monkeypatch):
    from app.services.raid_gate import require_v2_write_enabled
    from tests.test_equipment_physical_integrity import headers
    local_settings(monkeypatch, 1)
    require_v2_write_enabled()  # canonical gate is still the original guard
    response = await test_client.post("/raid-rooms/1/start", headers=headers(test_user.id))
    assert response.status_code == 410 and response.json()["detail"]["code"] == "RAID_LEGACY_API_RETIRED"
    response = await test_client.post("/raid/start", headers=headers(test_user.id), json={"boss_id": 1, "hero_ids": []})
    assert response.status_code == 410 and response.json()["detail"]["code"] == "RAID_LEGACY_API_RETIRED"


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome,zero_reason", [
    ("BOSS_VICTORY", "DEFEAT"), ("TECHNICAL_FAILURE", "TECHNICAL_FAILURE"),
    ("CANCELLED", "CANCELLED"), ("EXPIRED", "EXPIRED"),
])
async def test_local_nonvictory_has_zero_physical_and_financial_effects(
    async_session, test_user, test_client, monkeypatch, outcome, zero_reason,
):
    """Controlled terminal policy guard; actual kernel terminals are separate."""
    from app.database.models.models import ItemInstance
    from app.database.models.user import User
    from app.database.models.currency_transaction import CurrencyTransaction
    from app.database.models.raid_canonical import RaidCombatLinkage, RaidOutbox, RaidRewardSettlement, RaidSettlementEffect
    from app.services.raid_reward_settlement import RaidRewardSettlementService, RaidSettlementError
    from app.services.raid_settlement_worker import RaidSettlementWorkerService
    from tests.test_equipment_physical_integrity import headers

    case = await local_terminal_case(async_session, test_user, monkeypatch)
    linkage = await async_session.get(RaidCombatLinkage, case["linkage"])
    linkage.outcome = outcome
    room = await async_session.get(CanonicalRaidRoom, case["room"])
    if outcome in {"CANCELLED", "EXPIRED"}:
        room.state = outcome
    elif outcome == "TECHNICAL_FAILURE":
        room.state = "FAILED_TERMINAL"
        linkage.status = "FAILED_TERMINAL"
    incarnation = await async_session.get(RaidBossIncarnation, room.incarnation_id)
    incarnation.state = "ALIVE"
    await async_session.commit()
    async def unchanged_state():
        users = list((await async_session.scalars(select(User).where(User.id.in_(case["users"]))
            .order_by(User.id).execution_options(populate_existing=True))).all())
        return ([(row.id, row.balance, row.reserved) for row in users],
            await async_session.scalar(select(func.count()).select_from(ItemInstance)),
            await async_session.scalar(select(func.count()).select_from(CurrencyTransaction)
                .where(CurrencyTransaction.user_id.in_(case["users"]))))
    before = await unchanged_state()
    with pytest.raises(RaidSettlementError) as rejected:
        await RaidRewardSettlementService(async_session).settle(case["linkage"])
    assert rejected.value.code == "RAID_SETTLEMENT_NOT_ELIGIBLE"
    assert await RaidSettlementWorkerService(async_session).run_once() is None
    for model in (RaidRewardSettlement, RaidSettlementEffect, RaidOutbox):
        assert await async_session.scalar(select(func.count()).select_from(model)) == 0
    for user_id in case["users"]:
        response = await test_client.get(f"/raid-v2/rooms/{case['room']}/rewards", headers=headers(user_id))
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "ZERO" and response.json()["zero_reason"] == zero_reason
        assert response.json()["effects"] == []
    assert await unchanged_state() == before
