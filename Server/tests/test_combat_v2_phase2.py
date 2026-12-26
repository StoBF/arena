"""Combat V2 Phase 2 MVP runtime persistence tests."""

from __future__ import annotations

from decimal import Decimal
from uuid import uuid4
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import delete, func, select

from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleCheckpoint,
    CombatV2BattleEvent,
    CombatV2BattleParticipant,
    CombatV2ReplayManifest,
)
from app.database.models.user import User
from app.schemas.combat_v2_replay import BattleSummary, InitialBattleState, ReplayManifest
from app.services.combat_v2.persistence_service import (
    CombatV2ConsistencyError,
    CombatV2PersistenceError,
    CombatV2PersistenceService,
)
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_persistence import (
    CombatV2SimulationPersistenceService,
)


def _participant(
    *,
    team_id: str,
    slot_index: int,
    hero_id: int,
    user_id: int,
    attack_power: int,
    max_hp: int = 60,
    defense_base: int = 5,
    spawn_x_cm: int = 0,
    spawn_z_cm: int = 0,
    spawn_facing_deg: int = 0,
    move_speed_cm_per_tick: int = 200,
    basic_attack_range_cm: int = 100,
    basic_attack_interval_ticks: int = 1,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=f"{team_id}-{slot_index}-hero-{hero_id}",
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,
        slot_index=slot_index,
        display_name=f"Hero {hero_id}",
        primary_role="STRIKER",
        secondary_role=None,
        health_base=max_hp,
        stamina_base=80,
        defense_base=defense_base,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=5,
        willpower_base=5,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        accuracy=10,
        evasion=10,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=move_speed_cm_per_tick,
        basic_attack_range_cm=basic_attack_range_cm,
        basic_attack_interval_ticks=basic_attack_interval_ticks,
        preferred_range_cm=basic_attack_range_cm,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=spawn_facing_deg,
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


def _initial_state(
    *,
    battle_uuid: str,
    participants: list[CombatantSnapshot] | None = None,
    snapshot_checksum: str | None = None,
    seed_fingerprint: str | None = None,
) -> InitialBattleState:
    roster = participants or [
        _participant(
            team_id="a",
            slot_index=0,
            hero_id=101,
            user_id=201,
            attack_power=25,
            spawn_z_cm=-300,
            spawn_facing_deg=0,
        ),
        _participant(
            team_id="b",
            slot_index=0,
            hero_id=102,
            user_id=202,
            attack_power=20,
            spawn_z_cm=300,
            spawn_facing_deg=180,
        ),
    ]
    team_a_user_ids = [participant.user_id for participant in roster if participant.team_id == "a"]
    team_b_user_ids = [participant.user_id for participant in roster if participant.team_id == "b"]
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase2",
        snapshot_checksum=snapshot_checksum or f"checksum-{battle_uuid}",
        seed_fingerprint=seed_fingerprint or f"seed-{battle_uuid}",
        team_a_user_ids=team_a_user_ids,
        team_b_user_ids=team_b_user_ids,
        team_directives={"a": {}, "b": {}},
        participants=roster,
        build_warnings=[],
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


async def _prepare_battle_package(async_session, initial_state: InitialBattleState) -> ReplayManifest:
    manifest = _prepared_manifest(initial_state)
    await CombatV2PersistenceService(async_session).create_prepared_battle_package(
        initial_state=initial_state,
        manifest=manifest,
    )
    return manifest


async def _battle_rows(async_session, battle_uuid: str):
    battle = (
        await async_session.execute(
            select(CombatV2Battle).where(CombatV2Battle.battle_uuid == battle_uuid)
        )
    ).scalars().first()
    manifest_row = None
    events: list[CombatV2BattleEvent] = []
    checkpoints: list[CombatV2BattleCheckpoint] = []
    if battle is not None:
        manifest_row = (
            await async_session.execute(
                select(CombatV2ReplayManifest).where(
                    CombatV2ReplayManifest.battle_id == battle.id
                )
            )
        ).scalars().first()
        events = list(
            (
                await async_session.execute(
                    select(CombatV2BattleEvent)
                    .where(CombatV2BattleEvent.battle_id == battle.id)
                    .order_by(CombatV2BattleEvent.seq)
                )
            ).scalars().all()
        )
        checkpoints = list(
            (
                await async_session.execute(
                    select(CombatV2BattleCheckpoint)
                    .where(CombatV2BattleCheckpoint.battle_id == battle.id)
                    .order_by(CombatV2BattleCheckpoint.tick, CombatV2BattleCheckpoint.seq_after)
                )
            ).scalars().all()
        )
    return battle, manifest_row, events, checkpoints


async def _wipe_battle(async_session, battle_uuid: str) -> None:
    battle = (
        await async_session.execute(
            select(CombatV2Battle).where(CombatV2Battle.battle_uuid == battle_uuid)
        )
    ).scalars().first()
    if battle is None:
        return
    await async_session.execute(
        delete(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id)
    )
    await async_session.execute(
        delete(CombatV2BattleCheckpoint).where(CombatV2BattleCheckpoint.battle_id == battle.id)
    )
    await async_session.execute(
        delete(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id)
    )
    await async_session.execute(
        delete(CombatV2BattleParticipant).where(CombatV2BattleParticipant.battle_id == battle.id)
    )
    await async_session.execute(
        delete(CombatV2Battle).where(CombatV2Battle.id == battle.id)
    )
    await async_session.commit()
    async_session.expire_all()


def _event_signature_from_rows(rows: list[CombatV2BattleEvent]) -> list[tuple]:
    return [
        (
            int(row.seq),
            int(row.tick),
            int(row.time_ms),
            str(row.phase),
            str(row.event_type),
            row.actor_combatant_id,
            row.primary_target_combatant_id,
            row.position_x_cm,
            row.position_z_cm,
            row.facing_deg,
            int(row.importance),
            list(row.target_ids_json),
            list(row.cinematic_tags_json),
            dict(row.presentation_hints_json),
            dict(row.payload_json),
        )
        for row in rows
    ]


def _event_signature_from_result(result) -> list[tuple]:
    return [
        (
            int(event.seq),
            int(event.tick),
            int(event.time_ms),
            str(event.phase),
            event.event_type.value,
            event.actor_combatant_id,
            event.target_ids[0] if event.target_ids else None,
            event.position_x_cm,
            event.position_z_cm,
            event.facing_deg,
            int(event.importance),
            list(event.target_ids),
            list(event.cinematic_tags),
            dict(event.presentation_hints),
            dict(event.payload),
        )
        for event in result.simulation_result.events
    ]


@pytest.mark.asyncio
async def test_simulation_persistence_happy_path_updates_completed_state(async_session):
    initial = _initial_state(battle_uuid=f"battle-{uuid4().hex}")
    await _prepare_battle_package(async_session, initial)

    result = await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)
    battle, manifest_row, events, checkpoints = await _battle_rows(async_session, initial.battle_uuid)
    stored_manifest = ReplayManifest.model_validate(manifest_row.manifest_json)

    assert battle is not None
    assert manifest_row is not None
    assert battle.status == "completed"
    assert battle.winner_team == result.simulation_result.winner_team
    assert battle.total_ticks == result.simulation_result.total_ticks
    assert battle.total_events == result.simulation_result.total_events
    assert int(
        (
            await async_session.execute(
                select(func.count()).select_from(CombatV2Battle).where(
                    CombatV2Battle.battle_uuid == initial.battle_uuid
                )
            )
        ).scalar_one()
    ) == 1

    assert [row.seq for row in events] == list(range(len(events)))
    assert _event_signature_from_rows(events) == _event_signature_from_result(result)
    assert len(checkpoints) == 2
    assert [row.tick for row in checkpoints] == [0, result.simulation_result.total_ticks]
    assert [row.seq_after for row in checkpoints] == [0, result.simulation_result.total_events]

    assert manifest_row.initial_state_json == initial.model_dump(mode="json")
    assert manifest_row.manifest_json == result.completed_manifest.model_dump(mode="json")
    assert stored_manifest.model_dump(mode="json") == result.completed_manifest.model_dump(mode="json")
    assert stored_manifest.summary.status == "completed"
    assert stored_manifest.summary.winner_team == result.simulation_result.winner_team
    assert stored_manifest.summary.total_ticks == result.simulation_result.total_ticks
    assert stored_manifest.summary.total_events == result.simulation_result.total_events
    assert battle.summary_json == stored_manifest.summary.model_dump(mode="json")
    assert battle.summary_json["winner_team"] == result.simulation_result.winner_team
    assert battle.summary_json["total_ticks"] == result.simulation_result.total_ticks
    assert battle.summary_json["total_events"] == result.simulation_result.total_events
    assert stored_manifest.event_count == result.simulation_result.total_events
    assert stored_manifest.checkpoint_ticks == [0, result.simulation_result.total_ticks]

    final_checkpoint = checkpoints[-1]
    assert final_checkpoint.combatant_states_json == result.simulation_result.final_combatant_states
    assert final_checkpoint.arena_state_json["winner_team"] == result.simulation_result.winner_team
    assert final_checkpoint.metadata_json["checkpoint_kind"] == "final"
    assert final_checkpoint.metadata_json["collapsed_initial"] is False


