"""Developer-only Combat V2 decision trace tests."""

from __future__ import annotations

from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.stat_formulas import BASIC_MELEE_ATTACK_RANGE_CM
from app.services.combat_v2.decision_trace import CombatV2DecisionTrace
from app.services.combat_v2.decision_trace import CombatV2DecisionTraceRow
from tests.test_combat_v2_arena_v2_phase8_search_ambush_backpedal import _initial_state
from tests.test_combat_v2_arena_v2_phase8_search_ambush_backpedal import _participant


def test_decision_trace_is_disabled_by_default() -> None:
    result = run_battle(
        _hidden_search_state("trace-disabled"),
        max_ticks=2,
    )

    assert result.decision_trace is None


def test_decision_trace_can_be_enabled_and_records_search() -> None:
    result = run_battle(
        _hidden_search_state("trace-enabled"),
        max_ticks=4,
        enable_decision_trace=True,
    )
    trace = result.decision_trace

    assert trace is not None
    assert any(row.event_type == "SEARCH_POINT_SELECTED" for row in trace.rows)
    search_row = next(row for row in trace.rows if row.event_type == "SEARCH_POINT_SELECTED")
    assert search_row.search_point is not None
    assert search_row.movement_intent in {"search", "regroup", None}


def test_trace_records_target_spotted_before_attack_or_damage() -> None:
    result = run_battle(
        _initial_state(
            battle_uuid="trace-contact-before-attack",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-300, spawn_z_cm=1200, vision_base=20, basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=300, spawn_z_cm=1200, vision_base=20, basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM),
            ],
        ),
        max_ticks=12,
        enable_decision_trace=True,
    )
    trace = result.decision_trace
    assert trace is not None

    spotted_tick = _first_tick(trace.rows, "TARGET_SPOTTED")
    attack_tick = _first_tick(trace.rows, "ATTACK")
    damage_tick = _first_tick(trace.rows, "DAMAGE")

    assert spotted_tick is not None
    assert attack_tick is not None or damage_tick is not None
    if attack_tick is not None:
        assert spotted_tick <= attack_tick
    if damage_tick is not None:
        assert spotted_tick <= damage_tick


def test_trace_records_movement_intent_and_search_point() -> None:
    result = run_battle(
        _hidden_search_state("trace-move-search"),
        max_ticks=4,
        enable_decision_trace=True,
    )
    trace = result.decision_trace
    assert trace is not None

    move_rows = [row for row in trace.rows if row.event_type == "MOVE"]
    assert move_rows
    assert any(row.movement_intent is not None for row in move_rows)
    assert any(row.search_point is not None for row in move_rows)


def test_trace_records_blocked_legality_reason() -> None:
    context = SimulationContext.from_initial_state(
        _initial_state(
            battle_uuid="trace-blocked-melee",
            participants=[
                _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-700, spawn_z_cm=0, vision_base=30, basic_attack_range_cm=1500),
                _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=700, spawn_z_cm=0, vision_base=30, basic_attack_range_cm=1500),
            ],
        ),
        enable_decision_trace=True,
    )
    CombatV2SimulationKernel(max_ticks=1)._resolve_basic_attack(
        context,
        context.combatants_by_id["a0"],
        context.combatants_by_id["b0"],
    )
    trace = context.decision_trace
    assert trace is not None

    assert any(row.reason == "melee_blocked_by_obstacle" for row in trace.rows)


def test_decision_trace_repeated_runs_are_identical() -> None:
    state = _hidden_search_state("trace-deterministic")
    first = run_battle(state, max_ticks=10, enable_decision_trace=True)
    second = run_battle(state, max_ticks=10, enable_decision_trace=True)

    assert first.decision_trace is not None
    assert second.decision_trace is not None
    assert first.decision_trace.to_dict()["rows"] == second.decision_trace.to_dict()["rows"]


def test_debug_table_formatter_includes_exact_server_side_columns() -> None:
    result = run_battle(
        _hidden_search_state("trace-markdown"),
        max_ticks=2,
        enable_decision_trace=True,
    )
    assert result.decision_trace is not None

    table = result.decision_trace.to_debug_table(max_rows=10)
    header = table.splitlines()[0]

    for column in [
        "tick",
        "actor",
        "ai_state",
        "visible_targets",
        "movement_intent",
        "search_point",
        "target",
        "event",
        "reason",
    ]:
        assert column in header
    assert header == "| tick | actor | ai_state | visible_targets | movement_intent | search_point | target | event | reason |"


