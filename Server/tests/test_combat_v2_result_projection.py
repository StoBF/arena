"""Combat V2 result projection compatibility tests."""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.schemas.combat_v2_replay import BattleSummary, InitialBattleState, ReplayManifest
from app.services.combat_v2.persistence_service import CombatV2PersistenceService
from app.services.combat_v2.result_projection import (
    ProjectedCombatV2BattleResult,
    project_battle_log,
    project_completed_battle_result,
    project_rounds_done,
    project_tactical_markers,
)
from app.services.combat_v2.runtime_models import (
    CombatantSnapshot,
    CompiledEffect,
    CompiledSkill,
)
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.simulation_persistence import (
    CombatV2SimulationPersistenceService,
)


def _effect(
    *,
    effect_row_id: int,
    effect_type: str,
    effect_target: str = "health",
    magnitude: float = 0.0,
    duration_ticks: int = 0,
    tick_interval_ticks: int | None = None,
    stack_policy: str = "refresh",
    payload: dict | None = None,
) -> CompiledEffect:
    return CompiledEffect(
        effect_row_id=effect_row_id,
        effect_type=effect_type,
        effect_target=effect_target,
        magnitude=magnitude,
        duration_ticks=duration_ticks,
        tick_interval_ticks=tick_interval_ticks,
        stack_policy=stack_policy,
        payload=payload or {},
    )


def _skill(
    *,
    skill_instance_id: int,
    skill_code: str,
    effects: list[CompiledEffect],
    target_team: str = "ENEMY",
    target_type: str = "SINGLE",
    cast_time_ticks: int = 0,
    cooldown_ticks: int = 0,
    stamina_cost: int = 0,
    range_cm: int = 500,
    base_power: int = 0,
    slot_index: int = 0,
) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=skill_code,
        name=skill_code,
        family="combat",
        slot_index=slot_index,
        source_type="hero_skill",
        target_type=target_type,
        target_team=target_team,
        cast_type="CAST" if cast_time_ticks > 0 else "INSTANT",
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
        metadata={},
    )


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    slot_index: int,
    hero_id: int,
    user_id: int,
    skills: list[CompiledSkill],
    spawn_x_cm: int = 0,
    spawn_z_cm: int = 0,
    attack_power: int = 5,
    move_speed_cm_per_tick: int = 100,
    basic_attack_range_cm: int = 100,
    max_hp: int = 60,
    stamina_base: int = 50,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,
        slot_index=slot_index,
        display_name=combatant_id,
        primary_role="STRIKER",
        secondary_role=None,
        health_base=max_hp,
        stamina_base=stamina_base,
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
        move_speed_cm_per_tick=move_speed_cm_per_tick,
        basic_attack_range_cm=basic_attack_range_cm,
        basic_attack_interval_ticks=1,
        preferred_range_cm=basic_attack_range_cm,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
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
        skills=list(skills),
    )


