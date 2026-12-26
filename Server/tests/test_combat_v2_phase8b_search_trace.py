"""Combat V2 Arena V2 Phase 8B patrol search and richer trace tests."""

from __future__ import annotations

from app.services.combat_v2.search_runtime import DEFAULT_SEARCH_CLEARANCE_CM
from app.services.combat_v2.simulation_kernel import run_battle
from tests.test_combat_v2_arena_v2_phase8_search_ambush_backpedal import _initial_state
from tests.test_combat_v2_arena_v2_phase8_search_ambush_backpedal import _participant


def test_search_waypoint_is_anchor_not_exact_destination() -> None:
    result = run_battle(_standard_hidden_state("phase8b-anchor"), max_ticks=1, enable_decision_trace=True)
    first_selection = _search_selection(result, "a0", index=0)
    assert result.decision_trace is not None
    assert first_selection is not None
    assert ":" in str(first_selection.payload["search_point_id"])

    arena = result.decision_trace.rows[0]  # trace enabled sanity only; arena is checked through event payload below.
    assert arena is not None
    selected_point = dict(first_selection.payload["search_point"])
    anchor_id = str(first_selection.payload["search_point_id"]).split(":", 1)[0]
    anchor_center = _anchor_center(anchor_id)

    assert selected_point != anchor_center


def test_generated_search_point_is_passable_clear_and_reachable() -> None:
    state = _standard_hidden_state("phase8b-passable")
    result = run_battle(state, max_ticks=1, enable_decision_trace=True)
    selection = _search_selection(result, "a0", index=0)
    assert selection is not None

    from app.services.combat_v2.simulation_context import SimulationContext

    context = SimulationContext.from_initial_state(state)
    actor = context.combatants_by_id["a0"]
    point = dict(selection.payload["search_point"])
    assert context.arena_runtime is not None
    assert context.arena_runtime.is_passable(point).passable
    assert context.arena_runtime.distance_to_nearest_blocker(point) >= float(DEFAULT_SEARCH_CLEARANCE_CM)
    assert context.arena_runtime.find_path({"x": actor.position_x_cm, "z": actor.position_z_cm}, point).found


def test_team_initial_search_points_are_not_identical() -> None:
    result = run_battle(_standard_hidden_state("phase8b-team-bias"), max_ticks=1, enable_decision_trace=True)

    a_selection = _search_selection(result, "a0", index=0)
    b_selection = _search_selection(result, "b0", index=0)

    assert a_selection is not None
    assert b_selection is not None
    assert a_selection.payload["search_point"] != b_selection.payload["search_point"]


def test_reaching_search_point_selects_meaningfully_new_point() -> None:
    result = run_battle(_standard_hidden_state("phase8b-next-point"), max_ticks=45, enable_decision_trace=True)
    selections = [event for event in result.events if event.event_type.value == "SEARCH_POINT_SELECTED" and event.actor_combatant_id == "a0"]

    assert len(selections) >= 2
    first_point = dict(selections[0].payload["search_point"])
    second_point = dict(selections[1].payload["search_point"])
    assert _distance(first_point, second_point) >= 350


def test_searching_combatant_does_not_idle_more_than_ten_ticks_without_reason() -> None:
    result = run_battle(_standard_hidden_state("phase8b-no-idle"), max_ticks=80, enable_decision_trace=True)

    final_states = {state["combatant_id"]: state for state in result.final_combatant_states}

    assert int(final_states["a0"]["idle_ticks_without_reason"]) <= 10
    assert int(final_states["b0"]["idle_ticks_without_reason"]) <= 10


def test_rich_trace_includes_position_distance_path_and_delta_columns() -> None:
    result = run_battle(_standard_hidden_state("phase8b-rich-trace"), max_ticks=2, enable_decision_trace=True)
    assert result.decision_trace is not None

    table = result.decision_trace.to_debug_table(max_rows=10, compact=False)
    header = table.splitlines()[0]

    for column in [
        "position",
        "distance_to_target",
        "los_clear",
        "path_found",
        "actual_move_delta_cm",
        "projectile_blocked",
        "melee_blocked",
    ]:
        assert column in header


def test_trace_can_run_to_1200_ticks() -> None:
    state = _initial_state(
        battle_uuid="phase8b-1200",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-300, spawn_z_cm=1200, vision_base=20, attack_power=300, basic_attack_range_cm=800),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=300, spawn_z_cm=1200, vision_base=20, max_hp=100, basic_attack_range_cm=800),
        ],
    )
    result = run_battle(state, max_ticks=1200, enable_decision_trace=True)

    assert result.decision_trace is not None
    assert result.decision_trace.summary()["total_ticks"] <= 1200
    assert result.end_reason == "elimination"
    assert result.decision_trace.summary()["total_rows"] > 0


def test_phase8b_trace_rows_are_deterministic() -> None:
    state = _standard_hidden_state("phase8b-deterministic")
    first = run_battle(state, max_ticks=90, enable_decision_trace=True)
    second = run_battle(state, max_ticks=90, enable_decision_trace=True)

    assert first.decision_trace is not None
    assert second.decision_trace is not None
    assert first.decision_trace.to_dict()["rows"] == second.decision_trace.to_dict()["rows"]


def _standard_hidden_state(battle_uuid: str):
    return _initial_state(
        battle_uuid=battle_uuid,
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, spawn_x_cm=-2100, spawn_z_cm=0, vision_base=1),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, spawn_x_cm=2100, spawn_z_cm=0, vision_base=1),
        ],
    )


def _search_selection(result, actor_id: str, *, index: int):
    selections = [
        event
        for event in result.events
        if event.event_type.value == "SEARCH_POINT_SELECTED" and event.actor_combatant_id == actor_id
    ]
    if len(selections) <= index:
        return None
    return selections[index]


def _anchor_center(anchor_id: str) -> dict[str, int]:
    centers = {
        "water_flank_search": {"x": -1200, "z": 800},
        "highground_search": {"x": 1000, "z": 1000},
        "south_flank_search": {"x": 0, "z": 1200},
        "north_flank_search": {"x": 0, "z": -1200},
        "center_search": {"x": 0, "z": 0},
    }
    return centers[anchor_id]


def _distance(a: dict[str, int], b: dict[str, int]) -> int:
    dx = int(b["x"]) - int(a["x"])
    dz = int(b["z"]) - int(a["z"])
    return int(round(float((dx * dx) + (dz * dz)) ** 0.5))
