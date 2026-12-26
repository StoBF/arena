"""Arena V2 Phase 5 stat-driven pacing tests."""

from __future__ import annotations

import math
from collections.abc import Iterable
from typing import Any

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.runtime_models import CombatantSnapshot, CompiledEffect, CompiledSkill
from app.services.combat_v2.simulation_kernel import (
    DEFAULT_FIVE_V_FIVE_MAX_TICKS,
    DEFAULT_ONE_V_ONE_MAX_TICKS,
    default_max_ticks_for_initial_state,
    run_battle,
)
from app.services.combat_v2.stat_formulas import (
    compute_basic_attack_interval_ticks,
    compute_damage_after_defense,
    compute_hit_chance,
    compute_move_speed_cm_per_tick,
    compute_projectile_speed_cm_per_tick,
)


def _effect(*, magnitude: float = 10.0) -> CompiledEffect:
    return CompiledEffect(
        effect_row_id=1,
        effect_type="damage",
        effect_target="health",
        magnitude=magnitude,
        duration_ticks=0,
        tick_interval_ticks=None,
        stack_policy="refresh",
        payload={},
    )


def _skill(
    *,
    skill_instance_id: int,
    base_power: int,
    metadata: dict[str, Any] | None = None,
    cast_time_ticks: int = 0,
) -> CompiledSkill:
    return CompiledSkill(
        skill_instance_id=skill_instance_id,
        catalog_skill_id=1000 + skill_instance_id,
        skill_code=f"phase5_{skill_instance_id}",
        name=f"Phase5 {skill_instance_id}",
        family="combat",
        slot_index=0,
        source_type="phase5_test",
        target_type="SINGLE",
        target_team="ENEMY",
        cast_type="CAST" if cast_time_ticks > 0 else "INSTANT",
        cast_time_ticks=cast_time_ticks,
        cooldown_ticks=99,
        stamina_cost=1,
        range_cm=9000,
        radius_cm=0,
        requires_vision=True,
        interruptible=True,
        redirectable=False,
        control_tier=None,
        base_power=base_power,
        effects=[_effect(magnitude=float(base_power))],
        metadata=dict(metadata or {}),
    )


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    spawn_x_cm: int = 0,
    spawn_z_cm: int = 0,
    max_hp: int = 300,
    attack_power: int = 10,
    defense_base: int = 20,
    armor_efficiency: float = 0.0,
    accuracy: int = 80,
    evasion: int = 20,
    speed_base: int = 10,
    agility_base: int = 10,
    willpower_base: int = 10,
    basic_attack_range_cm: int = 9000,
    basic_attack_interval_ticks: int | None = None,
    move_speed_cm_per_tick: int | None = None,
    skills: list[CompiledSkill] | None = None,
) -> CombatantSnapshot:
    interval = basic_attack_interval_ticks
    if interval is None:
        interval = compute_basic_attack_interval_ticks(
            primary_role="STRIKER",
            speed_total=speed_base,
            agility_total=agility_base,
        )
    move_speed = move_speed_cm_per_tick
    if move_speed is None:
        move_speed = compute_move_speed_cm_per_tick(speed_total=speed_base, agility_total=agility_base)
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,  # type: ignore[arg-type]
        slot_index=0,
        display_name=combatant_id,
        primary_role="STRIKER",
        secondary_role=None,
        health_base=max_hp,
        stamina_base=120,
        defense_base=defense_base,
        vision_base=20,
        speed_base=speed_base,
        agility_base=agility_base,
        luck_base=5,
        willpower_base=willpower_base,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        starting_hp=max_hp,
        starting_stamina=120,
        accuracy=accuracy,
        evasion=evasion,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=armor_efficiency,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=move_speed,
        basic_attack_range_cm=basic_attack_range_cm,
        basic_attack_interval_ticks=interval,
        preferred_range_cm=basic_attack_range_cm,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=90 if team_id == "a" else 270,
        order_stance="attack",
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


