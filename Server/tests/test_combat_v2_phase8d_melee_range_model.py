"""Combat V2 canonical melee range model regressions."""

from __future__ import annotations

from collections.abc import Iterable

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.services.combat_v2.effect_runtime import current_basic_attack_range_cm
from app.services.combat_v2.offensive_options import resolve_available_offensive_options
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.stat_formulas import (
    BASIC_MELEE_ATTACK_RANGE_CM,
    MELEE_ENGAGE_DISTANCE_CM,
)
from tests.test_combat_v2_arena_v2_phase8_search_ambush_backpedal import (
    _initial_state,
    _participant,
    _skill,
)


def _events_of_type(events: Iterable[BattleEvent], event_type: CombatV2EventType, *, actor_id: str | None = None) -> list[BattleEvent]:
    return [
        event
        for event in events
        if event.event_type == event_type and (actor_id is None or event.actor_combatant_id == actor_id)
    ]


def _state(
    *,
    battle_uuid: str,
    distance_cm: int = 700,
    a_basic_range: int = BASIC_MELEE_ATTACK_RANGE_CM,
    b_basic_range: int = BASIC_MELEE_ATTACK_RANGE_CM,
    a_preferred: int = 700,
    b_preferred: int = 700,
    a_skills: list | None = None,
):
    half = int(distance_cm // 2)
    return _initial_state(
        battle_uuid=battle_uuid,
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="CONTROLLER",
                spawn_x_cm=-half,
                spawn_z_cm=1200,
                max_hp=240,
                attack_power=18,
                basic_attack_range_cm=a_basic_range,
                preferred_range_cm=a_preferred,
                skills=list(a_skills or []),
                vision_base=20,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="VANGUARD",
                spawn_x_cm=distance_cm - half,
                spawn_z_cm=1200,
                max_hp=240,
                attack_power=18,
                basic_attack_range_cm=b_basic_range,
                preferred_range_cm=b_preferred,
                skills=[],
                vision_base=20,
            ),
        ],
    )


def _max_no_event_gap_after_tick(events: list[BattleEvent], *, start_tick: int, end_tick: int) -> int:
    event_ticks = {int(event.tick) for event in events if int(event.tick) >= int(start_tick)}
    best = 0
    current = 0
    for tick in range(int(start_tick), int(end_tick) + 1):
        if tick in event_ticks:
            current = 0
        else:
            current += 1
            best = max(best, current)
    return best


def test_default_basic_attack_range_is_130_not_700() -> None:
    snapshot = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=0, spawn_z_cm=0)

    assert snapshot.basic_attack_range_cm == BASIC_MELEE_ATTACK_RANGE_CM
    assert BASIC_MELEE_ATTACK_RANGE_CM == 130
    assert MELEE_ENGAGE_DISTANCE_CM == 110


def test_explicit_700_basic_range_is_clamped_to_canonical_melee() -> None:
    context = SimulationContext.from_initial_state(
        _state(
            battle_uuid="phase8d-melee-clamp",
            distance_cm=700,
            a_basic_range=700,
            b_basic_range=700,
        )
    )

    assert current_basic_attack_range_cm(context.combatants_by_id["a0"]) == BASIC_MELEE_ATTACK_RANGE_CM
    assert current_basic_attack_range_cm(context.combatants_by_id["b0"]) == BASIC_MELEE_ATTACK_RANGE_CM


def test_melee_only_hero_at_700_cm_does_not_basic_attack_immediately() -> None:
    result = run_battle(_state(battle_uuid="phase8d-melee-no-700-hit", distance_cm=700), max_ticks=1)

    assert _events_of_type(result.events, CombatV2EventType.TARGET_SPOTTED)
    assert not _events_of_type(result.events, CombatV2EventType.ATTACK)
    moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")
    assert moves
    assert moves[0].payload["engagement_reason"] == "target_outside_melee_range_no_ranged_action"