def test_trace_summary_counts_core_rows() -> None:
    result = run_battle(
        _hidden_search_state("trace-summary"),
        max_ticks=4,
        enable_decision_trace=True,
    )
    assert result.decision_trace is not None

    summary = result.decision_trace.summary()

    assert summary["total_rows"] > 0
    assert summary["search_points_selected"] >= 1
    assert "winner_team" in summary
    assert "attacks" in summary
    assert "attack_related_rows" in summary
    assert "attack_attempts" in summary


def test_trace_row_represents_movement_suppressed_basic_attack() -> None:
    context = SimulationContext.from_initial_state(
        _hidden_search_state("trace-movement-suppressed-basic"),
        enable_decision_trace=True,
    )
    actor = context.combatants_by_id["a0"]

    context.record_decision_trace(
        actor=actor,
        event_type="DECISION",
        reason="movement_execution",
        movement_intent="reposition",
        selected_combat_action="basic_attack",
        selected_movement_action="reposition",
        executed_actions=["move"],
        suppressed_actions=[{"action": "basic_attack", "reason": "movement_committed_this_tick"}],
        movement_committed_this_tick=True,
        combat_action_suppressed_reason="movement_committed_this_tick",
    )

    assert context.decision_trace is not None
    row = context.decision_trace.rows[-1]
    assert row.selected_combat_action == "basic_attack"
    assert row.selected_movement_action == "reposition"
    assert row.executed_actions == ["move"]
    assert {"action": "basic_attack", "reason": "movement_committed_this_tick"} in row.suppressed_actions


def test_trace_row_represents_rejected_skill_candidate() -> None:
    context = SimulationContext.from_initial_state(
        _hidden_search_state("trace-rejected-skill"),
        enable_decision_trace=True,
    )
    actor = context.combatants_by_id["a0"]

    context.record_decision_trace(
        actor=actor,
        event_type="DECISION",
        reason="action_selection",
        selected_combat_action="skill",
        combat_action_ready=False,
        rejected_actions=[
            {
                "action": "skill",
                "skill_id": 7,
                "skill_name": "Fireball",
                "rejected_reason": "not_enough_stamina",
            }
        ],
        skill_candidates=[
            {
                "skill_id": 7,
                "skill_name": "Fireball",
                "rejected_reason": "not_enough_stamina",
            }
        ],
    )

    assert context.decision_trace is not None
    row = context.decision_trace.rows[-1]
    assert row.selected_combat_action == "skill"
    assert row.skill_candidates[0]["rejected_reason"] == "not_enough_stamina"


def test_trace_summary_distinguishes_attack_rows_from_attempts() -> None:
    trace = CombatV2DecisionTrace()
    for event_type in ["TARGET_SPOTTED", "BASIC_ATTACK_START", "ATTACK_START", "ATTACK"]:
        trace.add_row(CombatV2DecisionTraceRow(tick=len(trace.rows), actor="a0", event_type=event_type))

    summary = trace.summary()

    assert summary["attacks"] == 3
    assert summary["attack_related_rows"] == 3
    assert summary["attack_attempts"] == 1


def test_decision_trace_does_not_change_combat_event_stream() -> None:
    state = _hidden_search_state("trace-event-stream-guard")
    without_trace = run_battle(state, max_ticks=20, enable_decision_trace=False)
    with_trace = run_battle(state, max_ticks=20, enable_decision_trace=True)

    assert [_event_dump(event) for event in with_trace.events] == [
        _event_dump(event) for event in without_trace.events
    ]


def _hidden_search_state(battle_uuid: str):
    return _initial_state(
        battle_uuid=battle_uuid,
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-2100, spawn_z_cm=0, vision_base=1),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=2100, spawn_z_cm=0, vision_base=1),
        ],
    )


def _first_tick(rows, event_type: str) -> int | None:
    for row in rows:
        if row.event_type == event_type:
            return int(row.tick)
    return None


def _event_dump(event) -> dict:
    return event.model_dump(mode="json")