def _initial_state(*, participants: list[CombatantSnapshot], battle_uuid: str) -> InitialBattleState:
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_arena_v2_phase5",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint=f"seed-{battle_uuid}",
        team_a_user_ids=[p.user_id for p in participants if p.team_id == "a"],
        team_b_user_ids=[p.user_id for p in participants if p.team_id == "b"],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
    )


def _events_of_type(
    events: Iterable[BattleEvent],
    event_type: CombatV2EventType,
    *,
    actor_id: str | None = None,
) -> list[BattleEvent]:
    return [
        event
        for event in events
        if event.event_type == event_type and (actor_id is None or event.actor_combatant_id == actor_id)
    ]


def _last_battle_ended_payload(result) -> dict[str, Any]:
    ended = _events_of_type(result.events, CombatV2EventType.BATTLE_ENDED)
    assert ended
    return dict(ended[-1].payload)


def test_fast_hero_has_higher_move_speed_than_slow_hero() -> None:
    slow = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, speed_base=5, agility_base=5)
    fast = slow.model_copy(update={"speed_base": 35, "agility_base": 35})

    assert compute_move_speed_cm_per_tick(fast) > compute_move_speed_cm_per_tick(slow)


def test_agile_hero_has_shorter_attack_interval_within_caps() -> None:
    slow = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, speed_base=5, agility_base=5)
    agile = slow.model_copy(update={"speed_base": 60, "agility_base": 60})

    slow_interval = compute_basic_attack_interval_ticks(slow)
    agile_interval = compute_basic_attack_interval_ticks(agile)

    assert 6 <= agile_interval < slow_interval <= 22


def test_agile_hero_emits_more_attacks_over_fixed_ticks() -> None:
    target = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        spawn_x_cm=900,
        spawn_z_cm=100,
        max_hp=2000,
        attack_power=1,
        basic_attack_interval_ticks=99,
    )
    agile = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        spawn_x_cm=900,
        spawn_z_cm=-100,
        max_hp=2000,
        attack_power=1,
        speed_base=55,
        agility_base=55,
    ).model_copy(
        update={
            "primary_role": "VANGUARD",
            "preferred_range_cm": 180,
            "basic_attack_range_cm": 220,
        }
    )
    slow = agile.model_copy(
        update={
            "speed_base": 5,
            "agility_base": 5,
            "primary_role": "VANGUARD",
            "preferred_range_cm": 180,
            "basic_attack_range_cm": 220,
            "basic_attack_interval_ticks": compute_basic_attack_interval_ticks(
                primary_role="VANGUARD",
                speed_total=5,
                agility_total=5,
            ),
        }
    )

    agile_result = run_battle(_initial_state(participants=[agile, target], battle_uuid="phase5-agile-attacks"), max_ticks=90)
    slow_result = run_battle(_initial_state(participants=[slow, target], battle_uuid="phase5-slow-attacks"), max_ticks=90)

    agile_attacks = len(_events_of_type(agile_result.events, CombatV2EventType.ATTACK, actor_id="a0"))
    slow_attacks = len(_events_of_type(slow_result.events, CombatV2EventType.ATTACK, actor_id="a0"))
    assert agile_attacks > slow_attacks


def test_high_evasion_target_receives_miss_or_dodge_under_deterministic_rng() -> None:
    attacker = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        spawn_x_cm=900,
        spawn_z_cm=-100,
        accuracy=5,
    ).model_copy(
        update={"primary_role": "VANGUARD", "preferred_range_cm": 180, "basic_attack_range_cm": 220}
    )
    defender = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        spawn_x_cm=900,
        spawn_z_cm=100,
        evasion=170,
        max_hp=1000,
        attack_power=1,
    )
    result = run_battle(_initial_state(participants=[attacker, defender], battle_uuid="phase5-evasion-event"), max_ticks=40)

    avoids = _events_of_type(result.events, CombatV2EventType.MISS, actor_id="a0")
    avoids += _events_of_type(result.events, CombatV2EventType.DODGE, actor_id="a0")
    assert avoids