def _rich_initial_state(*, battle_uuid: str) -> InitialBattleState:
    battle_cry = _skill(
        skill_instance_id=1,
        skill_code="battle_cry",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="buff",
                effect_target="attack_power",
                magnitude=5,
                duration_ticks=4,
            )
        ],
        target_team="ALLY",
        target_type="SELF",
        cooldown_ticks=2,
        stamina_cost=3,
        range_cm=0,
        slot_index=0,
    )
    arc_bolt = _skill(
        skill_instance_id=2,
        skill_code="arc_bolt",
        effects=[_effect(effect_row_id=2, effect_type="damage", magnitude=4)],
        cooldown_ticks=99,
        range_cm=500,
        base_power=4,
        slot_index=1,
    )
    renew = _skill(
        skill_instance_id=3,
        skill_code="renew",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="heal",
                magnitude=3,
                duration_ticks=4,
                tick_interval_ticks=1,
            )
        ],
        target_team="ALLY",
        target_type="SELF",
        cooldown_ticks=2,
        stamina_cost=3,
        range_cm=0,
        slot_index=0,
    )
    stun_blast = _skill(
        skill_instance_id=4,
        skill_code="stun_blast",
        effects=[_effect(effect_row_id=1, effect_type="stun", duration_ticks=4)],
        cooldown_ticks=2,
        stamina_cost=3,
        range_cm=300,
        slot_index=0,
    )
    charged_bolt = _skill(
        skill_instance_id=5,
        skill_code="charged_bolt",
        effects=[_effect(effect_row_id=1, effect_type="damage", magnitude=7)],
        cast_time_ticks=1,
        cooldown_ticks=99,
        stamina_cost=7,
        range_cm=300,
        base_power=7,
        slot_index=0,
    )
    poison = _skill(
        skill_instance_id=6,
        skill_code="poison",
        effects=[
            _effect(
                effect_row_id=1,
                effect_type="damage",
                magnitude=2,
                duration_ticks=4,
                tick_interval_ticks=1,
            )
        ],
        cooldown_ticks=2,
        stamina_cost=3,
        range_cm=500,
        slot_index=0,
    )

    participants = [
        _participant(
            combatant_id="a0",
            team_id="a",
            slot_index=0,
            hero_id=101,
            user_id=201,
            skills=[battle_cry, arc_bolt],
            spawn_x_cm=0,
            spawn_z_cm=0,
            attack_power=6,
            move_speed_cm_per_tick=0,
            basic_attack_range_cm=0,
            max_hp=40,
            stamina_base=6,
        ).model_copy(update={"accuracy": 1000}),
        _participant(
            combatant_id="a1",
            team_id="a",
            slot_index=1,
            hero_id=102,
            user_id=202,
            skills=[renew],
            spawn_x_cm=0,
            spawn_z_cm=40,
            attack_power=0,
            move_speed_cm_per_tick=0,
            basic_attack_range_cm=0,
            max_hp=20,
            stamina_base=6,
        ),
        _participant(
            combatant_id="a2",
            team_id="a",
            slot_index=2,
            hero_id=103,
            user_id=203,
            skills=[stun_blast],
            spawn_x_cm=0,
            spawn_z_cm=0,
            attack_power=0,
            move_speed_cm_per_tick=100,
            basic_attack_range_cm=0,
            max_hp=30,
            stamina_base=6,
        ),
        _participant(
            combatant_id="b0",
            team_id="b",
            slot_index=0,
            hero_id=104,
            user_id=204,
            skills=[charged_bolt],
            spawn_x_cm=0,
            spawn_z_cm=200,
            attack_power=0,
            move_speed_cm_per_tick=0,
            basic_attack_range_cm=0,
            max_hp=30,
            stamina_base=50,
        ).model_copy(update={"initiative": 100, "accuracy": 1000}),
        _participant(
            combatant_id="b2",
            team_id="b",
            slot_index=2,
            hero_id=106,
            user_id=206,
            skills=[poison],
            spawn_x_cm=200,
            spawn_z_cm=60,
            attack_power=0,
            move_speed_cm_per_tick=0,
            basic_attack_range_cm=0,
            max_hp=25,
            stamina_base=6,
        ),
    ]

    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="skirmish",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_phase4b",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint="combat-v2-result-projection-rich",
        team_a_user_ids=[201, 202, 203],
        team_b_user_ids=[204, 206],
        team_directives={"a": {}, "b": {}},
        participants=participants,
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


def _projection_metadata() -> tuple[dict[int, str], dict[int, str], dict[str, dict], dict[str, int]]:
    hero_names = {
        101: "Alpha",
        102: "Medic",
        103: "Controller",
        104: "Caster",
        106: "Poisoner",
    }
    hero_team = {
        101: "a",
        102: "a",
        103: "a",
        104: "b",
        106: "b",
    }
    team_directives = {
        "a": {"priority_target": "104"},
        "b": {"priority_target": "103"},
    }
    planning_governance = {
        "team_a_captain_user_id": 201,
        "team_b_captain_user_id": 204,
        "team_a_plan_version": 3,
        "team_b_plan_version": 2,
    }
    return hero_names, hero_team, team_directives, planning_governance


def _projected(initial_state: InitialBattleState, simulation_result) -> ProjectedCombatV2BattleResult:
    hero_names, hero_team, team_directives, planning_governance = _projection_metadata()
    return project_completed_battle_result(
        initial_state=initial_state,
        completed_result=simulation_result,
        hero_names=hero_names,
        hero_team=hero_team,
        team_directives=team_directives,
        planning_governance=planning_governance,
    )


def test_project_completed_battle_result_returns_deterministic_winner_and_metadata():
    initial_state = _rich_initial_state(battle_uuid=str(uuid4()))
    simulation_result = CombatV2SimulationKernel(max_ticks=8).run_battle(initial_state)

    projected = _projected(initial_state, simulation_result)

    assert projected.winner_team == "a"
    assert projected.rounds_done == simulation_result.total_ticks == 8
    assert projected.total_ticks == simulation_result.total_ticks
    assert projected.total_events == simulation_result.total_events
    assert projected.team_directive_a == {"priority_target": "104"}
    assert projected.team_directive_b == {"priority_target": "103"}
    assert projected.planning_governance == {
        "team_a_captain_user_id": 201,
        "team_b_captain_user_id": 204,
        "team_a_plan_version": 3,
        "team_b_plan_version": 2,
    }
    assert projected.hero_names[101] == "Alpha"
    assert projected.hero_team[104] == "b"
    assert projected.tactical_markers == []


