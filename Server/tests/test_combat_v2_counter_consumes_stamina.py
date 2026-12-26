from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.counter_runtime import COUNTER_COST
from tests.test_combat_v2_counter_attack_executes import _open_counter_window


def test_counter_consumes_stamina() -> None:
    context, kernel, defender, _pursuer = _open_counter_window()
    before = float(defender.stamina)

    kernel._try_execute_counter(context=context, attacker=defender)

    assert defender.stamina == before - COUNTER_COST
    spent = [
        event
        for event in context.events
        if event.event_type == CombatV2EventType.STAMINA_SPENT
        and event.actor_combatant_id == defender.snapshot.combatant_id
        and event.payload.get("counter") is True
    ]
    assert spent
    assert spent[-1].payload["reason"] == "counter_punch"