def test_melee_only_hero_at_700_cm_continues_approach_to_melee_engage_distance() -> None:
    result = run_battle(_state(battle_uuid="phase8d-melee-approach-110", distance_cm=700), max_ticks=120, enable_decision_trace=True)
    attacks = _events_of_type(result.events, CombatV2EventType.ATTACK)
    moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")

    assert attacks
    assert moves
    assert any(event.payload.get("melee_engage_distance_cm") == MELEE_ENGAGE_DISTANCE_CM for event in moves)
    assert int(attacks[0].payload["distance_to_target"]) <= BASIC_MELEE_ATTACK_RANGE_CM
    assert int(attacks[0].payload["distance_to_target"]) <= MELEE_ENGAGE_DISTANCE_CM + 20


def test_basic_attack_legality_uses_130_cm_not_preferred_range() -> None:
    too_far_context = SimulationContext.from_initial_state(_state(battle_uuid="phase8d-too-far", distance_cm=131))
    close_context = SimulationContext.from_initial_state(_state(battle_uuid="phase8d-close", distance_cm=120))
    too_far_a = too_far_context.combatants_by_id["a0"]
    too_far_b = too_far_context.combatants_by_id["b0"]
    close_a = close_context.combatants_by_id["a0"]
    close_b = close_context.combatants_by_id["b0"]

    assert too_far_a.snapshot.preferred_range_cm == 700
    assert resolve_available_offensive_options(combatant=too_far_a, target=too_far_b, context=too_far_context).legal_basic_attack is False
    assert resolve_available_offensive_options(combatant=close_a, target=close_b, context=close_context).legal_basic_attack is True


def test_ranged_skill_can_be_used_beyond_130_cm_if_legal() -> None:
    fireball = _skill(skill_instance_id=800, skill_code="phase8d_fireball")
    result = run_battle(_state(battle_uuid="phase8d-ranged-skill", distance_cm=800, a_skills=[fireball]), max_ticks=2)

    assert _events_of_type(result.events, CombatV2EventType.SKILL_CAST_START, actor_id="a0")
    assert _events_of_type(result.events, CombatV2EventType.DAMAGE, actor_id="a0")


def test_ranged_skill_on_cooldown_does_not_hold_at_800_forever() -> None:
    fireball = _skill(skill_instance_id=801, skill_code="phase8d_fireball_cd")
    result = run_battle(_state(battle_uuid="phase8d-ranged-cooldown-approach", distance_cm=800, a_skills=[fireball]), max_ticks=10)
    cooldown_ticks = [int(event.tick) for event in _events_of_type(result.events, CombatV2EventType.COOLDOWN_STARTED, actor_id="a0")]
    post_cooldown_moves = [
        event
        for event in _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")
        if cooldown_ticks and int(event.tick) > cooldown_ticks[0]
    ]

    assert cooldown_ticks
    assert post_cooldown_moves
    assert any(event.payload.get("engagement_reason") == "target_outside_melee_range_no_ranged_action" for event in post_cooldown_moves)


def test_melee_only_1v1_reaches_attack_damage_without_silent_stall() -> None:
    result = run_battle(_state(battle_uuid="phase8d-melee-active-combat", distance_cm=700), max_ticks=600, enable_decision_trace=True)
    spotted = _events_of_type(result.events, CombatV2EventType.TARGET_SPOTTED)
    attacks = _events_of_type(result.events, CombatV2EventType.ATTACK)
    damages = _events_of_type(result.events, CombatV2EventType.DAMAGE)

    assert spotted
    assert attacks
    assert damages
    assert result.end_reason != "time_limit"
    assert _max_no_event_gap_after_tick(result.events, start_tick=int(spotted[0].tick), end_tick=int(attacks[0].tick)) <= 50


def test_phase8d_melee_range_model_is_deterministic() -> None:
    state = _state(battle_uuid="phase8d-melee-range-deterministic", distance_cm=700)
    first = run_battle(state, max_ticks=240, enable_decision_trace=True)
    second = run_battle(state, max_ticks=240, enable_decision_trace=True)

    assert [(event.event_type, event.actor_combatant_id, event.payload) for event in first.events] == [
        (event.event_type, event.actor_combatant_id, event.payload) for event in second.events
    ]
    assert first.decision_trace is not None
    assert second.decision_trace is not None
    assert first.decision_trace.to_dict() == second.decision_trace.to_dict()
