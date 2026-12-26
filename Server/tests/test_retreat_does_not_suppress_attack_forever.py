from app.services.combat_v2.simulation_kernel import run_battle
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def test_retreat_does_not_suppress_ready_basic_attack_for_100_ticks() -> None:
    initial_state = _initial_state(
        battle_uuid="patch2-ready-attack-not-suppressed-forever",
        seed_fingerprint="patch2-ready-attack-not-suppressed-forever-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="SUPPORT",
                max_hp=100,
                starting_hp=20,
                spawn_x_cm=0,
                spawn_z_cm=0,
                basic_attack_range_cm=220,
                preferred_range_cm=220,
                move_speed_cm_per_tick=40,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="VANGUARD",
                spawn_x_cm=90,
                spawn_z_cm=0,
                basic_attack_range_cm=220,
                preferred_range_cm=220,
                move_speed_cm_per_tick=40,
            ),
        ],
    )

    result = run_battle(initial_state, max_ticks=180, enable_decision_trace=True)
    rows = result.decision_trace.to_dict()["rows"]
    max_ready_suppressed = 0
    current = 0
    for row in rows:
        suppressed_basic = any(
            item.get("action") == "basic_attack"
            for item in row.get("suppressed_actions") or []
        )
        if row.get("actor") == "a0" and row.get("combat_action_ready") is True and suppressed_basic:
            current += 1
            max_ready_suppressed = max(max_ready_suppressed, current)
        elif row.get("actor") == "a0":
            current = 0

    assert max_ready_suppressed < 100
