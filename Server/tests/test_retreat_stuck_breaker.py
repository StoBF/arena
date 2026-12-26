from app.services.combat_v2.movement_runtime import MovementDecision
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def _movement() -> MovementDecision:
    return MovementDecision(
        should_move=True,
        movement_reason="retreat",
        destination_x_cm=0,
        destination_z_cm=-1600,
        next_x_cm=0,
        next_z_cm=-80,
        step_cm=40,
        preferred_range_cm=220,
        hold_min_cm=90,
        hold_max_cm=250,
        distance_cm=120,
        basic_attack_range_cm=130,
        current_move_speed_cm_per_tick=40,
        safe_point_x_cm=0,
        safe_point_z_cm=-1600,
        movement_intent="retreat",
        intent_reason="low_hp_or_melee_threat",
    )


def test_retreat_exits_when_distance_does_not_increase() -> None:
    state = _initial_state(
        battle_uuid="patch2-retreat-no-distance-gain",
        seed_fingerprint="patch2-retreat-no-distance-gain-seed",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="SUPPORT", starting_hp=20, max_hp=100),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_z_cm=100),
        ],
    )
    context = SimulationContext.from_initial_state(state, enable_decision_trace=True)
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    kernel = CombatV2SimulationKernel(max_ticks=1)
    movement = _movement()
    kernel._enter_retreat_mode(context=context, combatant=actor, target=target, movement=movement)

    reason = None
    for index in range(3):
        actor.position_x_cm = 0
        actor.position_z_cm = (index + 1) * 90
        reason = kernel._update_retreat_after_move(
            context=context,
            combatant=actor,
            target=target,
            distance_post_move=100,
            movement=movement,
        )

    assert reason == "no_distance_gain"
    assert actor.retreat_stuck_counter >= 3


def test_retreat_exits_when_position_loop_is_detected() -> None:
    state = _initial_state(
        battle_uuid="patch2-retreat-position-loop",
        seed_fingerprint="patch2-retreat-position-loop-seed",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="SUPPORT", starting_hp=20, max_hp=100),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_z_cm=100),
        ],
    )
    context = SimulationContext.from_initial_state(state, enable_decision_trace=True)
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    kernel = CombatV2SimulationKernel(max_ticks=1)
    movement = _movement()
    kernel._enter_retreat_mode(context=context, combatant=actor, target=target, movement=movement)
    actor.retreat_recent_cells = [
        {"x": 0, "z": 0},
        {"x": 1, "z": 0},
        {"x": 0, "z": 0},
    ]
    actor.position_x_cm = 80
    actor.position_z_cm = 0

    reason = kernel._update_retreat_after_move(
        context=context,
        combatant=actor,
        target=target,
        distance_post_move=180,
        movement=movement,
    )

    assert reason == "position_loop_detected"
    assert actor.hazard_oscillation_detected is True