def test_low_accuracy_attacker_misses_more_than_high_accuracy_attacker() -> None:
    low_avoids = 0
    high_avoids = 0
    for index in range(40):
        defender = _participant(
            combatant_id="b0",
            team_id="b",
            hero_id=20 + index,
            user_id=120 + index,
            spawn_x_cm=900,
            spawn_z_cm=60,
            evasion=90,
            max_hp=1000,
            attack_power=1,
        )
        low = _participant(
            combatant_id="a0",
            team_id="a",
            hero_id=10 + index,
            user_id=110 + index,
            spawn_x_cm=900,
            spawn_z_cm=-60,
            accuracy=20,
            attack_power=1,
        ).model_copy(
            update={"primary_role": "VANGUARD", "preferred_range_cm": 180, "basic_attack_range_cm": 220}
        )
        high = low.model_copy(update={"accuracy": 160})
        low_result = run_battle(_initial_state(participants=[low, defender], battle_uuid=f"phase5-low-acc-{index}"), max_ticks=6)
        high_result = run_battle(_initial_state(participants=[high, defender], battle_uuid=f"phase5-high-acc-{index}"), max_ticks=6)
        low_avoids += len(_events_of_type(low_result.events, CombatV2EventType.MISS, actor_id="a0"))
        low_avoids += len(_events_of_type(low_result.events, CombatV2EventType.DODGE, actor_id="a0"))
        high_avoids += len(_events_of_type(high_result.events, CombatV2EventType.MISS, actor_id="a0"))
        high_avoids += len(_events_of_type(high_result.events, CombatV2EventType.DODGE, actor_id="a0"))

    assert low_avoids > high_avoids


def test_high_defense_target_takes_less_damage_than_low_defense_target() -> None:
    attacker = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, attack_power=50)
    low_def = _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, defense_base=0, armor_efficiency=0.0)
    high_def = low_def.model_copy(update={"defense_base": 80, "armor_efficiency": 0.25})

    assert compute_damage_after_defense(50, attacker, high_def) < compute_damage_after_defense(50, attacker, low_def)


def test_projectile_speed_formula_reduces_travel_ticks_when_stat_scaling_enabled() -> None:
    low = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, agility_base=5, willpower_base=5)
    high = low.model_copy(update={"agility_base": 70, "willpower_base": 70})
    metadata = {"projectile_speed_stat_scaling": True}
    distance_cm = 1200

    low_speed = compute_projectile_speed_cm_per_tick(100, low, metadata)
    high_speed = compute_projectile_speed_cm_per_tick(100, high, metadata)

    assert high_speed > low_speed
    assert math.ceil(distance_cm / high_speed) < math.ceil(distance_cm / low_speed)


def test_repeated_runs_produce_identical_event_streams() -> None:
    participants = [
        _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_z_cm=-100),
        _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_z_cm=100),
    ]
    initial = _initial_state(participants=participants, battle_uuid="phase5-repeatable")

    first = run_battle(initial, max_ticks=80)
    second = run_battle(initial, max_ticks=80)

    assert [event.model_dump(mode="json") for event in first.events] == [
        event.model_dump(mode="json") for event in second.events
    ]


def test_representative_one_v_one_duration_is_not_absurdly_short() -> None:
    participants = [
        _participant(
            combatant_id="a0",
            team_id="a",
            hero_id=1,
            user_id=1,
            spawn_x_cm=-300,
            spawn_z_cm=400,
            max_hp=320,
            attack_power=12,
            defense_base=30,
            accuracy=90,
            evasion=30,
        ).model_copy(update={"primary_role": "VANGUARD", "preferred_range_cm": 180, "basic_attack_range_cm": 220}),
        _participant(
            combatant_id="b0",
            team_id="b",
            hero_id=2,
            user_id=2,
            spawn_x_cm=300,
            spawn_z_cm=400,
            max_hp=320,
            attack_power=12,
            defense_base=30,
            accuracy=90,
            evasion=30,
        ).model_copy(update={"primary_role": "VANGUARD", "preferred_range_cm": 180, "basic_attack_range_cm": 220}),
    ]

    result = run_battle(_initial_state(participants=participants, battle_uuid="phase5-duration"), max_ticks=900)

    assert result.total_ticks >= 250
    assert result.total_ticks < 900
    assert result.end_reason != "max_ticks"