@pytest.mark.asyncio
async def test_simulation_persistence_fails_when_prepared_battle_missing(async_session):
    initial = _initial_state(battle_uuid=f"battle-{uuid4().hex}")

    with pytest.raises(CombatV2PersistenceError):
        await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)


@pytest.mark.asyncio
async def test_simulation_persistence_fails_when_manifest_missing(async_session):
    initial = _initial_state(battle_uuid=f"battle-{uuid4().hex}")
    persistence = CombatV2PersistenceService(async_session)
    battle = await persistence.create_prepared_battle(
        initial_state=initial,
        summary=BattleSummary(battle_uuid=initial.battle_uuid, status="prepared"),
    )
    await persistence.create_participants(battle=battle, participants=initial.participants)
    await async_session.commit()

    with pytest.raises(CombatV2PersistenceError):
        await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)


@pytest.mark.asyncio
async def test_simulation_persistence_fails_when_battle_not_prepared(async_session):
    initial = _initial_state(battle_uuid=f"battle-{uuid4().hex}")
    await _prepare_battle_package(async_session, initial)
    battle, _, _, _ = await _battle_rows(async_session, initial.battle_uuid)
    battle.status = "completed"
    await async_session.commit()

    with pytest.raises(CombatV2ConsistencyError):
        await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)


