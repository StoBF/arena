"""Phase 8D engagement liveness regressions for visible targets outside attack range."""

from __future__ import annotations

from collections.abc import Iterable

from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.services.combat_v2.simulation_kernel import run_battle
from tests.test_combat_v2_arena_v2_phase8_search_ambush_backpedal import (
    _initial_state,
    _participant,
    _skill,
)
from app.services.combat_v2.stat_formulas import BASIC_MELEE_ATTACK_RANGE_CM, MELEE_ENGAGE_DISTANCE_CM


def _events_of_type(events: Iterable[BattleEvent], event_type: CombatV2EventType, *, actor_id: str | None = None) -> list[BattleEvent]:
    return [
        event
        for event in events
        if event.event_type == event_type and (actor_id is None or event.actor_combatant_id == actor_id)
    ]


def _room59_style_state(*, battle_uuid: str, skills_a: list | None = None, skills_b: list | None = None):
    return _initial_state(
        battle_uuid=battle_uuid,
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=3,
                user_id=1,
                role="CONTROLLER",
                spawn_x_cm=-478,
                spawn_z_cm=1019,
                max_hp=137,
                attack_power=20,
                basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
                preferred_range_cm=700,
                skills=list(skills_a or []),
                vision_base=20,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=4,
                user_id=2,
                role="CONTROLLER",
                spawn_x_cm=223,
                spawn_z_cm=1080,
                max_hp=234,
                attack_power=20,
                basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
                preferred_range_cm=700,
                skills=list(skills_b or []),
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


def test_visible_melee_only_combatant_outside_range_continues_approach() -> None:
    result = run_battle(_room59_style_state(battle_uuid="phase8d-approach"), max_ticks=3)
    moves = _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")

    assert _events_of_type(result.events, CombatV2EventType.TARGET_SPOTTED, actor_id="a0")
    assert moves
    assert moves[0].payload["movement_intent"] == "approach"
    assert moves[0].payload["engagement_reason"] == "target_outside_melee_range_no_ranged_action"
    assert moves[0].payload["nearest_required_range_cm"] == BASIC_MELEE_ATTACK_RANGE_CM
    assert moves[0].payload["melee_engage_distance_cm"] == MELEE_ENGAGE_DISTANCE_CM
    assert moves[0].payload["has_legal_ranged_skill"] is False


def test_preferred_range_does_not_stop_melee_only_controller_at_ranged_distance() -> None:
    result = run_battle(_room59_style_state(battle_uuid="phase8d-melee-controller"), max_ticks=240)

    assert _events_of_type(result.events, CombatV2EventType.ATTACK)
    assert _events_of_type(result.events, CombatV2EventType.DAMAGE)
    assert result.end_reason != "time_limit"


def test_ready_ranged_skill_may_act_from_ranged_distance() -> None:
    skill = _skill(skill_instance_id=501, skill_code="phase8d_range_spell")
    result = run_battle(_room59_style_state(battle_uuid="phase8d-ranged-ready", skills_a=[skill]), max_ticks=4)
    skill_starts = _events_of_type(result.events, CombatV2EventType.SKILL_CAST_START, actor_id="a0")
    forced_moves = [
        event
        for event in _events_of_type(result.events, CombatV2EventType.MOVE, actor_id="a0")
        if event.payload.get("engagement_reason") == "target_outside_melee_range_no_ranged_action"
    ]

    assert skill_starts
    assert _events_of_type(result.events, CombatV2EventType.DAMAGE, actor_id="a0")
    if forced_moves:
        assert int(skill_starts[0].tick) <= int(forced_moves[0].tick)


def test_no_movement_capability_emits_decision_blocked_instead_of_silent_stall() -> None:
    a = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=3,
        user_id=1,
        role="CONTROLLER",
        spawn_x_cm=-478,
        spawn_z_cm=1019,
        basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        preferred_range_cm=700,
        skills=[],
        vision_base=20,
    ).model_copy(update={"move_speed_cm_per_tick": 0})
    b = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=4,
        user_id=2,
        role="CONTROLLER",
        spawn_x_cm=223,
        spawn_z_cm=1080,
        basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        preferred_range_cm=700,
        skills=[],
        vision_base=20,
    )
    result = run_battle(_initial_state(battle_uuid="phase8d-decision-blocked", participants=[a, b]), max_ticks=3)
    blocked = _events_of_type(result.events, CombatV2EventType.DECISION_BLOCKED, actor_id="a0")

    assert blocked
    assert blocked[0].payload["reason"] == "target_outside_melee_range_no_ranged_action"
    assert blocked[0].payload["distance_to_target"] > blocked[0].payload["nearest_required_range_cm"]


def test_no_silent_gap_after_target_spotted_before_first_attack() -> None:
    result = run_battle(_room59_style_state(battle_uuid="phase8d-gap"), max_ticks=240)
    spotted = _events_of_type(result.events, CombatV2EventType.TARGET_SPOTTED)
    attacks = _events_of_type(result.events, CombatV2EventType.ATTACK)

    assert spotted
    assert attacks
    gap = _max_no_event_gap_after_tick(
        result.events,
        start_tick=int(spotted[0].tick),
        end_tick=int(attacks[0].tick),
    )
    assert gap <= 50


def test_room59_style_fixture_reaches_attack_and_damage_before_max_ticks() -> None:
    result = run_battle(_room59_style_state(battle_uuid="phase8d-room59-style"), max_ticks=240, enable_decision_trace=True)

    assert _events_of_type(result.events, CombatV2EventType.TARGET_SPOTTED)
    assert _events_of_type(result.events, CombatV2EventType.ATTACK)
    assert _events_of_type(result.events, CombatV2EventType.DAMAGE)
    assert result.end_reason != "time_limit"
    assert result.decision_trace is not None
    summary = result.decision_trace.summary()
    assert summary["first_attack_tick"] is not None
    assert summary["first_damage_tick"] is not None
    assert summary["engagement_stall_detected"] is False


def test_phase8d_room59_style_event_stream_is_deterministic() -> None:
    state = _room59_style_state(battle_uuid="phase8d-deterministic")
    first = run_battle(state, max_ticks=240, enable_decision_trace=True)
    second = run_battle(state, max_ticks=240, enable_decision_trace=True)

    assert [(event.event_type, event.actor_combatant_id, event.payload) for event in first.events] == [
        (event.event_type, event.actor_combatant_id, event.payload) for event in second.events
    ]
    assert first.decision_trace is not None
    assert second.decision_trace is not None
    assert first.decision_trace.to_dict() == second.decision_trace.to_dict()
