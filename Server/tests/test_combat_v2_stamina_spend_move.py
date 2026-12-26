from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.simulation_kernel import run_battle
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def test_movement_spends_stamina_by_distance() -> None:
    a = _participant(
        combatant_id="a0",
        team_id="a",
        hero_id=1,
        user_id=1,
        role="STRIKER",
        spawn_x_cm=0,
        spawn_z_cm=0,
        move_speed_cm_per_tick=120,
        basic_attack_range_cm=120,
        preferred_range_cm=120,
    )
    b = _participant(
        combatant_id="b0",
        team_id="b",
        hero_id=2,
        user_id=2,
        role="VANGUARD",
        spawn_x_cm=700,
        spawn_z_cm=0,
        basic_attack_range_cm=120,
    )
    result = run_battle(
        _initial_state(battle_uuid="stamina-move", seed_fingerprint="stamina-move-seed", participants=[a, b]),
        max_ticks=1,
        enable_decision_trace=True,
    )

    move_spend = [
        event for event in result.events
        if event.event_type == CombatV2EventType.STAMINA_SPENT and str(event.payload.get("reason", "")).startswith("move_")
    ]
    assert move_spend
    assert move_spend[0].payload["amount"] >= 1
