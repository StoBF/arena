from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.movement_runtime import MovementDecision
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel, run_battle
from tests.test_combat_v2_movement_runtime import _events_of_type, _initial_state, _participant


def test_hazard_position_loop_sets_forced_reengage_after_retreat_exit() -> None:
    state = _initial_state(
        battle_uuid="patch2-hazard-loop-breaker",
        seed_fingerprint="patch2-hazard-loop-breaker-seed",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="SUPPORT", starting_hp=20, max_hp=100),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_z_cm=100),
        ],
    )
    context = SimulationContext.from_initial_state(state, enable_decision_trace=True)
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    kernel = CombatV2SimulationKernel(max_ticks=1)
    movement = MovementDecision(
        should_move=True,
        movement_reason="avoid_hazard",
        destination_x_cm=0,
        destination_z_cm=-1600,
        next_x_cm=80,
        next_z_cm=0,
        step_cm=80,
        preferred_range_cm=220,
        hold_min_cm=90,
        hold_max_cm=250,
        distance_cm=120,
        basic_attack_range_cm=130,
        current_move_speed_cm_per_tick=80,
        safe_point_x_cm=0,
        safe_point_z_cm=-1600,
        movement_intent="avoid_hazard",
        intent_reason="standing_in_hazard",
    )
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
    kernel._exit_retreat_mode(context=context, combatant=actor, target=target, reason=reason)

    assert actor.hazard_oscillation_detected is True
    assert actor.retreat_mode_active is False
    assert actor.forced_reengage_until_tick > context.current_tick


def test_normal_engage_attack_behavior_remains_valid() -> None:
    initial_state = _initial_state(
        battle_uuid="patch2-normal-engage-attack",
        seed_fingerprint="patch2-normal-engage-attack-seed",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="STRIKER", spawn_z_cm=0, basic_attack_range_cm=180),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_z_cm=100, basic_attack_range_cm=180),
        ],
    )

    result = run_battle(initial_state, max_ticks=5, enable_decision_trace=True)

    assert _events_of_type(result.events, CombatV2EventType.ATTACK)
    assert not _events_of_type(result.events, CombatV2EventType.RETREAT_ENTER)
