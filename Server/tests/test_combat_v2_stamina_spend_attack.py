from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.simulation_kernel import run_battle
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def _close_state(*, stamina: int = 100):
    a = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        role="STRIKER",
        spawn_x_cm=0,
        spawn_z_cm=0,
        basic_attack_range_cm=180,
    ).model_copy(update={"stamina_base": stamina, "starting_stamina": stamina})
    b = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        role="VANGUARD",
        spawn_x_cm=100,
        spawn_z_cm=0,
        basic_attack_range_cm=180,
    )
    return _initial_state(battle_uuid="stamina-attack", seed_fingerprint="stamina-attack-seed", participants=[a, b])


def test_basic_attack_spends_stamina_and_emits_event() -> None:
    result = run_battle(_close_state(), max_ticks=1, enable_decision_trace=True)
    spent = [
        event for event in result.events
        if event.event_type == CombatV2EventType.STAMINA_SPENT and str(event.payload.get("reason", "")).startswith("basic_attack_")
    ]

    assert spent
    assert spent[0].payload["before"] > spent[0].payload["after"]
    assert spent[0].payload["amount"] > 0
    assert 0 <= result.final_combatant_states[0]["stamina"] <= 100


def test_deterministic_seed_gives_deterministic_stamina_timeline() -> None:
    first = run_battle(_close_state(), max_ticks=20, enable_decision_trace=True)
    second = run_battle(_close_state(), max_ticks=20, enable_decision_trace=True)

    first_timeline = [
        (event.tick, event.actor_combatant_id, event.event_type.value, event.payload)
        for event in first.events
        if event.event_type in {CombatV2EventType.STAMINA_SPENT, CombatV2EventType.STAMINA_RESTORED}
    ]
    second_timeline = [
        (event.tick, event.actor_combatant_id, event.event_type.value, event.payload)
        for event in second.events
        if event.event_type in {CombatV2EventType.STAMINA_SPENT, CombatV2EventType.STAMINA_RESTORED}
    ]
    assert first_timeline == second_timeline
