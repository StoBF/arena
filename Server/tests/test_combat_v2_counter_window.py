from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.counter_runtime import COUNTER_WINDOW_TICKS
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def _counter_context(*, defender_stamina: int = 100) -> tuple[SimulationContext, CombatV2SimulationKernel]:
    defender = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        role="SUPPORT",
        max_hp=100,
        starting_hp=25,
        spawn_x_cm=0,
        spawn_z_cm=0,
        basic_attack_range_cm=130,
    ).model_copy(update={"stamina_base": defender_stamina, "starting_stamina": defender_stamina})
    pursuer = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        role="VANGUARD",
        max_hp=120,
        starting_hp=120,
        spawn_x_cm=150,
        spawn_z_cm=0,
        basic_attack_range_cm=130,
    )
    state = _initial_state(
        battle_uuid="counter-window",
        seed_fingerprint="counter-window-seed",
        participants=[defender, pursuer],
    )
    context = SimulationContext.from_initial_state(state, enable_decision_trace=True)
    return context, CombatV2SimulationKernel(max_ticks=10)


def _prime_failed_retreat(context: SimulationContext) -> None:
    defender = context.combatants_by_id["a0"]
    defender.retreat_mode_active = True
    defender.retreat_reason = "low_hp_or_melee_threat"
    defender.retreat_stuck_counter = 1
    defender.retreat_budget_ticks_remaining = 6


def test_counter_window_opens_when_pursuer_closes_distance_after_retreat() -> None:
    context, kernel = _counter_context()
    defender = context.combatants_by_id["a0"]
    pursuer = context.combatants_by_id["b0"]
    _prime_failed_retreat(context)

    kernel._maybe_open_counter_window(
        context=context,
        defender=defender,
        pursuer=pursuer,
        distance_pre_tick=260,
        distance_post_move=120,
        reaction_to_seq=42,
        movement_reason="engage",
        intent_reason="reengage_target",
    )

    assert defender.counter_window_active is True
    assert defender.counter_window_expires_tick == context.current_tick + COUNTER_WINDOW_TICKS
    opened = [event for event in context.events if event.event_type == CombatV2EventType.COUNTER_WINDOW_OPEN]
    assert opened
    assert opened[0].payload["counter_available"] is True
    assert opened[0].payload["reaction_to_seq"] == 42


def test_counter_does_not_open_without_stamina() -> None:
    context, kernel = _counter_context(defender_stamina=0)
    defender = context.combatants_by_id["a0"]
    pursuer = context.combatants_by_id["b0"]
    _prime_failed_retreat(context)

    kernel._maybe_open_counter_window(
        context=context,
        defender=defender,
        pursuer=pursuer,
        distance_pre_tick=260,
        distance_post_move=120,
        reaction_to_seq=43,
        movement_reason="engage",
        intent_reason="reengage_target",
    )

    assert defender.counter_window_active is False
    assert defender.counter_last_rejected_reason == "not_enough_stamina"
    assert not [event for event in context.events if event.event_type == CombatV2EventType.COUNTER_WINDOW_OPEN]
    row = context.decision_trace.rows[-1]
    assert row.counter_available is False
    assert row.counter_rejected_reason == "not_enough_stamina"


def test_counter_does_not_open_on_cooldown() -> None:
    context, kernel = _counter_context()
    defender = context.combatants_by_id["a0"]
    pursuer = context.combatants_by_id["b0"]
    defender.counter_cooldown_until_tick = 10
    _prime_failed_retreat(context)

    kernel._maybe_open_counter_window(
        context=context,
        defender=defender,
        pursuer=pursuer,
        distance_pre_tick=260,
        distance_post_move=120,
        reaction_to_seq=44,
        movement_reason="engage",
        intent_reason="reengage_target",
    )

    assert defender.counter_window_active is False
    assert defender.counter_last_rejected_reason == "cooldown"
