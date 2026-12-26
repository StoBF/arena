from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.balance_batch import (
    CombatV2BalanceMatchupCase,
    run_combat_v2_balance_batch,
)
from app.services.combat_v2.balance_telemetry import collect_balance_metrics
from app.services.combat_v2.runtime_models import (
    CombatantSnapshot,
    CompiledEffect,
    CompiledSkill,
)
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel


_DURATION_GATE_TAG = "duration_gate_1v1"


def _effect(
    *,
    effect_type: str,
    effect_target: str = "health",
    magnitude: float = 10.0,
    duration_ticks: int = 0,
    payload: dict[str, Any] | None = None,
) -> CompiledEffect:
    return CompiledEffect(
        effect_row_id=1,
        effect_type=effect_type,
        effect_target=effect_target,
        magnitude=magnitude,
        duration_ticks=duration_ticks,
        tick_interval_ticks=None,
        stack_policy="refresh",
        payload=dict(payload or {}),
    )


def _skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    effects: list[CompiledEffect],
    target_type: str = "SINGLE",
    target_team: str = "ENEMY",
    cast_type: str = "INSTANT",
    cast_time_ticks: int = 0,
    cooldown_ticks: int = 20,
    stamina_cost: int = 8,
    range_cm: int = 800,
    base_power: int = 0,
    metadata: dict[str, Any] | None = None,
    family: str = "combat",
    slot_index: int = 0,
) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=skill_code,
        name=skill_code.replace("_", " ").title(),
        family=family,
        slot_index=slot_index,
        source_type="balance_test",
        target_type=target_type,
        target_team=target_team,
        cast_type=cast_type,
        cast_time_ticks=cast_time_ticks,
        cooldown_ticks=cooldown_ticks,
        stamina_cost=stamina_cost,
        range_cm=range_cm,
        radius_cm=0,
        requires_vision=True,
        interruptible=True,
        redirectable=False,
        control_tier=None,
        base_power=base_power,
        effects=list(effects),
        metadata=dict(metadata or {}),
    )


def _fireball(skill_instance_id: int = 10) -> CompiledSkill:
    return _skill(
        skill_instance_id=skill_instance_id,
        skill_code="balance_fireball",
        effects=[_effect(effect_type="damage", magnitude=18)],
        cast_type="CAST",
        cast_time_ticks=2,
        cooldown_ticks=24,
        stamina_cost=10,
        range_cm=900,
        base_power=12,
        metadata={
            "uses_projectile": True,
            "projectile_speed_cm_per_tick": 150,
            "projectile_spawn_offset_cm": 25,
        },
    )


def _participant(
    *,
    team_id: str,
    slot_index: int,
    hero_id: int,
    user_id: int,
    role: str,
    max_hp: int,
    attack_power: int,
    defense_base: int = 0,
    stamina_base: int = 100,
    spawn_z_cm: int,
    move_speed_cm_per_tick: int = 100,
    basic_attack_range_cm: int = 100,
    basic_attack_interval_ticks: int = 10,
    skills: list[CompiledSkill] | None = None,
    order_stance: str | None = None,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=f"{team_id}-{role.lower()}-{slot_index}",
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,  # type: ignore[arg-type]
        slot_index=slot_index,
        display_name=f"{role.title()} {team_id.upper()}",
        primary_role=role,
        secondary_role=None,
        health_base=max_hp,
        stamina_base=stamina_base,
        defense_base=defense_base,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=5,
        willpower_base=5,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        starting_hp=max_hp,
        starting_stamina=stamina_base,
        accuracy=100,
        evasion=0,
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
        spawn_x_cm=0,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=0 if team_id == "a" else 180,
        order_stance=order_stance or ("control" if role == "CONTROLLER" else "attack"),
        order_primary_action="basic_attack",
        order_primary_target=None,
        order_fallback_rule=None,
        order_reactive_trigger=None,
        team_directive={},
        trust_by_ally_combatant_id={},
        tag_codes=[],
        passive_modifiers={},
        skills=list(skills or []),
    )


