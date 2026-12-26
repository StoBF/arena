"""Phase 8C: backpedal budget, cooldown, re-engage, pressure, trace summary."""

from __future__ import annotations

from app.services.combat_v2.backpedal_engagement import (
    ANTI_STALL_DAMAGE_PRESSURE_TICKS,
    ANTI_STALL_DAMAGE_REENGAGE_TICKS,
    BACKPEDAL_COOLDOWN_TICKS,
    BACKPEDAL_MAX_BONUS_TICKS,
    BACKPEDAL_WINDOW_TICKS,
    evaluate_backpedal_bonus,
    note_backpedal_bonus_tick,
    should_force_reengage_approach,
    should_pressure_chase_target,
    sync_backpedal_window,
)
from app.services.combat_v2.phase8d_realistic_fixture import build_phase8d_realistic_1v1_initial_state
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import run_battle
from tests.test_combat_v2_movement_runtime import _initial_state, _participant


def _ctx(battle_uuid: str, *, enable_decision_trace: bool = False) -> SimulationContext:
    state = _initial_state(
        battle_uuid=battle_uuid,
        seed_fingerprint=f"{battle_uuid}-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="STRIKER",
                spawn_x_cm=-300,
                spawn_z_cm=0,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="STRIKER",
                spawn_x_cm=300,
                spawn_z_cm=0,
            ),
        ],
    )
    return SimulationContext.from_initial_state(state, enable_decision_trace=enable_decision_trace)


def test_backpedal_bonus_stops_after_budget() -> None:
    ctx = _ctx("p8c-budget")
    a = ctx.combatants_by_id["a0"]
    # One bonus tick per sim tick so cooldown ends before the 80-tick window rolls.
    for tick in range(BACKPEDAL_MAX_BONUS_TICKS):
        sync_backpedal_window(combatant=a, tick=tick)
        ok, _reason = evaluate_backpedal_bonus(
            combatant=a,
            tick=tick,
            moved_away=True,
            blocked=False,
            actual_move_delta_cm=30,
        )
        assert ok is True
        note_backpedal_bonus_tick(combatant=a, tick=tick)
    assert int(a.backpedal_ticks_used_current_window) == BACKPEDAL_MAX_BONUS_TICKS
    last_tick = BACKPEDAL_MAX_BONUS_TICKS - 1
    cd_until = last_tick + BACKPEDAL_COOLDOWN_TICKS
    # Same tick as last note: cooldown arms immediately.
    sync_backpedal_window(combatant=a, tick=last_tick)
    ok_same, reason_same = evaluate_backpedal_bonus(
        combatant=a,
        tick=last_tick,
        moved_away=True,
        blocked=False,
        actual_move_delta_cm=30,
    )
    assert ok_same is False
    assert reason_same == "backpedal_cooldown"
    # After cooldown, budget is still exhausted until the window resets.
    post_cd = cd_until + 1
    sync_backpedal_window(combatant=a, tick=post_cd)
    ok_after, reason = evaluate_backpedal_bonus(
        combatant=a,
        tick=post_cd,
        moved_away=True,
        blocked=False,
        actual_move_delta_cm=30,
    )
    assert ok_after is False
    assert reason == "backpedal_budget_exhausted"


def test_backpedal_cooldown_blocks_reactivation() -> None:
    ctx = _ctx("p8c-cooldown")
    a = ctx.combatants_by_id["a0"]
    tick = 0
    for _ in range(BACKPEDAL_MAX_BONUS_TICKS):
        sync_backpedal_window(combatant=a, tick=tick)
        ok, _ = evaluate_backpedal_bonus(
            combatant=a,
            tick=tick,
            moved_away=True,
            blocked=False,
            actual_move_delta_cm=20,
        )
        assert ok is True
        note_backpedal_bonus_tick(combatant=a, tick=tick)
    assert int(a.backpedal_cooldown_until_tick) == tick + BACKPEDAL_COOLDOWN_TICKS
    mid = int(a.backpedal_cooldown_until_tick) - 1
    ok_mid, reason = evaluate_backpedal_bonus(
        combatant=a,
        tick=mid,
        moved_away=True,
        blocked=False,
        actual_move_delta_cm=20,
    )
    assert ok_mid is False
    assert reason == "backpedal_cooldown"
    # Same window still has exhausted budget until the window rolls; advance tick past window end.
    window_end = int(a.backpedal_window_started_tick) + BACKPEDAL_WINDOW_TICKS
    sync_backpedal_window(combatant=a, tick=window_end)
    ok_late, _ = evaluate_backpedal_bonus(
        combatant=a,
        tick=window_end,
        moved_away=True,
        blocked=False,
        actual_move_delta_cm=20,
    )
    assert ok_late is True


