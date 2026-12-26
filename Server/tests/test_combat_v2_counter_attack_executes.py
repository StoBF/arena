from app.schemas.combat_v2_events import CombatV2EventType
from tests.test_combat_v2_counter_window import _counter_context, _prime_failed_retreat


def _open_counter_window():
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
        reaction_to_seq=100,
        movement_reason="engage",
        intent_reason="reengage_target",
    )
    return context, kernel, defender, pursuer


def test_counter_attack_emits_attack_and_resolution_events() -> None:
    context, kernel, defender, _pursuer = _open_counter_window()

    assert kernel._try_execute_counter(context=context, attacker=defender) is True

    attack_starts = [event for event in context.events if event.event_type == CombatV2EventType.ATTACK_START]
    attacks = [event for event in context.events if event.event_type == CombatV2EventType.ATTACK]
    resolutions = [
        event
        for event in context.events
        if event.event_type in {CombatV2EventType.DAMAGE, CombatV2EventType.MISS, CombatV2EventType.DODGE}
    ]
    assert attack_starts
    assert attacks
    assert resolutions
    assert attack_starts[-1].payload["action_type"] == "counter_attack"
    assert attack_starts[-1].payload["counter"] is True
    assert attacks[-1].payload["counter"] is True
    assert resolutions[-1].payload["counter"] is True
    assert attacks[-1].payload["attack_variant"] == "counter_punch"


def test_counter_applies_retreat_lockout() -> None:
    context, kernel, defender, _pursuer = _open_counter_window()

    kernel._try_execute_counter(context=context, attacker=defender)

    assert defender.retreat_mode_active is False
    assert defender.forced_reengage_until_tick > context.current_tick
    assert defender.retreat_cooldown_until_tick > context.current_tick
