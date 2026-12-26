"""Run a deterministic Combat V2 decision trace fixture for local debugging."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

SERVER_DIR = Path(__file__).resolve().parents[1]
if str(SERVER_DIR) not in sys.path:
    sys.path.insert(0, str(SERVER_DIR))

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.phase8d_realistic_fixture import build_phase8d_realistic_1v1_initial_state
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_kernel import run_battle
from app.services.combat_v2.stat_formulas import BASIC_MELEE_ATTACK_RANGE_CM


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a developer-only Combat V2 decision trace.")
    parser.add_argument(
        "--fixture",
        default="phase8_1v1_search",
        choices=["phase8_1v1_search", "phase8d_realistic_1v1"],
    )
    parser.add_argument("--max-rows", type=int, default=300)
    parser.add_argument("--format", choices=["debug_table", "markdown", "csv", "json"], default="debug_table")
    parser.add_argument("--output", default=None)
    parser.add_argument("--max-ticks", type=int, default=1200)
    parser.add_argument(
        "--until",
        choices=["max_ticks", "first_contact", "first_damage", "battle_end"],
        default="max_ticks",
    )
    parser.add_argument("--compact", action="store_true", help="Use compact debug table columns.")
    parser.add_argument("--include-position", action="store_true", help="Use rich debug table columns including position/path/blocker diagnostics.")
    args = parser.parse_args()

    initial = _fixture_initial_state(str(args.fixture))
    result = run_battle(
        initial,
        max_ticks=max(1, int(args.max_ticks)),
        enable_decision_trace=True,
    )
    trace = result.decision_trace
    if trace is None:
        raise RuntimeError("Decision trace was not enabled.")

    if args.until == "first_contact":
        _trim_trace_to_first_event(trace, {"TARGET_SPOTTED", "TARGET_REVEALED"})
    elif args.until == "first_damage":
        _trim_trace_to_first_event(trace, {"DAMAGE"})
    elif args.until == "battle_end":
        _trim_trace_to_first_event(trace, {"BATTLE_ENDED"})

    if args.format == "csv":
        text = trace.to_csv_text()
    elif args.format == "json":
        text = json.dumps(trace.to_dict(), indent=2, sort_keys=True)
    elif args.format == "markdown":
        text = trace.to_markdown_table(max_rows=max(1, int(args.max_rows)))
    else:
        compact = bool(args.compact and not args.include_position)
        text = trace.to_debug_table(max_rows=max(1, int(args.max_rows)), compact=compact)

    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(text, encoding="utf-8")
        print(f"[combat_v2_trace] wrote {output_path}")
    else:
        print(text)
    summary = trace.summary()
    summary_out = dict(summary)
    summary_out["fixture_name"] = str(args.fixture)
    summary_out["max_ticks"] = int(args.max_ticks)
    print("\nSummary:")
    print(json.dumps(summary_out, indent=2, sort_keys=True))
    return 0


def _fixture_initial_state(fixture: str) -> InitialBattleState:
    if fixture == "phase8d_realistic_1v1":
        return build_phase8d_realistic_1v1_initial_state()
    return _phase8_1v1_search_fixture()


def _trim_trace_to_first_event(trace, event_types: set[str]) -> None:
    for row in trace.rows:
        if row.event_type in event_types:
            end_tick = int(row.tick)
            trace.rows = [candidate for candidate in trace.rows if int(candidate.tick) <= end_tick]
            return


def _phase8_1v1_search_fixture() -> InitialBattleState:
    participants = [
        _participant(
            combatant_id="a-0-hero-3",
            team_id="a",
            hero_id=3,
            user_id=1001,
            spawn_x_cm=-2100,
            spawn_z_cm=0,
            vision_base=1,
        ),
        _participant(
            combatant_id="b-0-hero-7",
            team_id="b",
            hero_id=7,
            user_id=1002,
            spawn_x_cm=2100,
            spawn_z_cm=0,
            vision_base=1,
        ),
    ]
    return InitialBattleState(
        battle_uuid="trace-phase8-1v1-search",
        room_id=1,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_decision_trace",
        snapshot_checksum="trace-phase8-1v1-search",
        seed_fingerprint="trace-phase8-1v1-search",
        team_a_user_ids=[1001],
        team_b_user_ids=[1002],
        team_directives={"a": {}, "b": {}},
        participants=participants,
        build_warnings=[],
        trace_fixture_name="phase8_1v1_search",
    )


def _participant(
    *,
    combatant_id: str,
    team_id: str,
    hero_id: int,
    user_id: int,
    spawn_x_cm: int,
    spawn_z_cm: int,
    vision_base: int,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,  # type: ignore[arg-type]
        slot_index=0,
        display_name=combatant_id,
        primary_role="STRIKER",
        secondary_role=None,
        health_base=220,
        stamina_base=120,
        defense_base=8,
        vision_base=vision_base,
        speed_base=20,
        agility_base=20,
        luck_base=5,
        willpower_base=10,
        equipment_bonus={},
        perk_bonus={},
        max_hp=220,
        starting_hp=220,
        starting_stamina=120,
        accuracy=140,
        evasion=20,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=18,
        move_speed_cm_per_tick=60,
        basic_attack_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        basic_attack_interval_ticks=8,
        preferred_range_cm=BASIC_MELEE_ATTACK_RANGE_CM,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=spawn_z_cm,
        spawn_facing_deg=0 if team_id == "a" else 180,
        order_stance="attack",
        order_primary_action="basic_attack",
        order_primary_target=None,
        order_fallback_rule=None,
        order_reactive_trigger=None,
        team_directive={},
        trust_by_ally_combatant_id={},
        tag_codes=[],
        passive_modifiers={},
        skills=[],
    )


if __name__ == "__main__":
    raise SystemExit(main())