@pytest.mark.asyncio
async def test_simulation_persistence_fails_when_manifest_not_prepared(async_session):
    initial = _initial_state(battle_uuid=f"battle-{uuid4().hex}")
    prepared_manifest = await _prepare_battle_package(async_session, initial)
    battle, manifest_row, _, _ = await _battle_rows(async_session, initial.battle_uuid)
    manifest_row.manifest_json = prepared_manifest.model_copy(
        update={
            "summary": prepared_manifest.summary.model_copy(
                update={"status": "completed"}
            )
        }
    ).model_dump(mode="json")
    await async_session.commit()

    with pytest.raises(CombatV2ConsistencyError):
        await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)


@pytest.mark.asyncio
async def test_simulation_persistence_fails_when_manifest_initial_state_mismatches(async_session):
    initial = _initial_state(battle_uuid=f"battle-{uuid4().hex}")
    prepared_manifest = await _prepare_battle_package(async_session, initial)
    _, manifest_row, _, _ = await _battle_rows(async_session, initial.battle_uuid)
    corrupted_initial = prepared_manifest.initial_state.model_copy(
        update={"snapshot_checksum": f"corrupt-{uuid4().hex}"}
    )
    manifest_row.manifest_json = prepared_manifest.model_copy(
        update={"initial_state": corrupted_initial}
    ).model_dump(mode="json")
    await async_session.commit()

    with pytest.raises(CombatV2ConsistencyError):
        await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)