def test_projected_battle_log_is_stable_and_compatible_for_rich_event_types():
    # Fixed identity keeps probabilistic hit/crit resolution deterministic;
    # this test asserts exact projection prose, not UUID generation.
    initial_state = _rich_initial_state(battle_uuid="projection-rich-events")
    simulation_result = CombatV2SimulationKernel(max_ticks=8).run_battle(initial_state)
    hero_names, hero_team, _, _ = _projection_metadata()

    battle_log = project_battle_log(
        initial_state=initial_state,
        completed_result=simulation_result,
        hero_names=hero_names,
        hero_team=hero_team,
    )

    assert [entry["seq"] for entry in battle_log] == list(range(len(battle_log)))
    assert [entry["tick"] for entry in battle_log] == sorted(entry["tick"] for entry in battle_log)
    assert all(
        {"seq", "tick", "event", "actor", "target", "amount", "note"}.issubset(entry.keys())
        for entry in battle_log
    )

    projected_event_names = {entry["event"] for entry in battle_log}
    assert {
        "skill_cast_start",
        "skill_cast_commit",
        "skill_cast_end",
        "skill_interrupted",
        "stamina_spent",
        "cooldown_started",
        "buff_applied",
        "buff_refreshed",
        "buff_expired",
        "debuff_applied",
        "debuff_refreshed",
        "debuff_expired",
        "control_applied",
        "control_refreshed",
        "control_expired",
        "damage",
        "heal",
    }.issubset(projected_event_names)

    projected_notes = {entry["note"] for entry in battle_log}
    assert "Alpha started arc_bolt." in projected_notes
    assert "Alpha started battle_cry." in projected_notes
    assert "Alpha gained attack_power from battle_cry." in projected_notes
    assert "Medic suffered damage from poison." in projected_notes
    assert "Poisoner dealt 2 periodic damage to Medic." in projected_notes
    assert "Alpha dealt 4 damage to Caster with arc_bolt." in projected_notes
    assert "Caster was stunned by stun_blast." in projected_notes
    assert "Caster was interrupted during charged_bolt by stun." in projected_notes
    assert "Medic healed Medic for 2 from renew." in projected_notes

    periodic_damage_entries = [
        entry
        for entry in battle_log
        if entry["event"] == "damage" and entry["source_kind"] == "periodic"
    ]
    periodic_heal_entries = [
        entry
        for entry in battle_log
        if entry["event"] == "heal" and entry["source_kind"] == "periodic"
    ]
    assert periodic_damage_entries
    assert periodic_heal_entries
    assert all(entry["source_skill_code"] == "poison" for entry in periodic_damage_entries)
    assert all(entry["effect_instance_id"] == "b2:a1:6:1:damage:periodic" for entry in periodic_damage_entries)
    assert all(entry["source_skill_code"] == "renew" for entry in periodic_heal_entries)
    assert all(entry["effect_instance_id"] == "a1:a1:3:1:heal:periodic" for entry in periodic_heal_entries)


def test_projected_outputs_are_deterministic_across_repeated_runs():
    initial_state = _rich_initial_state(battle_uuid="battle-deterministic")

    first_result = CombatV2SimulationKernel(max_ticks=8).run_battle(initial_state)
    second_result = CombatV2SimulationKernel(max_ticks=8).run_battle(initial_state)

    first_projection = _projected(initial_state, first_result)
    second_projection = _projected(initial_state, second_result)

    assert first_projection == second_projection
    assert project_rounds_done(
        initial_state=initial_state,
        completed_result=first_result,
    ) == project_rounds_done(
        initial_state=initial_state,
        completed_result=second_result,
    )
    assert project_tactical_markers(
        initial_state=initial_state,
        completed_result=first_result,
        hero_names=_projection_metadata()[0],
        hero_team=_projection_metadata()[1],
    ) == []


@pytest.mark.asyncio
async def test_project_completed_battle_result_accepts_completed_persistence_result(async_session):
    initial_state = _rich_initial_state(battle_uuid=str(uuid4()))
    await CombatV2PersistenceService(async_session).create_prepared_battle_package(
        initial_state=initial_state,
        manifest=_prepared_manifest(initial_state),
    )

    completed_result = await CombatV2SimulationPersistenceService(async_session).run_and_persist(
        initial_state,
        max_ticks=8,
    )

    projected_from_completed = _projected(initial_state, completed_result)
    projected_from_simulation = _projected(initial_state, completed_result.simulation_result)

    assert projected_from_completed == projected_from_simulation
    assert projected_from_completed.winner_team == str(completed_result.simulation_result.winner_team)
    assert projected_from_completed.battle_log == project_battle_log(
        initial_state=initial_state,
        completed_result=completed_result,
        hero_names=_projection_metadata()[0],
        hero_team=_projection_metadata()[1],
    )