def _initial_state(
    *,
    case_name: str,
    iteration: int,
    participants: list[CombatantSnapshot],
) -> InitialBattleState:
    battle_uuid = f"balance-{case_name}-{iteration}"
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=None,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_balance_harness",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint=f"seed-{battle_uuid}",
        team_a_user_ids=[participant.user_id for participant in participants if participant.team_id == "a"],
        team_b_user_ids=[participant.user_id for participant in participants if participant.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _mirror_case(
    *,
    case_name: str,
    role: str,
    max_hp: int,
    attack_power: int,
    defense_base: int = 0,
    basic_attack_interval_ticks: int = 18,
) -> Callable[[int], InitialBattleState]:
    def build(iteration: int) -> InitialBattleState:
        return _initial_state(
            case_name=case_name,
            iteration=iteration,
            participants=[
                _participant(
                    team_id="a",
                    slot_index=0,
                    hero_id=101,
                    user_id=201,
                    role=role,
                    max_hp=max_hp,
                    attack_power=attack_power,
                    defense_base=defense_base,
                    spawn_z_cm=-300,
                    basic_attack_interval_ticks=basic_attack_interval_ticks,
                ),
                _participant(
                    team_id="b",
                    slot_index=0,
                    hero_id=102,
                    user_id=202,
                    role=role,
                    max_hp=max_hp,
                    attack_power=attack_power,
                    defense_base=defense_base,
                    spawn_z_cm=300,
                    basic_attack_interval_ticks=basic_attack_interval_ticks,
                ),
            ],
        )

    return build


def _role_vs_role_case(
    *,
    case_name: str,
    left_role: str,
    right_role: str,
    left_stats: dict[str, Any],
    right_stats: dict[str, Any],
) -> Callable[[int], InitialBattleState]:
    def build(iteration: int) -> InitialBattleState:
        return _initial_state(
            case_name=case_name,
            iteration=iteration,
            participants=[
                _participant(
                    team_id="a",
                    slot_index=0,
                    hero_id=301,
                    user_id=401,
                    role=left_role,
                    spawn_z_cm=-300,
                    **left_stats,
                ),
                _participant(
                    team_id="b",
                    slot_index=0,
                    hero_id=302,
                    user_id=402,
                    role=right_role,
                    spawn_z_cm=300,
                    **right_stats,
                ),
            ],
        )

    return build


def _balance_cases() -> list[CombatV2BalanceMatchupCase]:
    return [
        CombatV2BalanceMatchupCase(
            name="mirror_striker_basic",
            initial_state_factory=_mirror_case(
                case_name="mirror_striker_basic",
                role="STRIKER",
                max_hp=180,
                attack_power=6,
                basic_attack_interval_ticks=18,
            ),
            iterations=3,
            tags=("mirror_1v1", _DURATION_GATE_TAG),
        ),
        CombatV2BalanceMatchupCase(
            name="mirror_vanguard_basic",
            initial_state_factory=_mirror_case(
                case_name="mirror_vanguard_basic",
                role="VANGUARD",
                max_hp=240,
                attack_power=7,
                defense_base=5,
                basic_attack_interval_ticks=20,
            ),
            iterations=3,
            tags=("mirror_1v1", _DURATION_GATE_TAG),
        ),
        CombatV2BalanceMatchupCase(
            name="striker_vs_vanguard",
            initial_state_factory=_role_vs_role_case(
                case_name="striker_vs_vanguard",
                left_role="STRIKER",
                right_role="VANGUARD",
                left_stats={"max_hp": 180, "attack_power": 7, "defense_base": 1, "basic_attack_interval_ticks": 18},
                right_stats={"max_hp": 240, "attack_power": 6, "defense_base": 7, "basic_attack_interval_ticks": 20},
            ),
            iterations=2,
            tags=("role_vs_role",),
        ),
        CombatV2BalanceMatchupCase(
            name="controller_projectile_vs_striker",
            initial_state_factory=_role_vs_role_case(
                case_name="controller_projectile_vs_striker",
                left_role="CONTROLLER",
                right_role="STRIKER",
                left_stats={
                    "max_hp": 170,
                    "attack_power": 5,
                    "defense_base": 2,
                    "basic_attack_interval_ticks": 19,
                    "skills": [_fireball(20)],
                    "order_stance": "control",
                },
                right_stats={"max_hp": 180, "attack_power": 6, "defense_base": 1, "basic_attack_interval_ticks": 18},
            ),
            iterations=2,
            tags=("role_vs_role", "projectile"),
        ),
        CombatV2BalanceMatchupCase(
            name="vanguard_vs_controller_projectile",
            initial_state_factory=_role_vs_role_case(
                case_name="vanguard_vs_controller_projectile",
                left_role="VANGUARD",
                right_role="CONTROLLER",
                left_stats={"max_hp": 250, "attack_power": 6, "defense_base": 7, "basic_attack_interval_ticks": 20},
                right_stats={
                    "max_hp": 170,
                    "attack_power": 5,
                    "defense_base": 2,
                    "basic_attack_interval_ticks": 19,
                    "skills": [_fireball(30)],
                    "order_stance": "control",
                },
            ),
            iterations=2,
            tags=("role_vs_role", "projectile"),
        ),
    ]


def test_combat_v2_balance_telemetry_serializes_required_metrics() -> None:
    initial_state = _role_vs_role_case(
        case_name="telemetry_projectile_smoke",
        left_role="CONTROLLER",
        right_role="STRIKER",
        left_stats={
            "max_hp": 170,
            "attack_power": 5,
            "defense_base": 2,
            "basic_attack_interval_ticks": 19,
            "skills": [_fireball(100)],
            "order_stance": "control",
        },
            right_stats={"max_hp": 180, "attack_power": 6, "defense_base": 1, "basic_attack_interval_ticks": 18},
        )(0)
    initial_state = initial_state.model_copy(
        update={
            "participants": [
                initial_state.participants[0].model_copy(update={"spawn_x_cm": -300, "spawn_z_cm": 400}),
                initial_state.participants[1].model_copy(update={"spawn_x_cm": 300, "spawn_z_cm": 400}),
            ]
        }
    )
    simulation_result = CombatV2SimulationKernel(max_ticks=600).run_battle(initial_state)

    metrics = collect_balance_metrics(
        initial_state=initial_state,
        simulation_result=simulation_result,
    )
    serialized = metrics.to_dict()

    assert serialized["total_duration_seconds"] > 0
    assert serialized["time_to_first_contact"] is not None
    assert serialized["successful_hits_to_kill"] > 0
    assert serialized["miss_rate"] >= 0.0
    assert serialized["dodge_rate"] >= 0.0
    assert serialized["projectile_travel_ms"] is not None
    assert serialized["retreat_events_count"] == 0
    assert json.loads(metrics.to_json()) == serialized


def test_combat_v2_balance_batch_prints_aggregates_and_enforces_1v1_duration_gate() -> None:
    batch_result = run_combat_v2_balance_batch(_balance_cases())
    batch_summary = batch_result.to_dict()

    print(json.dumps(batch_summary, indent=2, sort_keys=True))

    gate_summary = batch_summary["tags"][_DURATION_GATE_TAG]
    median_duration = gate_summary["metrics"]["total_duration_seconds"]["median"]
    assert median_duration is not None
    assert 45.0 <= float(median_duration) <= 90.0
    assert batch_summary["tags"]["projectile"]["metrics"]["projectile_travel_ms"]["count"] > 0
    assert batch_summary["tags"]["role_vs_role"]["sample_count"] >= 6
