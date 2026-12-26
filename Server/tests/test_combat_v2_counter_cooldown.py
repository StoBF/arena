from app.services.combat_v2.counter_runtime import COUNTER_COOLDOWN_TICKS
from tests.test_combat_v2_counter_attack_executes import _open_counter_window
from tests.test_combat_v2_counter_window import _counter_context, _prime_failed_retreat


def test_counter_attack_starts_cooldown() -> None:
    context, kernel, defender, _pursuer = _open_counter_window()

    kernel._try_execute_counter(context=context, attacker=defender)

    assert defender.counter_cooldown_until_tick == context.current_tick + COUNTER_COOLDOWN_TICKS


def test_counter_window_rejected_while_cooldown_active() -> None:
    context, kernel = _counter_context()
    defender = context.combatants_by_id["a0"]
    pursuer = context.combatants_by_id["b0"]
    defender.counter_cooldown_until_tick = context.current_tick + 5
    _prime_failed_retreat(context)

    kernel._maybe_open_counter_window(
        context=context,
        defender=defender,
        pursuer=pursuer,
        distance_pre_tick=260,
        distance_post_move=120,
        reaction_to_seq=300,
        movement_reason="engage",
        intent_reason="reengage_target",
    )

    assert defender.counter_window_active is False
    assert defender.counter_last_rejected_reason == "cooldown"
