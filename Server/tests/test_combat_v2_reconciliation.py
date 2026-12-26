"""Operational reconciliation tests for Combat V2 full-authority stuck rooms."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select

from app.database.models.battle_room import (
    BattleResult,
    BattleRoom,
    BattleRoomMode,
    BattleRoomStatus,
    HeroOrder,
)
from app.database.models.combat_v2 import CombatV2ReplayManifest
from app.database.models.hero import Hero
from app.database.models.user import User
from app.services.combat_v2.persistence_service import CombatV2PersistenceService
from app.services.combat_v2.reconciliation import (
    CombatV2ReconciliationError,
    CombatV2ReconciliationService,
)
from app.services.combat_v2.result_projection import project_completed_battle_result
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
from app.schemas.combat_v2_replay import BattleSummary, InitialBattleState, ReplayManifest


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _participant(
    *,
    combatant_id: str,
    hero_id: int,
    user_id: int,
    team_id: str,
    slot_index: int,
    display_name: str,
    attack_power: int,
    max_hp: int,
    spawn_x_cm: int,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,
        slot_index=slot_index,
        display_name=display_name,
        primary_role="STRIKER",
        secondary_role=None,
        health_base=max_hp,
        stamina_base=20,
        defense_base=0,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=0,
        willpower_base=0,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        accuracy=0,
        evasion=0,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=0,
        basic_attack_range_cm=120,
        basic_attack_interval_ticks=1,
        preferred_range_cm=120,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=0,
        spawn_facing_deg=0 if team_id == "a" else 180,
        order_stance="attack",
        order_primary_action="basic_attack",
        order_primary_target=None,
        order_fallback_rule=None,
        order_reactive_trigger=None,
        team_directive={},
        trust_by_ally_combatant_id={},
        tag_codes=[],
        passive_modifiers={},
        skills=[],
    )


def _prepared_manifest(initial_state: InitialBattleState) -> ReplayManifest:
    return ReplayManifest(
        battle_uuid=initial_state.battle_uuid,
        room_id=initial_state.room_id,
        mode=initial_state.mode,
        arena_id=initial_state.arena_id,
        sim_version=initial_state.sim_version,
        event_schema_version=initial_state.event_schema_version,
        tick_rate=initial_state.tick_rate,
        seed_fingerprint=initial_state.seed_fingerprint,
        snapshot_checksum=initial_state.snapshot_checksum,
        initial_state=initial_state,
        summary=BattleSummary(
            battle_uuid=initial_state.battle_uuid,
            status="prepared",
            total_ticks=0,
            total_events=0,
        ),
        event_count=0,
        checkpoint_ticks=[],
        presentation_defaults={},
    )


def _planning_governance(room: BattleRoom) -> dict[str, int | None]:
    return {
        "team_a_captain_user_id": room.team_a_captain_user_id,
        "team_b_captain_user_id": room.team_b_captain_user_id,
        "team_a_plan_version": int(room.team_a_plan_version or 1),
        "team_b_plan_version": int(room.team_b_plan_version or 1),
    }


async def _create_room(async_session, *, label: str, status: BattleRoomStatus) -> dict[str, object]:
    suffix = uuid4().hex[:10]
    user_a = User(
        username=f"{label}_a_{suffix}",
        email=f"{label}_a_{suffix}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    user_b = User(
        username=f"{label}_b_{suffix}",
        email=f"{label}_b_{suffix}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add_all([user_a, user_b])
    await async_session.flush()

    hero_a = Hero(
        owner_id=user_a.id,
        name=f"{label} Alpha",
        primary_role="STRIKER",
        locale="en",
    )
    hero_b = Hero(
        owner_id=user_b.id,
        name=f"{label} Beta",
        primary_role="STRIKER",
        locale="en",
    )
    async_session.add_all([hero_a, hero_b])
    await async_session.flush()

    room = BattleRoom(
        creator_id=user_a.id,
        mode=BattleRoomMode.one_v_one,
        status=status,
        team_a_ids=[user_a.id],
        team_b_ids=[user_b.id],
        team_a_hero_ids=[hero_a.id] if status != BattleRoomStatus.completed else [],
        team_b_hero_ids=[hero_b.id] if status != BattleRoomStatus.completed else [],
        team_a_directives={"priority_target": str(hero_b.id)},
        team_b_directives={"priority_target": str(hero_a.id)},
        team_a_captain_user_id=user_a.id,
        team_b_captain_user_id=user_b.id,
        team_a_plan_version=2,
        team_b_plan_version=3,
        ready_a=[user_a.id],
        ready_b=[user_b.id],
        started_at=_utcnow(),
        finished_at=_utcnow() if status == BattleRoomStatus.completed else None,
    )
    async_session.add(room)
    await async_session.flush()

    if status != BattleRoomStatus.completed:
        async_session.add_all(
            [
                HeroOrder(
                    room_id=room.id,
                    user_id=user_a.id,
                    hero_id=hero_a.id,
                    stance="attack",
                    primary_action="basic_attack",
                    primary_target=str(hero_b.id),
                ),
                HeroOrder(
                    room_id=room.id,
                    user_id=user_b.id,
                    hero_id=hero_b.id,
                    stance="attack",
                    primary_action="basic_attack",
                    primary_target=str(hero_a.id),
                ),
            ]
        )

    await async_session.commit()
    await async_session.refresh(room)
    return {
        "room": room,
        "user_a": user_a,
        "user_b": user_b,
        "hero_a": hero_a,
        "hero_b": hero_b,
    }


def _initial_state(room_data: dict[str, object]) -> InitialBattleState:
    room = room_data["room"]
    hero_a = room_data["hero_a"]
    hero_b = room_data["hero_b"]
    user_a = room_data["user_a"]
    user_b = room_data["user_b"]
    battle_uuid = str(uuid4())
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=room.id,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_full_authority",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint=f"seed-{battle_uuid}",
        team_a_user_ids=[user_a.id],
        team_b_user_ids=[user_b.id],
        team_directives={
            "a": {"priority_target": str(hero_b.id)},
            "b": {"priority_target": str(hero_a.id)},
        },
        participants=[
            _participant(
                combatant_id="a0",
                hero_id=hero_a.id,
                user_id=user_a.id,
                team_id="a",
                slot_index=0,
                display_name=hero_a.name,
                attack_power=20,
                max_hp=30,
                spawn_x_cm=0,
            ),
            _participant(
                combatant_id="b0",
                hero_id=hero_b.id,
                user_id=user_b.id,
                team_id="b",
                slot_index=0,
                display_name=hero_b.name,
                attack_power=1,
                max_hp=10,
                spawn_x_cm=80,
            ),
        ],
        build_warnings=[],
    )


async def _persist_completed_combat_v2(async_session, room_data: dict[str, object]):
    initial_state = _initial_state(room_data)
    await CombatV2PersistenceService(async_session).create_prepared_battle_package(
        initial_state=initial_state,
        manifest=_prepared_manifest(initial_state),
    )
    completed_result = await CombatV2SimulationPersistenceService(async_session).run_and_persist(
        initial_state,
        max_ticks=8,
    )
    await async_session.commit()
    return initial_state, completed_result


async def _battle_result_count(async_session, room_id: int) -> int:
    return int(
        (
            await async_session.execute(
                select(func.count()).select_from(BattleResult).where(BattleResult.room_id == room_id)
            )
        ).scalar_one()
    )


@pytest.mark.asyncio
async def test_reconcile_room_from_completed_combat_v2_repairs_stuck_simulating_room(async_session):
    room_data = await _create_room(
        async_session,
        label="ReconcileRepair",
        status=BattleRoomStatus.simulating,
    )
    room = room_data["room"]
    room_id = int(room.id)
    initial_state, completed_result = await _persist_completed_combat_v2(async_session, room_data)
    expected_projection = project_completed_battle_result(
        initial_state=initial_state,
        completed_result=completed_result,
        hero_names=None,
        hero_team=None,
        team_directives=initial_state.team_directives,
        planning_governance=_planning_governance(room),
    )

    result = await CombatV2ReconciliationService(async_session).reconcile_room_from_completed_combat_v2(
        room_id
    )

    repaired_room = await async_session.get(BattleRoom, room_id)
    repaired_result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    remaining_orders = list(
        (
            await async_session.execute(select(HeroOrder).where(HeroOrder.room_id == room_id))
        ).scalars().all()
    )

    assert result.status == "reconciled"
    assert result.reason == "reconciled_from_completed_combat_v2"
    assert result.battle_uuid == initial_state.battle_uuid
    assert repaired_room is not None
    assert repaired_room.status == BattleRoomStatus.completed
    assert list(repaired_room.team_a_hero_ids or []) == []
    assert list(repaired_room.team_b_hero_ids or []) == []
    assert repaired_result is not None
    assert repaired_result.winner_team == expected_projection.winner_team
    assert repaired_result.battle_log == expected_projection.battle_log
    assert repaired_result.rewards == {}
    assert repaired_result.tactical_recap["summary"]["winner_team"] == expected_projection.winner_team
    assert repaired_result.tactical_recap["summary"]["rounds_played"] == expected_projection.rounds_done
    assert remaining_orders == []


@pytest.mark.asyncio
async def test_reconcile_room_from_completed_combat_v2_logs_side_effects_skipped(async_session, caplog):
    room_data = await _create_room(
        async_session,
        label="ReconcilePolicyLog",
        status=BattleRoomStatus.simulating,
    )
    room = room_data["room"]
    room_id = int(room.id)
    await _persist_completed_combat_v2(async_session, room_data)
    caplog.set_level("INFO", logger="app.services.combat_v2.reconciliation")

    result = await CombatV2ReconciliationService(async_session).reconcile_room_from_completed_combat_v2(
        room_id
    )

    assert result.status == "reconciled"
    assert f"combat_v2.reconciliation_side_effects_skipped room_id={room_id}" in caplog.text
    assert "rewards={}" in caplog.text
    assert "trust=skipped" in caplog.text
    assert "betting=skipped" in caplog.text


@pytest.mark.asyncio
async def test_reconcile_room_from_completed_combat_v2_completed_room_is_noop(async_session):
    room_data = await _create_room(
        async_session,
        label="ReconcileNoopCompleted",
        status=BattleRoomStatus.completed,
    )
    room = room_data["room"]
    room_id = int(room.id)
    async_session.add(
        BattleResult(
            room_id=room_id,
            winner_team="a",
            battle_log=[{"seq": 0, "event": "noop"}],
            tactical_recap={"summary": {"winner_team": "a"}},
            rewards={"1": {"coins": 1}},
        )
    )
    await async_session.commit()

    result = await CombatV2ReconciliationService(async_session).reconcile_room_from_completed_combat_v2(
        room_id
    )

    assert result.status == "noop"
    assert result.reason == "already_completed"
    assert await _battle_result_count(async_session, room_id) == 1


@pytest.mark.asyncio
async def test_reconcile_room_from_completed_combat_v2_without_completed_authority_is_not_recoverable(async_session):
    room_data = await _create_room(
        async_session,
        label="ReconcileMissingAuthority",
        status=BattleRoomStatus.simulating,
    )
    room = room_data["room"]
    room_id = int(room.id)

    result = await CombatV2ReconciliationService(async_session).reconcile_room_from_completed_combat_v2(
        room_id
    )

    assert result.status == "not_recoverable"
    assert result.reason == "completed_combat_v2_missing"
    assert await _battle_result_count(async_session, room_id) == 0


@pytest.mark.asyncio
async def test_reconcile_room_from_completed_combat_v2_does_not_create_duplicate_battle_result(async_session):
    room_data = await _create_room(
        async_session,
        label="ReconcileDuplicateResult",
        status=BattleRoomStatus.simulating,
    )
    room = room_data["room"]
    room_id = int(room.id)
    async_session.add(
        BattleResult(
            room_id=room_id,
            winner_team="b",
            battle_log=[{"seq": 0, "event": "existing"}],
            tactical_recap={"summary": {"winner_team": "b"}},
            rewards={"2": {"coins": 2}},
        )
    )
    await async_session.commit()

    result = await CombatV2ReconciliationService(async_session).reconcile_room_from_completed_combat_v2(
        room_id
    )

    assert result.status == "noop"
    assert result.reason == "battle_result_exists"
    assert await _battle_result_count(async_session, room_id) == 1


@pytest.mark.asyncio
async def test_reconcile_room_from_completed_combat_v2_is_idempotent(async_session):
    room_data = await _create_room(
        async_session,
        label="ReconcileIdempotent",
        status=BattleRoomStatus.simulating,
    )
    room = room_data["room"]
    room_id = int(room.id)
    await _persist_completed_combat_v2(async_session, room_data)
    service = CombatV2ReconciliationService(async_session)

    first = await service.reconcile_room_from_completed_combat_v2(room_id)
    second = await service.reconcile_room_from_completed_combat_v2(room_id)

    assert first.status == "reconciled"
    assert second.status == "noop"
    assert second.reason == "already_completed"
    assert await _battle_result_count(async_session, room_id) == 1


@pytest.mark.asyncio
async def test_reconcile_room_cleanup_only_repairs_room_with_existing_battle_result(async_session):
    room_data = await _create_room(
        async_session,
        label="ReconcileCleanupOnly",
        status=BattleRoomStatus.simulating,
    )
    room = room_data["room"]
    room_id = int(room.id)
    async_session.add(
        BattleResult(
            room_id=room_id,
            winner_team="a",
            battle_log=[{"seq": 0, "event": "existing"}],
            tactical_recap={"summary": {"winner_team": "a"}},
            rewards={"1": {"coins": 1}},
        )
    )
    await async_session.commit()

    result = await CombatV2ReconciliationService(async_session).reconcile_room_cleanup_only(room_id)

    repaired_room = await async_session.get(BattleRoom, room_id)
    repaired_result = (
        await async_session.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()
    remaining_orders = list(
        (
            await async_session.execute(select(HeroOrder).where(HeroOrder.room_id == room_id))
        ).scalars().all()
    )

    assert result.status == "reconciled"
    assert result.reason == "cleanup_only_reconciled"
    assert repaired_room is not None
    assert repaired_room.status == BattleRoomStatus.completed
    assert list(repaired_room.team_a_hero_ids or []) == []
    assert list(repaired_room.team_b_hero_ids or []) == []
    assert repaired_result is not None
    assert repaired_result.winner_team == "a"
    assert repaired_result.battle_log == [{"seq": 0, "event": "existing"}]
    assert await _battle_result_count(async_session, room_id) == 1
    assert remaining_orders == []


@pytest.mark.asyncio
async def test_reconcile_room_cleanup_only_is_idempotent(async_session):
    room_data = await _create_room(
        async_session,
        label="ReconcileCleanupIdempotent",
        status=BattleRoomStatus.simulating,
    )
    room = room_data["room"]
    room_id = int(room.id)
    async_session.add(
        BattleResult(
            room_id=room_id,
            winner_team="b",
            battle_log=[{"seq": 0, "event": "existing"}],
            tactical_recap={"summary": {"winner_team": "b"}},
            rewards={"2": {"coins": 2}},
        )
    )
    await async_session.commit()
    service = CombatV2ReconciliationService(async_session)

    first = await service.reconcile_room_cleanup_only(room_id)
    second = await service.reconcile_room_cleanup_only(room_id)

    assert first.status == "reconciled"
    assert second.status == "noop"
    assert second.reason == "already_completed"
    assert await _battle_result_count(async_session, room_id) == 1


@pytest.mark.asyncio
async def test_reconcile_room_from_completed_combat_v2_missing_manifest_fails_clearly(async_session):
    room_data = await _create_room(
        async_session,
        label="ReconcileMissingManifest",
        status=BattleRoomStatus.simulating,
    )
    room = room_data["room"]
    room_id = int(room.id)
    initial_state, _completed_result = await _persist_completed_combat_v2(async_session, room_data)

    await async_session.execute(
        delete(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_uuid == initial_state.battle_uuid)
    )
    await async_session.commit()

    with pytest.raises(CombatV2ReconciliationError, match="missing its replay manifest"):
        await CombatV2ReconciliationService(async_session).reconcile_room_from_completed_combat_v2(
            room_id
        )

    room_after = await async_session.get(BattleRoom, room_id)
    assert room_after is not None
    assert room_after.status == BattleRoomStatus.simulating
    assert await _battle_result_count(async_session, room_id) == 0
