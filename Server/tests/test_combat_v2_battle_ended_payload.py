"""BATTLE_ENDED payload fields for persistence and inspection."""

from __future__ import annotations

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.phase8d_realistic_fixture import build_phase8d_realistic_1v1_initial_state
from app.services.combat_v2.simulation_kernel import run_battle


def _ended_payload(result):
    ended = [e for e in result.events if e.event_type == CombatV2EventType.BATTLE_ENDED]
    assert ended
    return ended[-1].payload


def test_battle_ended_elimination_includes_core_fields() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="be-end-elim", seed_fingerprint="be-end-elim-seed")
    result = run_battle(state, max_ticks=800, enable_decision_trace=False)
    pl = _ended_payload(result)
    for key in (
        "end_reason",
        "max_ticks",
        "winner_team",
        "alive_count_by_team",
        "final_hp_by_combatant",
        "final_position_by_combatant",
        "total_ticks",
        "total_events",
        "total_damage_by_team",
    ):
        assert key in pl, f"missing {key}"
    assert pl["end_reason"] == "elimination"
    assert int(pl["total_events"]) == len(result.events)
    assert isinstance(pl["final_hp_by_combatant"], dict)
    assert isinstance(pl["final_position_by_combatant"], dict)


def test_battle_ended_time_limit_includes_end_reason() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="be-end-tl", seed_fingerprint="be-end-tl-seed")
    result = run_battle(state, max_ticks=80, enable_decision_trace=False)
    pl = _ended_payload(result)
    assert pl["end_reason"] == "time_limit"
    assert pl["max_ticks"] == 80
    assert int(pl["total_ticks"]) <= 80
    assert int(pl["total_events"]) >= 1
