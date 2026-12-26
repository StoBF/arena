from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.simulation_kernel import run_battle
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def test_low_stamina_blocks_basic_attack_and_traces_reason() -> None:
    a = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        role="STRIKER",
        spawn_x_cm=0,
        spawn_z_cm=0,
        basic_attack_range_cm=180,
    ).model_copy(update={"stamina_base": 3, "starting_stamina": 3})
    b = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        role="VANGUARD",
        spawn_x_cm=100,
        spawn_z_cm=0,
        basic_attack_range_cm=180,
    )
    result = run_battle(
        _initial_state(battle_uuid="stamina-blocks-attack", seed_fingerprint="stamina-blocks-attack-seed", participants=[a, b]),
        max_ticks=1,
        enable_decision_trace=True,
    )

    assert not [event for event in result.events if event.event_type == CombatV2EventType.ATTACK and event.actor_combatant_id == "a0"]
    rows = result.decision_trace.to_dict()["rows"]
    assert any(row.get("stamina_action_blocked_reason") == "not_enough_stamina" for row in rows if row.get("actor") == "a0")


def test_search_movement_without_stamina_traces_canonical_block_reason() -> None:
    searcher = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=3,
        user_id=3,
        role="STRIKER",
        spawn_x_cm=0,
        spawn_z_cm=-300,
        move_speed_cm_per_tick=120,
    ).model_copy(update={"stamina_base": 0, "starting_stamina": 0})
    opponent = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=4,
        user_id=4,
        role="VANGUARD",
        spawn_x_cm=800,
        spawn_z_cm=800,
    )
    context = SimulationContext.from_initial_state(
        _initial_state(
            battle_uuid="search-movement-stamina-block",
            seed_fingerprint="search-movement-stamina-block-seed",
            participants=[searcher, opponent],
        ),
        enable_decision_trace=True,
    )
    runtime = context.combatants_by_id["a0"]
    runtime.current_search_point_cm = {"x": 0, "z": -500}
    runtime.current_search_waypoint_cm = {"x": 0, "z": -500}
    runtime.current_search_point_radius_cm = 0
    runtime.search_point_id = "regression-search-destination"

    CombatV2SimulationKernel(max_ticks=1)._move_for_search_if_needed(
        context=context,
        combatant=runtime,
    )

    rows = context.decision_trace.to_dict()["rows"]
    blocked = [row for row in rows if row.get("reason") == "search_move_blocked_not_enough_stamina"]
    assert len(blocked) == 1
    assert blocked[0]["selected_movement_action"] == "search"
    assert blocked[0]["suppressed_actions"] == [{"action": "search", "reason": "not_enough_stamina"}]
    assert blocked[0]["stamina_action_blocked_reason"] == "not_enough_stamina"
    assert (runtime.position_x_cm, runtime.position_z_cm) == (0, -300)
