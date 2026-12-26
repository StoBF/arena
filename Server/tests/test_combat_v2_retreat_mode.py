from app.services.combat_v2.movement_runtime import MovementDecision
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from tests.test_combat_v2_movement_runtime import _initial_state, _participant
from tests.test_retreat_does_not_suppress_attack_forever import (
    test_retreat_does_not_suppress_ready_basic_attack_for_100_ticks as _ready_attack_not_suppressed,
)
from tests.test_retreat_mode_entry_exit import (
    test_low_hp_actor_enters_and_exits_retreat_mode as _retreat_enters_and_exits,
    test_retreat_exits_when_budget_expires as _retreat_budget_expires,
)


def _retreat_movement(*, next_z_cm: int) -> MovementDecision:
    return MovementDecision(
        should_move=True,
        movement_reason="retreat",
        destination_x_cm=0,
        destination_z_cm=-1600,
        next_x_cm=0,
        next_z_cm=next_z_cm,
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


def _retreat_context() -> tuple[SimulationContext, CombatV2SimulationKernel]:
    state = _initial_state(
        battle_uuid="patch2-retreat-entry-guards",
        seed_fingerprint="patch2-retreat-entry-guards-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="SUPPORT",
                starting_hp=20,
                max_hp=100,
                spawn_x_cm=0,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="VANGUARD",
                max_hp=100,
                starting_hp=100,
                spawn_x_cm=0,
                spawn_z_cm=100,
            ),
        ],
    )
    return SimulationContext.from_initial_state(state, enable_decision_trace=True), CombatV2SimulationKernel(max_ticks=1)


def test_melee_only_retreat_entry_requires_distance_gain() -> None:
    context, kernel = _retreat_context()
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]

    assert not kernel._can_enter_retreat_mode(
        context=context,
        combatant=actor,
        target=target,
        movement=_retreat_movement(next_z_cm=40),
    )


def test_retreat_entry_blocks_when_target_can_be_finished() -> None:
    context, kernel = _retreat_context()
    actor = context.combatants_by_id["a0"]
    target = context.combatants_by_id["b0"]
    target.hp = 10

    assert not kernel._can_enter_retreat_mode(
        context=context,
        combatant=actor,
        target=target,
        movement=_retreat_movement(next_z_cm=-80),
    )


def test_low_hp_actor_can_enter_and_exit_retreat_mode() -> None:
    _retreat_enters_and_exits()


def test_retreat_mode_exits_after_budget_expires() -> None:
    _retreat_budget_expires()


def test_ready_basic_attack_is_not_suppressed_by_long_move_streak() -> None:
    _ready_attack_not_suppressed()
