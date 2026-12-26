from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stamina_runtime import apply_stamina_regen_for_tick
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def test_idle_restores_stamina_after_delay_and_clamps_to_max() -> None:
    actor = _participant(combatant_id="a0", team_id="a", hero_id=1, user_id=1, role="STRIKER")
    state = _initial_state(battle_uuid="stamina-idle-regen", seed_fingerprint="stamina-idle-regen-seed", participants=[actor])
    context = SimulationContext.from_initial_state(state, enable_decision_trace=True)
    runtime = context.combatants_by_id["a0"]
    runtime.stamina = 99.5
    runtime.stamina_regen_blocked_until_tick = 2
    context.current_tick = 1

    assert apply_stamina_regen_for_tick(context=context, combatant=runtime) is None

    context.current_tick = 2
    change = apply_stamina_regen_for_tick(context=context, combatant=runtime)

    assert change is not None
    assert runtime.stamina == 100
    assert any(event.event_type == CombatV2EventType.STAMINA_RESTORED for event in context.events)
