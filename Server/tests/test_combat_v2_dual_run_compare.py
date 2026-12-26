from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4
from unittest.mock import AsyncMock, patch

import pytest

from app.core.config import settings
from app.schemas.combat_v2_replay import BattleSummary, InitialBattleState, ReplayManifest
from app.services.combat_v2.dual_run_compare import CombatV2DualRunCompareService
from app.services.combat_v2.persistence_service import CombatV2PersistenceService
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_kernel import SimulationResult


def _room_id() -> int:
    return 40000 + (int(uuid4().hex[:6], 16) % 500000)


def _participant(
    *,
    team_id: str,
    slot_index: int,
    hero_id: int,
    user_id: int,
    attack_power: int,
    max_hp: int = 60,
    spawn_x_cm: int = 0,
    spawn_z_cm: int = 0,
    spawn_facing_deg: int = 0,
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
        defense_base=5,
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
        move_speed_cm_per_tick=200,
        basic_attack_range_cm=100,
        basic_attack_interval_ticks=1,
        preferred_range_cm=100,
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
    room_id: int,
    battle_uuid: str,
) -> InitialBattleState:
    roster = [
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
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=room_id,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase4b",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint=f"seed-{battle_uuid}",
        team_a_user_ids=[201],
        team_b_user_ids=[202],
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


async def _prepare_battle_package(async_session, initial_state: InitialBattleState) -> None:
    await CombatV2PersistenceService(async_session).create_prepared_battle_package(
        initial_state=initial_state,
        manifest=_prepared_manifest(initial_state),
    )


def _simulation_result(
    *,
    battle_uuid: str,
    winner_team: str,
    total_ticks: int,
    total_events: int,
) -> SimulationResult:
    return SimulationResult(
        battle_uuid=battle_uuid,
        winner_team=winner_team,
        end_reason="team_wipe",
        total_ticks=total_ticks,
        total_events=total_events,
        phase="ENDED",
        ordered_combatant_ids=[],
        surviving_combatant_ids={"a": [], "b": []},
        final_combatant_states=[],
        events=[],
    )


@pytest.mark.asyncio
async def test_dual_run_compare_service_uses_kernel_when_completed_persistence_disabled(
    async_session,
    monkeypatch,
):
    room_id = _room_id()
    initial_state = _initial_state(
        room_id=room_id,
        battle_uuid=str(uuid4()),
    )
    await _prepare_battle_package(async_session, initial_state)
    monkeypatch.setattr(settings, "COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED", False)

    shadow_result = _simulation_result(
        battle_uuid=initial_state.battle_uuid,
        winner_team="a",
        total_ticks=7,
        total_events=11,
    )
    with patch(
        "app.services.combat_v2.dual_run_compare.CombatV2SimulationKernel.run_battle",
        return_value=shadow_result,
    ) as kernel_run:
        with patch(
            "app.services.combat_v2.dual_run_compare.CombatV2SimulationPersistenceService.run_and_persist",
            new=AsyncMock(side_effect=AssertionError("completed persistence should not run")),
        ):
            result = await CombatV2DualRunCompareService(async_session).run_for_room(
                room_id=room_id,
                legacy_winner_team="a",
                legacy_battle_log_length=4,
            )

    kernel_run.assert_called_once()
    assert result.room_id == room_id
    assert result.battle_uuid == initial_state.battle_uuid
    assert result.attempted is True
    assert result.persisted_completed is False
    assert result.compare_match is True
    assert result.mismatch_fields == []
    assert result.combat_v2_winner_team == "a"
    assert result.combat_v2_total_ticks == 7
    assert result.combat_v2_total_events == 11
    assert result.legacy_battle_log_length == 4
    assert result.error is None


@pytest.mark.asyncio
async def test_dual_run_compare_service_uses_persistence_when_enabled(
    async_session,
    monkeypatch,
):
    room_id = _room_id()
    initial_state = _initial_state(
        room_id=room_id,
        battle_uuid=str(uuid4()),
    )
    await _prepare_battle_package(async_session, initial_state)
    monkeypatch.setattr(settings, "COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED", True)

    shadow_result = _simulation_result(
        battle_uuid=initial_state.battle_uuid,
        winner_team="b",
        total_ticks=5,
        total_events=9,
    )
    persisted_run = AsyncMock(
        return_value=SimpleNamespace(
            simulation_result=shadow_result,
        )
    )
    with patch(
        "app.services.combat_v2.dual_run_compare.CombatV2SimulationKernel.run_battle",
        side_effect=AssertionError("kernel path should not run when persistence is enabled"),
    ):
        with patch(
            "app.services.combat_v2.dual_run_compare.CombatV2SimulationPersistenceService.run_and_persist",
            new=persisted_run,
        ):
            result = await CombatV2DualRunCompareService(async_session).run_for_room(
                room_id=room_id,
                legacy_winner_team="a",
                legacy_battle_log_length=2,
            )

    persisted_run.assert_awaited_once()
    assert result.room_id == room_id
    assert result.battle_uuid == initial_state.battle_uuid
    assert result.attempted is True
    assert result.persisted_completed is True
    assert result.compare_match is False
    assert result.mismatch_fields == ["winner_team"]
    assert result.combat_v2_winner_team == "b"
    assert result.combat_v2_total_ticks == 5
    assert result.combat_v2_total_events == 9
    assert result.error is None


@pytest.mark.asyncio
async def test_dual_run_compare_service_returns_missing_manifest_error(
    async_session,
    monkeypatch,
):
    monkeypatch.setattr(settings, "COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED", False)
    room_id = _room_id()

    result = await CombatV2DualRunCompareService(async_session).run_for_room(
        room_id=room_id,
        legacy_winner_team="a",
        legacy_battle_log_length=1,
    )

    assert result.room_id == room_id
    assert result.battle_uuid is None
    assert result.attempted is False
    assert result.persisted_completed is False
    assert result.compare_match is None
    assert result.error == "prepared_manifest_missing"