def test_hit_chance_formula_clamps_and_is_deterministic() -> None:
    attacker = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, accuracy=120)
    target = _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, evasion=20)

    assert compute_hit_chance(attacker, target) == compute_hit_chance(attacker, target)
    assert compute_hit_chance(attacker.model_copy(update={"accuracy": 1000}), target) == 0.95
    assert compute_hit_chance(attacker.model_copy(update={"accuracy": 0}), target.model_copy(update={"evasion": 1000})) == 0.1


def test_default_one_v_one_max_ticks_policy_is_not_300() -> None:
    assert DEFAULT_ONE_V_ONE_MAX_TICKS >= 1200


def test_default_max_ticks_policy_uses_larger_limit_for_five_v_five() -> None:
    participants: list[CombatantSnapshot] = []
    for index in range(5):
        participants.append(
            _participant(combatant_id=f"a{index}", team_id="a", hero_id=100 + index, user_id=1).model_copy(
                update={"slot_index": index}
            )
        )
        participants.append(
            _participant(combatant_id=f"b{index}", team_id="b", hero_id=200 + index, user_id=2).model_copy(
                update={"slot_index": index}
            )
        )
    initial = _initial_state(participants=participants, battle_uuid="phase5-five-v-five-policy")

    assert default_max_ticks_for_initial_state(initial) == DEFAULT_FIVE_V_FIVE_MAX_TICKS


def test_default_one_v_one_does_not_time_limit_at_300_when_both_alive() -> None:
    participants = [
        _participant(
            combatant_id="a0",
            team_id="a",
            hero_id=1,
            user_id=1,
            spawn_x_cm=-300,
            spawn_z_cm=400,
            max_hp=5000,
            attack_power=1,
            basic_attack_interval_ticks=99,
        ),
        _participant(
            combatant_id="b0",
            team_id="b",
            hero_id=2,
            user_id=2,
            spawn_x_cm=300,
            spawn_z_cm=400,
            max_hp=5000,
            attack_power=1,
            basic_attack_interval_ticks=99,
        ),
    ]

    result = run_battle(_initial_state(participants=participants, battle_uuid="phase5-default-limit"))
    ended_payload = _last_battle_ended_payload(result)

    assert result.total_ticks > 300
    assert result.end_reason == "time_limit"
    assert ended_payload["end_reason"] == "time_limit"
    assert ended_payload["max_ticks"] >= 1200
    assert ended_payload["alive_count_by_team"] == {"a": 1, "b": 1}


def test_battle_ended_payload_reports_elimination_reason() -> None:
    participants = [
        _participant(
            combatant_id="a0",
            team_id="a",
            hero_id=1,
            user_id=1,
            spawn_x_cm=-50,
            spawn_z_cm=800,
            attack_power=1000,
            accuracy=1000,
            basic_attack_range_cm=220,
        ),
        _participant(
            combatant_id="b0",
            team_id="b",
            hero_id=2,
            user_id=2,
            spawn_x_cm=50,
            spawn_z_cm=800,
            max_hp=10,
            attack_power=1,
            evasion=0,
            basic_attack_range_cm=220,
        ),
    ]

    result = run_battle(_initial_state(participants=participants, battle_uuid="phase5-elimination"))
    ended_payload = _last_battle_ended_payload(result)

    assert result.end_reason == "elimination"
    assert result.total_ticks < DEFAULT_ONE_V_ONE_MAX_TICKS
    assert ended_payload["end_reason"] == "elimination"
    assert ended_payload["winner_team"] == "a"
    assert ended_payload["alive_count_by_team"]["b"] == 0
