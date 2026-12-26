from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.movement_runtime import MovementDecision
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel, run_battle
from tests.test_combat_v2_movement_runtime import _events_of_type, _initial_state, _participant


def _retreat_movement() -> MovementDecision:
    return MovementDecision(
        should_move=True,
        movement_reason="retreat",
        destination_x_cm=0,
        destination_z_cm=-1600,
        next_x_cm=0,
        next_z_cm=-120,
        step_cm=60,
        preferred_range_cm=220,
        hold_min_cm=90,
        hold_max_cm=250,
        distance_cm=120,
        basic_attack_range_cm=130,
        current_move_speed_cm_per_tick=60,
        safe_point_x_cm=0,
        safe_point_z_cm=-1600,
        movement_intent="retreat",
        intent_reason="low_hp_or_melee_threat",
    )


def test_low_hp_actor_enters_and_exits_retreat_mode() -> None:
    initial_state = _initial_state(
        battle_uuid="patch2-retreat-enter-exit",
        seed_fingerprint="patch2-retreat-enter-exit-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="SUPPORT",
                max_hp=100,
                starting_hp=15,
                spawn_z_cm=-100,
                basic_attack_range_cm=160,
                preferred_range_cm=220,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="VANGUARD",
                spawn_z_cm=0,
                basic_attack_range_cm=160,
                preferred_range_cm=160,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=40, enable_decision_trace=True)

    enter_events = _events_of_type(result.events, CombatV2EventType.RETREAT_ENTER, actor_id="a0")
    exit_events = _events_of_type(result.events, CombatV2EventType.RETREAT_EXIT, actor_id="a0")
    assert enter_events
    assert exit_events
    assert enter_events[0].payload["budget_ticks_total"] == 10
    assert exit_events[0].payload["exit_reason"] in {
        "budget_expired",
        "no_distance_gain",
        "ready_basic_attack",
        "counter_attack_executed",
    }
    rows = result.decision_trace.to_dict()["rows"]
    assert any(row["retreat_mode_active"] is True for row in rows if row["actor"] == "a0")
    assert any(row["retreat_exit_reason"] for row in rows if row["actor"] == "a0")


def test_retreat_exits_when_budget_expires() -> None:
    initial_state = _initial_state(
        battle_uuid="patch2-retreat-budget-expiry",
        seed_fingerprint="patch2-retreat-budget-expiry-seed",
        participants=[
            _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="SUPPORT", starting_hp=20, max_hp=100, spawn_z_cm=0),
            _participant(combatant_id="b0", team_id="b", hero_id=2, user_id=2, role="VANGUARD", spawn_z_cm=100),
        ],
    )
    context = SimulationContext.from_initial_state(initial_state, enable_decision_trace=True)
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    kernel = CombatV2SimulationKernel(max_ticks=1)
    movement = _retreat_movement()

    kernel._enter_retreat_mode(context=context, combatant=actor, target=target, movement=movement)
    actor.retreat_budget_ticks_remaining = 1
    exit_reason = kernel._update_retreat_after_move(
        context=context,
        combatant=actor,
        target=target,
        distance_post_move=180,
        movement=movement,
    )
    assert exit_reason == "budget_expired"
    kernel._exit_retreat_mode(context=context, combatant=actor, target=target, reason=exit_reason)

    exit_events = _events_of_type(context.events, CombatV2EventType.RETREAT_EXIT, actor_id="a0")
    assert exit_events[0].payload["exit_reason"] == "budget_expired"
    assert actor.forced_reengage_until_tick > context.current_tick
