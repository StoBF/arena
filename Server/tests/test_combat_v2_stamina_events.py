from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stamina_runtime import restore_stamina, spend_stamina
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def test_stamina_spent_and_restored_events_have_replay_payload() -> None:
    actor = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="STRIKER")
    state = _initial_state(battle_uuid="stamina-events", seed_fingerprint="stamina-events-seed", participants=[actor])
    context = SimulationContext.from_initial_state(state, enable_decision_trace=True)
    runtime = context.combatants_by_id["a0"]

    spend_stamina(context=context, combatant=runtime, amount=7, reason="basic_attack_cross")
    restore_stamina(context=context, combatant=runtime, amount=3, reason="idle")

    spent = next(event for event in context.events if event.event_type == CombatV2EventType.STAMINA_SPENT)
    restored = next(event for event in context.events if event.event_type == CombatV2EventType.STAMINA_RESTORED)
    assert spent.payload["before"] == 100
    assert spent.payload["after"] == 93
    assert spent.payload["reason"] == "basic_attack_cross"
    assert restored.payload["before"] == 93
    assert restored.payload["after"] == 96
    assert restored.payload["reason"] == "idle"