@pytest.mark.asyncio
async def test_simulation_persistence_fails_when_runtime_data_already_exists(async_session):
    initial = _initial_state(battle_uuid=f"battle-{uuid4().hex}")
    prepared_manifest = await _prepare_battle_package(async_session, initial)
    _, manifest_row, _, _ = await _battle_rows(async_session, initial.battle_uuid)
    manifest_row.manifest_json = prepared_manifest.model_copy(
        update={
            "event_count": 1,
            "checkpoint_ticks": [0],
        }
    ).model_dump(mode="json")
    await async_session.commit()

    with pytest.raises(CombatV2ConsistencyError):
        await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)


@pytest.mark.asyncio
async def test_simulation_persistence_zero_tick_checkpoint_policy(async_session):
    initial = _initial_state(
        battle_uuid=f"battle-{uuid4().hex}",
        participants=[
            _participant(
                team_id="a",
                slot_index=0,
                hero_id=301,
                user_id=401,
                attack_power=30,
                spawn_z_cm=-100,
                spawn_facing_deg=0,
            )
        ],
    )
    await _prepare_battle_package(async_session, initial)

    result = await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)
    _, _, _, checkpoints = await _battle_rows(async_session, initial.battle_uuid)

    assert result.simulation_result.total_ticks == 0
    assert len(checkpoints) == 1
    assert checkpoints[0].tick == 0
    assert checkpoints[0].seq_after == result.simulation_result.total_events
    assert checkpoints[0].metadata_json["checkpoint_kind"] == "final"
    assert checkpoints[0].metadata_json["collapsed_initial"] is True
    assert checkpoints[0].combatant_states_json == result.simulation_result.final_combatant_states


@pytest.mark.asyncio
async def test_simulation_persistence_is_deterministic_across_isolated_runs(async_session):
    initial = _initial_state(battle_uuid=f"battle-{uuid4().hex}")
    await _prepare_battle_package(async_session, initial)
    first = await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)
    _, _, first_events, first_checkpoints = await _battle_rows(async_session, initial.battle_uuid)

    first_payload = first.simulation_result.model_dump(mode="json")
    first_event_signature = _event_signature_from_rows(first_events)
    first_final_checkpoint = {
        "tick": int(first_checkpoints[-1].tick),
        "seq_after": int(first_checkpoints[-1].seq_after),
        "combatant_states_json": list(first_checkpoints[-1].combatant_states_json),
        "arena_state_json": dict(first_checkpoints[-1].arena_state_json),
        "metadata_json": dict(first_checkpoints[-1].metadata_json),
    }

    await _wipe_battle(async_session, initial.battle_uuid)
    await _prepare_battle_package(async_session, initial)
    second = await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)
    _, _, second_events, second_checkpoints = await _battle_rows(async_session, initial.battle_uuid)

    second_final_checkpoint = {
        "tick": int(second_checkpoints[-1].tick),
        "seq_after": int(second_checkpoints[-1].seq_after),
        "combatant_states_json": list(second_checkpoints[-1].combatant_states_json),
        "arena_state_json": dict(second_checkpoints[-1].arena_state_json),
        "metadata_json": dict(second_checkpoints[-1].metadata_json),
    }

    assert first_payload == second.simulation_result.model_dump(mode="json")
    assert first_event_signature == _event_signature_from_rows(second_events)
    assert first_final_checkpoint == second_final_checkpoint


