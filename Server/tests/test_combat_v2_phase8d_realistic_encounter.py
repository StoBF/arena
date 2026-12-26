"""Phase 8D: realistic encounter fixture, search convergence, trace gates."""

from __future__ import annotations

import json

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.phase8d_realistic_fixture import build_phase8d_realistic_1v1_initial_state
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle


def _events_of_type(events, event_type: CombatV2EventType):
    return [e for e in events if e.event_type == event_type]


def test_phase8d_not_visible_at_tick_zero() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="p8d-vis", seed_fingerprint="p8d-vis-seed")
    ctx = SimulationContext.from_initial_state(state)
    ctx.perception_runtime.update_all(ctx)
    for c in ctx.combatants_by_id.values():
        assert c.target_visible is False
        assert not ctx.perception_runtime.visible_enemy_ids_for(c)


def test_phase8d_selects_search_points() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="p8d-search", seed_fingerprint="p8d-search-seed")
    result = run_battle(state, max_ticks=80, enable_decision_trace=True)
    selected = _events_of_type(result.events, CombatV2EventType.SEARCH_POINT_SELECTED)
    assert len(selected) >= 1


def test_target_spotted_before_damage() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="p8d-order", seed_fingerprint="p8d-order-seed")
    result = run_battle(state, max_ticks=600, enable_decision_trace=True)
    trace = result.decision_trace
    assert trace is not None
    ticks_spot = [int(r.tick) for r in trace.rows if r.event_type in {"TARGET_SPOTTED", "TARGET_REVEALED"}]
    ticks_damage = [int(r.tick) for r in trace.rows if r.event_type == "DAMAGE" and r.tick is not None]
    assert ticks_spot, "expected TARGET_SPOTTED/REVEALED"
    assert ticks_damage, "expected DAMAGE"
    assert min(ticks_spot) < min(ticks_damage)


def test_first_contact_not_tick_zero() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="p8d-fc", seed_fingerprint="p8d-fc-seed")
    result = run_battle(state, max_ticks=600, enable_decision_trace=True)
    trace = result.decision_trace
    assert trace is not None
    s = trace.summary()
    fc = s.get("first_contact_tick")
    assert fc is not None and int(fc) > 0


def test_first_damage_tick_not_null_no_damage_time_limit_gate() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="p8d-dmg", seed_fingerprint="p8d-dmg-seed")
    result = run_battle(state, max_ticks=600, enable_decision_trace=True)
    trace = result.decision_trace
    assert trace is not None
    s = trace.summary()
    assert s.get("first_damage_tick") is not None
    assert s.get("no_damage_time_limit") is False
    ended = [e for e in result.events if e.event_type == CombatV2EventType.BATTLE_ENDED]
    assert ended
    pl = ended[-1].payload or {}
    assert pl.get("first_damage_tick") is not None
    assert pl.get("no_damage_time_limit") is False


def test_no_tick_one_elimination() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="p8d-one", seed_fingerprint="p8d-one-seed")
    result = run_battle(state, max_ticks=5, enable_decision_trace=False)
    assert result.total_ticks > 1 or result.end_reason != "elimination"


def test_meaningful_end_elimination_or_timed_with_damage() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="p8d-end", seed_fingerprint="p8d-end-seed")
    result = run_battle(state, max_ticks=1200, enable_decision_trace=True)
    trace = result.decision_trace
    assert trace is not None
    s = trace.summary()
    if result.end_reason == "elimination":
        assert result.total_ticks < 1200
    else:
        assert result.end_reason == "time_limit"
        assert int(sum((s.get("total_damage_by_team") or {}).values())) > 0


def test_backpedal_bonus_bounded_soft_gate() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="p8d-bp", seed_fingerprint="p8d-bp-seed")
    result = run_battle(state, max_ticks=600, enable_decision_trace=True)
    trace = result.decision_trace
    assert trace is not None
    s = trace.summary()
    bonus = s.get("backpedal_bonus_ticks_by_combatant") or {}
    for _cid, n in bonus.items():
        assert int(n) <= 120, f"backpedal bonus ticks diagnostic: {json.dumps(s, indent=2)}"


def test_deterministic_summary_twice() -> None:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="p8d-det", seed_fingerprint="p8d-det-seed")
    a = run_battle(state, max_ticks=400, enable_decision_trace=True)
    b = run_battle(state, max_ticks=400, enable_decision_trace=True)
    assert a.decision_trace and b.decision_trace
    assert a.decision_trace.summary() == b.decision_trace.summary()
    assert [e.model_dump(mode="json") for e in a.events] == [e.model_dump(mode="json") for e in b.events]


def test_search_hidden_enemy_not_used_as_initial_search_target() -> None:
    """Search may use last_known only after spotting; at battle start no last_known for fresh duel."""
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid="p8d-lk", seed_fingerprint="p8d-lk-seed")
    ctx = SimulationContext.from_initial_state(state)
    a = ctx.combatants_by_id["a-0-hero-11"]
    ctx.perception_runtime.update_all(ctx)
    assert not dict(a.perception_state or {}).get("last_known_enemy_positions")
