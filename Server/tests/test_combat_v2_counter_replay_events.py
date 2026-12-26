from app.schemas.combat_v2_events import CombatV2EventType
from tests.test_combat_v2_counter_attack_executes import _open_counter_window
from tests.test_combat_v2_counter_window import _counter_context


def _counter_event_stream():
    context, kernel, defender, _pursuer = _open_counter_window()
    kernel._try_execute_counter(context=context, attacker=defender)
    return [
        (event.tick, event.actor_combatant_id, event.event_type.value, event.target_ids, event.payload)
        for event in context.events
        if event.event_type
        in {
            CombatV2EventType.COUNTER_WINDOW_OPEN,
            CombatV2EventType.COUNTER_WINDOW_CLOSE,
            CombatV2EventType.ATTACK_START,
            CombatV2EventType.ATTACK,
            CombatV2EventType.DAMAGE,
            CombatV2EventType.MISS,
            CombatV2EventType.DODGE,
        }
    ]


def test_counter_events_are_deterministic() -> None:
    assert _counter_event_stream() == _counter_event_stream()


def test_counter_window_close_is_backward_compatible_debug_event() -> None:
    stream = _counter_event_stream()
    close_events = [item for item in stream if item[2] == "COUNTER_WINDOW_CLOSE"]
    assert close_events
    assert close_events[-1][4]["reason"] == "executed"


def test_counter_emits_explicit_replay_debug_events() -> None:
    context, kernel, defender, _pursuer = _open_counter_window()
    kernel._try_execute_counter(context=context, attacker=defender)

    event_types = [event.event_type for event in context.events]

    assert CombatV2EventType.COUNTER_WINDOW_OPENED in event_types
    assert CombatV2EventType.COUNTER_ATTACK_START in event_types
    assert CombatV2EventType.COUNTER_ATTACK in event_types
    assert any(
        event_type
        in {
            CombatV2EventType.COUNTER_DAMAGE,
            CombatV2EventType.COUNTER_MISS,
            CombatV2EventType.COUNTER_DODGE,
        }
        for event_type in event_types
    )


def test_counter_window_opens_for_guarding_defender_pressured_by_chase() -> None:
    context, kernel = _counter_context()
    defender = context.combatants_by_id["a0"]
    pursuer = context.combatants_by_id["b0"]
    defender.ai_state = "guarding"

    kernel._maybe_open_counter_window(
        context=context,
        defender=defender,
        pursuer=pursuer,
        distance_pre_tick=260,
        distance_post_move=120,
        reaction_to_seq=222,
        movement_reason="engage",
        intent_reason="target_outside_melee_range_no_ranged_action",
    )

    assert defender.counter_window_active is True
    assert any(event.event_type == CombatV2EventType.COUNTER_WINDOW_OPENED for event in context.events)