@pytest.mark.asyncio
async def test_simulation_persistence_rejects_repeat_run_for_same_battle(async_session):
    initial = _initial_state(battle_uuid=f"battle-{uuid4().hex}")
    await _prepare_battle_package(async_session, initial)
    service = CombatV2SimulationPersistenceService(async_session)

    first = await service.run_and_persist(initial)
    _, _, events, checkpoints = await _battle_rows(async_session, initial.battle_uuid)

    with pytest.raises(CombatV2ConsistencyError):
        await service.run_and_persist(initial)

    _, _, after_events, after_checkpoints = await _battle_rows(async_session, initial.battle_uuid)
    assert len(after_events) == len(events) == first.simulation_result.total_events
    assert len(after_checkpoints) == len(checkpoints)


@pytest.mark.asyncio
async def test_simulation_persistence_nested_transaction_success_remains_usable(async_session):
    initial = _initial_state(battle_uuid=f"battle-{uuid4().hex}")
    suffix = uuid4().hex[:8]

    async with async_session.begin():
        await _prepare_battle_package(async_session, initial)
        result = await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial)
        async_session.add(
            User(
                username=f"cv2_phase2_nested_{suffix}",
                email=f"cv2_phase2_nested_{suffix}@example.com",
                balance=Decimal("500"),
                reserved=Decimal("0"),
            )
        )

    battle, _, events, checkpoints = await _battle_rows(async_session, initial.battle_uuid)
    persisted_user = (
        await async_session.execute(
            select(User).where(User.email == f"cv2_phase2_nested_{suffix}@example.com")
        )
    ).scalars().first()

    assert battle is not None
    assert battle.status == "completed"
    assert len(events) == result.simulation_result.total_events
    assert len(checkpoints) >= 1
    assert persisted_user is not None


@pytest.mark.asyncio
async def test_simulation_persistence_failure_rolls_back_and_session_remains_usable(async_session):
    initial_fail = _initial_state(battle_uuid=f"battle-{uuid4().hex}")
    initial_success = _initial_state(
        battle_uuid=f"battle-{uuid4().hex}",
        snapshot_checksum=f"checksum-{uuid4().hex}",
        seed_fingerprint=f"seed-{uuid4().hex}",
    )
    suffix = uuid4().hex[:8]

    async with async_session.begin():
        await _prepare_battle_package(async_session, initial_fail)
        with patch(
            "app.services.combat_v2.simulation_persistence.CombatV2PersistenceService.create_checkpoints",
            new=AsyncMock(side_effect=CombatV2PersistenceError("checkpoint write failed")),
        ):
            with pytest.raises(CombatV2PersistenceError):
                await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial_fail)

        async_session.add(
            User(
                username=f"cv2_phase2_fail_{suffix}",
                email=f"cv2_phase2_fail_{suffix}@example.com",
                balance=Decimal("700"),
                reserved=Decimal("0"),
            )
        )

    failed_battle, failed_manifest_row, failed_events, failed_checkpoints = await _battle_rows(
        async_session,
        initial_fail.battle_uuid,
    )
    persisted_user = (
        await async_session.execute(
            select(User).where(User.email == f"cv2_phase2_fail_{suffix}@example.com")
        )
    ).scalars().first()

    assert failed_battle is not None
    assert failed_battle.status == "prepared"
    assert failed_battle.total_events == 0
    assert failed_battle.total_ticks == 0
    assert failed_manifest_row is not None
    assert failed_manifest_row.manifest_json["summary"]["status"] == "prepared"
    assert failed_events == []
    assert failed_checkpoints == []
    assert persisted_user is not None

    await _prepare_battle_package(async_session, initial_success)
    success = await CombatV2SimulationPersistenceService(async_session).run_and_persist(initial_success)
    success_battle, _, success_events, success_checkpoints = await _battle_rows(
        async_session,
        initial_success.battle_uuid,
    )

    assert success_battle is not None
    assert success_battle.status == "completed"
    assert len(success_events) == success.simulation_result.total_events
    assert len(success_checkpoints) >= 1