def test_manual_trace_preserves_backpedal_budget_end_metadata() -> None:
    """Regression: the kernel's exhausted-budget trace call must not crash."""

    ctx = _ctx("p8c-budget-trace", enable_decision_trace=True)
    actor = ctx.combatants_by_id["a0"]

    ctx.record_decision_trace(
        actor=actor,
        event_type="DECISION",
        reason="backpedal_blocked_budget",
        backpedal=True,
        backpedal_bonus_active=False,
        backpedal_ticks_remaining=0,
        backpedal_cooldown_until_tick=65,
        backpedal_forced_end_reason="backpedal_budget_exhausted",
    )

    assert ctx.decision_trace is not None
    row = ctx.decision_trace.rows[-1]
    assert row.backpedal is True
    assert row.backpedal_ticks_remaining == 0
    assert row.backpedal_cooldown_until_tick == 65
    assert row.backpedal_forced_end_reason == "backpedal_budget_exhausted"


def test_backpedal_blocked_cancels_bonus() -> None:
    ctx = _ctx("p8c-block")
    a = ctx.combatants_by_id["a0"]
    sync_backpedal_window(combatant=a, tick=0)
    ok, reason = evaluate_backpedal_bonus(
        combatant=a,
        tick=0,
        moved_away=False,
        blocked=True,
        actual_move_delta_cm=0,
    )
    assert ok is False
    assert reason == "backpedal_blocked"


def test_anti_stall_pressure_without_target_backpedaling() -> None:
    ctx = _ctx("p8c-antistall-pressure")
    a = ctx.combatants_by_id["a0"]
    b = ctx.combatants_by_id["b0"]
    a.target_visible = True
    b.is_backpedaling = False
    a.ticks_without_damage = int(ANTI_STALL_DAMAGE_PRESSURE_TICKS) + 50
    a.position_x_cm = 0
    a.position_z_cm = 0
    b.position_x_cm = 800
    b.position_z_cm = 0
    assert should_pressure_chase_target(combatant=a, target=b) is True


def test_anti_stall_reengage_when_far_and_no_damage() -> None:
    ctx = _ctx("p8c-antistall-reengage")
    a = ctx.combatants_by_id["a0"]
    b = ctx.combatants_by_id["b0"]
    a.target_visible = True
    a.continuous_retreat_ticks = 0
    b.continuous_retreat_ticks = 0
    a.ticks_without_damage = int(ANTI_STALL_DAMAGE_REENGAGE_TICKS) + 10
    a.position_x_cm = 0
    a.position_z_cm = 0
    b.position_x_cm = 900
    b.position_z_cm = 0
    forced, reason = should_force_reengage_approach(combatant=a, target=b)
    assert forced is True
    assert reason == "reengage_anti_stall_no_damage"


def test_both_retreating_forces_deterministic_reengage() -> None:
    ctx = _ctx("p8c-stalemate")
    a = ctx.combatants_by_id["a0"]
    b = ctx.combatants_by_id["b0"]
    a.continuous_retreat_ticks = 20
    b.continuous_retreat_ticks = 20
    a.target_visible = True
    b.target_visible = True
    forced_a, ra = should_force_reengage_approach(combatant=a, target=b)
    forced_b, rb = should_force_reengage_approach(combatant=b, target=a)
    assert forced_a is True
    assert forced_b is False
    assert ra == "reengage_both_retreating"
    assert rb is None


def test_pressure_when_target_backpedals_and_speed_gte() -> None:
    ctx = _ctx("p8c-pressure")
    a = ctx.combatants_by_id["a0"]
    b = ctx.combatants_by_id["b0"]
    b.is_backpedaling = True
    assert should_pressure_chase_target(combatant=a, target=b) is True


def test_representative_1v1_elimination_before_max_ticks() -> None:
    state = build_phase8d_realistic_1v1_initial_state(
        battle_uuid="p8c-resolve-realistic",
        seed_fingerprint="p8c-resolve-realistic-seed",
    )
    result = run_battle(state, max_ticks=600, enable_decision_trace=True)
    assert result.end_reason == "elimination"
    assert result.total_ticks < 600
    assert result.total_ticks > 30
    assert result.decision_trace is not None
    summary = result.decision_trace.summary()
    assert "end_reason" in summary
    assert summary["end_reason"] == "elimination"
    assert "final_hp_by_combatant" in summary
    assert isinstance(summary["final_hp_by_combatant"], dict)
    assert summary["time_limit_reached"] is False
    assert summary.get("first_damage_tick") is not None


def test_trace_summary_deterministic_twice() -> None:
    state = _initial_state(
        battle_uuid="p8c-determinism",
        seed_fingerprint="p8c-determinism-seed",
        participants=[
            _participant(
                combatant_id="a0",
                team_id="a",
                hero_id=1,
                user_id=1,
                role="STRIKER",
                spawn_x_cm=-300,
                spawn_z_cm=0,
                attack_power=80,
            ),
            _participant(
                combatant_id="b0",
                team_id="b",
                hero_id=2,
                user_id=2,
                role="STRIKER",
                spawn_x_cm=300,
                spawn_z_cm=0,
                max_hp=120,
            ),
        ],
    )
    first = run_battle(state, max_ticks=400, enable_decision_trace=True)
    second = run_battle(state, max_ticks=400, enable_decision_trace=True)
    assert first.decision_trace is not None
    assert second.decision_trace is not None
    assert first.decision_trace.summary() == second.decision_trace.summary()
