"""Bounded deterministic Phase 8d engagement/liveness validation matrix.

The test deliberately uses the production simulation limits and preserves every
fixture/seed identity.  Compact metrics are retained for all battles; detailed
decision traces and replay payloads are written only for suspicious outcomes.
"""

from __future__ import annotations

import csv
import json
import math
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Callable

import pytest

from app.schemas.combat_v2_events import CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.combat_trace_export import build_combat_v2_battle_trace_payload
from app.services.combat_v2.phase8d_realistic_fixture import build_phase8d_realistic_1v1_initial_state
from app.services.combat_v2.runtime_models import CombatantSnapshot, CompiledEffect, CompiledSkill
from app.services.combat_v2.simulation_kernel import SimulationResult, run_battle


# A serial 200+100 smoke measured at roughly three hours in this environment
# (17.8 s/1v1 and 68.3 s/5v5 after fixture correction). Keep the largest batch
# that remains suitable for repeated full-suite execution: every archetype is
# represented by two preserved seeds.
ONE_V_ONE_SEEDS = tuple(f"phase8d-1v1-{index:03d}" for index in range(2))
FIVE_V_FIVE_SEEDS = tuple(f"phase8d-5v5-{index:03d}" for index in range(2))
MAX_1V1_TICKS = 1200
MAX_5V5_TICKS = 1800
# Existing regression_scenarios.py treats a 300-tick movement/no-damage run as
# a stall. Search/backpedal urgency activates much earlier (90/140 ticks).
EXCESSIVE_PROGRESS_GAP_TICKS = 300
MEANINGFUL_MOVE_CM = 4  # production BACKPEDAL_MIN_MOVE_DELTA_CM

ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "test-results" / "phase2-liveness"


@pytest.mark.timeout(3600)
def test_phase8d_deterministic_liveness_matrix() -> None:
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    (ARTIFACT_DIR / "traces").mkdir(exist_ok=True)
    (ARTIFACT_DIR / "replays").mkdir(exist_ok=True)
    (ARTIFACT_DIR / "timelines").mkdir(exist_ok=True)

    metrics: list[dict[str, Any]] = []
    suspicious: list[dict[str, Any]] = []
    cases: list[tuple[str, str, Callable[[str, str], InitialBattleState], int]] = []
    cases.extend(("one_v_one", seed, builder, MAX_1V1_TICKS) for _, builder in _one_v_one_fixtures() for seed in ONE_V_ONE_SEEDS)
    cases.extend(("five_v_five", seed, builder, MAX_5V5_TICKS) for _, builder in _five_v_five_fixtures() for seed in FIVE_V_FIVE_SEEDS)

    for mode, seed, builder, max_ticks in cases:
        fixture = builder.__name__.removeprefix("_build_")
        state = builder(seed, f"phase2-liveness-{mode}-{fixture}-{seed}")
        (ARTIFACT_DIR / "current-case.json").write_text(
            json.dumps({"mode": mode, "fixture": fixture, "seed": seed, "battle_uuid": state.battle_uuid}, indent=2),
            encoding="utf-8",
        )
        started = time.perf_counter()
        result = run_battle(state, max_ticks=max_ticks, enable_decision_trace=False)
        row = _metrics(state, result, fixture=fixture, seed=seed, elapsed=time.perf_counter() - started)
        reasons = _suspicious_reasons(row, max_ticks=max_ticks)
        row["suspicious_reasons"] = reasons
        metrics.append(row)
        if reasons:
            # Detailed traces are intentionally retained only for suspicious
            # seeds; keeping them for all 300 battles makes the gate unsuitable
            # for the regular regression suite.
            traced = run_battle(state, max_ticks=max_ticks, enable_decision_trace=True)
            rerun = run_battle(state, max_ticks=max_ticks, enable_decision_trace=False)
            deterministic = _semantic_result(result) == _semantic_result(rerun)
            if not deterministic:
                reasons.append("SEMANTIC_NONDETERMINISM")
            item = {
                "mode": mode,
                "fixture": fixture,
                "seed": seed,
                "battle_uuid": state.battle_uuid,
                "reasons": sorted(set(reasons)),
                "semantic_determinism": deterministic,
                "first_suspicious_tick": _first_suspicious_tick(result),
            }
            suspicious.append(item)
            _write_diagnostics(state, traced, item)

    _write_matrix_artifacts(metrics, suspicious)
    mode_counts = Counter(row["mode"] for row in metrics)
    assert mode_counts == {"one_v_one": 20, "five_v_five": 10}
    assert not suspicious, f"Phase 8d suspicious liveness seeds: {json.dumps(suspicious, sort_keys=True)}"


def _effect(power: int) -> CompiledEffect:
    return CompiledEffect(effect_row_id=power, effect_type="damage", effect_target="health", magnitude=float(power))


def _ranged_skill(code: str, *, power: int = 24, range_cm: int = 1050, cooldown: int = 24) -> CompiledSkill:
    identity = 1000 + sum(ord(char) for char in code)
    return CompiledSkill(
        skill_instance_id=identity,
        catalog_skill_id=identity + 10000,
        skill_code=code,
        name=code,
        family="combat",
        source_type="phase8d_liveness_matrix",
        target_type="SINGLE",
        target_team="ENEMY",
        cast_type="INSTANT",
        cooldown_ticks=cooldown,
        stamina_cost=12,
        range_cm=range_cm,
        base_power=power,
        effects=[_effect(power)],
        metadata={"uses_projectile": True, "projectile_speed_cm_per_tick": 180},
    )


def _base_pair(seed: str, battle_uuid: str) -> tuple[InitialBattleState, CombatantSnapshot, CombatantSnapshot]:
    state = build_phase8d_realistic_1v1_initial_state(battle_uuid=battle_uuid, seed_fingerprint=seed)
    return state, state.participants[0], state.participants[1]


def _state_from_pair(state: InitialBattleState, a: CombatantSnapshot, b: CombatantSnapshot) -> InitialBattleState:
    return state.model_copy(update={"participants": [a, b], "sim_version": "combat_v2_phase8d_liveness_matrix"})


def _build_melee_vs_melee(seed: str, battle_uuid: str) -> InitialBattleState:
    state, a, b = _base_pair(seed, battle_uuid)
    return _state_from_pair(state, a, b)


def _build_fast_vs_slow(seed: str, battle_uuid: str) -> InitialBattleState:
    state, a, b = _base_pair(seed, battle_uuid)
    return _state_from_pair(state, a.model_copy(update={"speed_base": 25, "move_speed_cm_per_tick": 82}), b.model_copy(update={"speed_base": 12, "move_speed_cm_per_tick": 52, "primary_role": "VANGUARD", "max_hp": 440, "starting_hp": 440, "health_base": 440}))


def _build_high_vs_low_stamina(seed: str, battle_uuid: str) -> InitialBattleState:
    state, a, b = _base_pair(seed, battle_uuid)
    return _state_from_pair(state, a.model_copy(update={"stamina_base": 180, "starting_stamina": 180}), b.model_copy(update={"stamina_base": 70, "starting_stamina": 22}))


def _build_low_accuracy_vs_evasion(seed: str, battle_uuid: str) -> InitialBattleState:
    state, a, b = _base_pair(seed, battle_uuid)
    return _state_from_pair(state, a.model_copy(update={"accuracy": 82, "attack_power": 34}), b.model_copy(update={"evasion": 68, "accuracy": 118}))


def _build_tank_vs_striker(seed: str, battle_uuid: str) -> InitialBattleState:
    state, a, b = _base_pair(seed, battle_uuid)
    tank = a.model_copy(update={"primary_role": "VANGUARD", "max_hp": 520, "starting_hp": 520, "health_base": 520, "defense_base": 72, "attack_power": 22})
    return _state_from_pair(state, tank, b.model_copy(update={"attack_power": 36, "speed_base": 22, "move_speed_cm_per_tick": 74}))


def _build_melee_vs_caster(seed: str, battle_uuid: str) -> InitialBattleState:
    state, a, b = _base_pair(seed, battle_uuid)
    caster = b.model_copy(update={"primary_role": "CONTROLLER", "skills": [_ranged_skill("matrix_bolt")], "preferred_range_cm": 850, "attack_power": 22})
    return _state_from_pair(state, a, caster)


def _build_ranged_vs_ranged(seed: str, battle_uuid: str) -> InitialBattleState:
    state, a, b = _base_pair(seed, battle_uuid)
    a = a.model_copy(update={"primary_role": "CONTROLLER", "skills": [_ranged_skill("matrix_arc_a", range_cm=950)], "preferred_range_cm": 780})
    b = b.model_copy(update={"primary_role": "SUPPORT", "skills": [_ranged_skill("matrix_arc_b", power=21, range_cm=1100)], "preferred_range_cm": 900})
    return _state_from_pair(state, a, b)


def _build_low_hp_retreat(seed: str, battle_uuid: str) -> InitialBattleState:
    state, a, b = _base_pair(seed, battle_uuid)
    low = a.model_copy(update={"primary_role": "SUPPORT", "starting_hp": 95, "skills": [_ranged_skill("matrix_support_bolt", power=18)], "preferred_range_cm": 800})
    return _state_from_pair(state, low, b.model_copy(update={"primary_role": "VANGUARD"}))


def _build_central_obstacle(seed: str, battle_uuid: str) -> InitialBattleState:
    state, a, b = _base_pair(seed, battle_uuid)
    a = a.model_copy(update={"spawn_x_cm": -1500, "spawn_z_cm": 0})
    b = b.model_copy(update={"spawn_x_cm": 1500, "spawn_z_cm": 0})
    return _state_from_pair(state, a, b)


def _build_hidden_low_vision(seed: str, battle_uuid: str) -> InitialBattleState:
    state, a, b = _base_pair(seed, battle_uuid)
    return _state_from_pair(state, a.model_copy(update={"vision_base": 3, "vision_range_cm": 720}), b.model_copy(update={"vision_base": 3, "vision_range_cm": 720}))


def _one_v_one_fixtures() -> list[tuple[str, Callable[[str, str], InitialBattleState]]]:
    return [(builder.__name__, builder) for builder in (
        _build_melee_vs_melee, _build_fast_vs_slow, _build_high_vs_low_stamina,
        _build_low_accuracy_vs_evasion, _build_tank_vs_striker, _build_melee_vs_caster,
        _build_ranged_vs_ranged, _build_low_hp_retreat, _build_central_obstacle,
        _build_hidden_low_vision,
    )]


def _five_v_five(seed: str, battle_uuid: str, variant: str) -> InitialBattleState:
    base = build_phase8d_realistic_1v1_initial_state(battle_uuid=battle_uuid, seed_fingerprint=seed)
    participants: list[CombatantSnapshot] = []
    roles = ["VANGUARD", "STRIKER", "CONTROLLER", "SUPPORT", "STRIKER"]
    # Match the established regression-scenario lanes and avoid spawning a
    # combatant directly on the arena's central blocking obstacle.
    lanes = [-1200, -900, -600, 600, 900]
    for team_index, team in enumerate(("a", "b")):
        template = base.participants[team_index]
        for slot, (role, z_cm) in enumerate(zip(roles, lanes)):
            ranged = role in {"CONTROLLER", "SUPPORT"}
            hp = 340 if role == "VANGUARD" else (280 if ranged else 300)
            speed = 16 if role == "VANGUARD" else (18 if ranged else 21)
            stamina = 155 if role == "SUPPORT" else 140
            starting_hp = hp
            if variant == "attrition" and team == "b" and slot in {1, 3}:
                starting_hp = int(hp * 0.42)
            if variant == "speed_tank":
                speed = 25 if team == "a" else 14
                hp = hp if team == "a" else hp + 90
                starting_hp = min(starting_hp, hp)
            vision = 720 if variant == "hidden" else int(template.vision_range_cm)
            skills = [_ranged_skill(f"matrix_{variant}_{team}_{slot}", power=20 + slot, range_cm=900 + slot * 45)] if ranged else []
            participant = template.model_copy(update={
                "combatant_id": f"{team}{slot}", "hero_id": 1000 + team_index * 100 + slot,
                "user_id": 2000 + team_index * 100 + slot, "team_id": team, "slot_index": slot,
                "display_name": f"{team}{slot}-{role.lower()}", "primary_role": role,
                "max_hp": hp, "starting_hp": starting_hp, "health_base": hp,
                "stamina_base": stamina, "starting_stamina": stamina,
                "defense_base": 38 if role == "VANGUARD" else 24,
                "speed_base": speed, "move_speed_cm_per_tick": 58 if role == "VANGUARD" else (64 if ranged else 72),
                "attack_power": 30 if role == "VANGUARD" else 34,
                "accuracy": 126, "evasion": 38 if role == "STRIKER" else 28,
                "preferred_range_cm": 820 if ranged else 130, "skills": skills,
                "vision_base": 3 if variant == "hidden" else 11, "vision_range_cm": vision,
                "spawn_x_cm": -900 if team == "a" else 900, "spawn_z_cm": z_cm,
                "spawn_facing_deg": 0 if team == "a" else 180,
            })
            participants.append(participant)
    return base.model_copy(update={
        "mode": "five_v_five", "participants": participants,
        "team_a_user_ids": [p.user_id for p in participants if p.team_id == "a"],
        "team_b_user_ids": [p.user_id for p in participants if p.team_id == "b"],
        "sim_version": "combat_v2_phase8d_liveness_matrix_5v5",
    })


def _build_balanced_5v5(seed: str, battle_uuid: str) -> InitialBattleState:
    return _five_v_five(seed, battle_uuid, "balanced")


def _build_attrition_5v5(seed: str, battle_uuid: str) -> InitialBattleState:
    return _five_v_five(seed, battle_uuid, "attrition")


def _build_speed_tank_5v5(seed: str, battle_uuid: str) -> InitialBattleState:
    return _five_v_five(seed, battle_uuid, "speed_tank")


def _build_hidden_5v5(seed: str, battle_uuid: str) -> InitialBattleState:
    return _five_v_five(seed, battle_uuid, "hidden")


def _build_hazard_lanes_5v5(seed: str, battle_uuid: str) -> InitialBattleState:
    return _five_v_five(seed, battle_uuid, "hazard_lanes")


def _five_v_five_fixtures() -> list[tuple[str, Callable[[str, str], InitialBattleState]]]:
    return [(builder.__name__, builder) for builder in (
        _build_balanced_5v5, _build_attrition_5v5, _build_speed_tank_5v5,
        _build_hidden_5v5, _build_hazard_lanes_5v5,
    )]


def _event_name(event: Any) -> str:
    return str(event.event_type.value if hasattr(event.event_type, "value") else event.event_type)


def _amount(event: Any) -> int:
    payload = event.payload or {}
    return max(int(payload.get(key, 0) or 0) for key in ("amount", "final_damage", "damage"))


def _max_gap(start: int | None, end: int, ticks: list[int]) -> int | None:
    if start is None:
        return None
    points = sorted({start, end, *(tick for tick in ticks if tick >= start)})
    return max((b - a for a, b in zip(points, points[1:])), default=0)


def _metrics(state: InitialBattleState, result: SimulationResult, *, fixture: str, seed: str, elapsed: float) -> dict[str, Any]:
    counts = Counter(_event_name(event) for event in result.events)
    damage_events = [event for event in result.events if _event_name(event) in {"DAMAGE", "COUNTER_DAMAGE", "HAZARD_DAMAGE"} and _amount(event) > 0]
    damage_by_team: Counter[str] = Counter()
    for event in damage_events:
        actor = next((p for p in state.participants if p.combatant_id == event.actor_combatant_id), None)
        damage_by_team[str(actor.team_id if actor else "environment")] += _amount(event)
    trace = result.decision_trace
    summary = trace.summary() if trace is not None else {}
    rows = trace.rows if trace is not None else []
    positions: defaultdict[str, Counter[tuple[int, int]]] = defaultdict(Counter)
    intent_runs: defaultdict[str, tuple[str, int]] = defaultdict(lambda: ("", 0))
    max_intent_run = 0
    path_failures = 0
    successful_small_moves = 0
    blocked_reasons: Counter[str] = Counter()
    prior_intent: dict[str, str] = {}
    current_run: dict[str, int] = {}
    retreat_flags: dict[str, bool] = {}
    retreat_entries = retreat_exits = backpedal_entries = backpedal_exits = 0
    for row in rows:
        if row.position:
            positions[str(row.actor)][(int(row.position.get("x", 0)), int(row.position.get("z", 0)))] += 1
        intent = str(row.movement_intent or "")
        actor_id = str(row.actor)
        current_run[actor_id] = current_run.get(actor_id, 0) + 1 if prior_intent.get(actor_id) == intent else 1
        prior_intent[actor_id] = intent
        max_intent_run = max(max_intent_run, current_run[actor_id])
        if row.path_found is False:
            path_failures += 1
        if row.path_found is True and 0 <= int(row.actual_move_delta_cm or 0) < MEANINGFUL_MOVE_CM:
            successful_small_moves += 1
        reason = str(row.decision_blocked_reason or row.combat_action_suppressed_reason or "")
        if reason:
            blocked_reasons[reason] += 1
        retreat = bool(row.retreat_mode_active)
        if actor_id in retreat_flags and retreat != retreat_flags[actor_id]:
            retreat_entries += int(retreat)
            retreat_exits += int(not retreat)
        retreat_flags[actor_id] = retreat
        backpedal = bool(row.backpedal)
        back_key = f"back:{actor_id}"
        previous_back = retreat_flags.get(back_key)
        if previous_back is not None and backpedal != previous_back:
            backpedal_entries += int(backpedal)
            backpedal_exits += int(not backpedal)
        retreat_flags[back_key] = backpedal
    # The ordinary matrix run intentionally has no full decision trace. Event
    # payloads still expose authoritative movement, path, intent and blocker
    # information needed by the gates.
    if not rows:
        last_position: dict[str, tuple[int, int]] = {}
        for event in sorted(result.events, key=lambda item: item.sort_key):
            actor_id = str(event.actor_combatant_id or "")
            name = _event_name(event)
            payload = dict(event.payload or {})
            if name == "MOVE":
                destination = payload.get("to") or payload.get("position") or {}
                if isinstance(destination, dict) and "x" in destination and "z" in destination:
                    point = (int(destination["x"]), int(destination["z"]))
                    positions[actor_id][point] += 1
                    prior = last_position.get(actor_id)
                    displacement = int(round(math.hypot(point[0] - prior[0], point[1] - prior[1]))) if prior else int(payload.get("actual_move_delta_cm", MEANINGFUL_MOVE_CM) or 0)
                    last_position[actor_id] = point
                    if payload.get("path_found") is True and displacement < MEANINGFUL_MOVE_CM:
                        successful_small_moves += 1
                intent = str(payload.get("movement_intent") or payload.get("movement_reason") or "move")
                current_run[actor_id] = current_run.get(actor_id, 0) + 1 if prior_intent.get(actor_id) == intent else 1
                prior_intent[actor_id] = intent
                max_intent_run = max(max_intent_run, current_run[actor_id])
                if payload.get("path_found") is False:
                    path_failures += 1
                if "reengage" in str(payload.get("movement_reason", "")):
                    summary["reengage_count"] = int(summary.get("reengage_count", 0)) + 1
                if "hazard" in str(payload.get("movement_reason", "")):
                    summary["hazard_override_rows"] = int(summary.get("hazard_override_rows", 0)) + 1
                if intent in {"retreat", "reposition"}:
                    summary["retreat_or_reposition_rows"] = int(summary.get("retreat_or_reposition_rows", 0)) + 1
                if "backpedal" in intent or "backpedal" in str(payload.get("movement_reason", "")):
                    summary["backpedal"] = int(summary.get("backpedal", 0)) + 1
            elif name == "DECISION_BLOCKED":
                reason = str(payload.get("reason", "unknown"))
                blocked_reasons[reason] += 1
            elif name == "RETREAT_ENTER":
                retreat_entries += 1
            elif name == "RETREAT_EXIT":
                retreat_exits += 1
    repeated_positions = sum(max(0, count - 1) for actor_positions in positions.values() for count in actor_positions.values())
    living = [item for item in result.final_combatant_states if int(item.get("hp", 0)) > 0]
    opposing_distances = [
        int(round(math.hypot(int(a["position_x_cm"]) - int(b["position_x_cm"]), int(a["position_z_cm"]) - int(b["position_z_cm"]))))
        for a in living for b in living if str(a.get("team_id")) < str(b.get("team_id"))
    ]
    damage_ticks = [int(event.tick) for event in damage_events]
    interaction_ticks = sorted({int(event.tick) for event in result.events if _event_name(event) in {"DAMAGE", "MISS", "DODGE", "COUNTER_DAMAGE", "COUNTER_MISS", "COUNTER_DODGE", "HAZARD_DAMAGE"}})
    spotted_ticks = [int(event.tick) for event in result.events if _event_name(event) in {"TARGET_SPOTTED", "TARGET_REVEALED"}]
    attack_ticks = [int(event.tick) for event in result.events if _event_name(event) in {"ATTACK", "ATTACK_START", "BASIC_ATTACK_START", "COUNTER_ATTACK"}]
    first_contact = summary.get("first_contact_tick", min(spotted_ticks) if spotted_ticks else None)
    return {
        "mode": str(state.mode), "fixture": fixture, "seed": seed, "battle_uuid": state.battle_uuid,
        "arena_id": state.arena_id, "arena_checksum": state.arena_checksum, "total_ticks": result.total_ticks,
        "end_reason": result.end_reason, "winner": result.winner_team,
        "surviving_members": sum(len(items) for items in result.surviving_combatant_ids.values()),
        "total_damage": sum(damage_by_team.values()), "damage_by_team": dict(damage_by_team),
        "first_spotted_tick": summary.get("first_target_spotted_tick", min(spotted_ticks) if spotted_ticks else None), "first_attack_tick": summary.get("first_attack_tick", min(attack_ticks) if attack_ticks else None),
        "first_damage_tick": min(damage_ticks) if damage_ticks else None, "last_damage_tick": max(damage_ticks) if damage_ticks else None,
        "longest_no_damage_interval_after_contact": _max_gap(first_contact, result.total_ticks, damage_ticks),
        "longest_no_progress_interval": _max_gap(first_contact, result.total_ticks, interaction_ticks),
        "search_event_count": counts["SEARCH_POINT_SELECTED"] + counts["SEARCH_POINT_REACHED"],
        "search_point_changes": counts["SEARCH_POINT_SELECTED"], "movement_event_count": counts["MOVE"],
        "attack_attempts": counts["ATTACK"] + counts["COUNTER_ATTACK"],
        "successful_attacks": len(damage_events), "misses": counts["MISS"] + counts["COUNTER_MISS"],
        "dodges": counts["DODGE"] + counts["COUNTER_DODGE"],
        "skill_attempts": counts["SKILL_CAST_START"], "retreat_entries": max(retreat_entries, counts["RETREAT_ENTER"]),
        "retreat_exits": max(retreat_exits, counts["RETREAT_EXIT"]), "backpedal_entries": backpedal_entries,
        "backpedal_exits": backpedal_exits, "forced_reengagement_count": int(summary.get("reengage_count", 0)),
        "hazard_avoidance_count": int(summary.get("hazard_override_rows", 0)),
        "stamina_blocked_actions": sum(count for reason, count in blocked_reasons.items() if "stamina" in reason),
        "repeated_position_count": repeated_positions, "path_failures": path_failures,
        "path_success_small_displacement": successful_small_moves, "decision_blocked_reasons": dict(blocked_reasons),
        "max_consecutive_ticks_one_movement_intent": max_intent_run,
        "final_nearest_opponent_distance_cm": min(opposing_distances) if opposing_distances else None,
        "elapsed_execution_seconds": round(elapsed, 6), "alive_operational_at_timeout": result.end_reason == "time_limit" and len(living) == len(state.participants),
        "backpedal_rows": int(summary.get("backpedal", 0)), "retreat_rows": int(summary.get("retreat_or_reposition_rows", 0)),
    }


def _suspicious_reasons(row: dict[str, Any], *, max_ticks: int) -> list[str]:
    reasons: list[str] = []
    if row["total_ticks"] >= max_ticks and row["total_damage"] == 0:
        reasons.append("TIME_LIMIT_ZERO_DAMAGE")
    if row["first_spotted_tick"] is not None and row["first_attack_tick"] is None:
        reasons.append("VISIBLE_NO_ATTACK")
    if row["first_spotted_tick"] is not None and row["longest_no_progress_interval"] is not None and row["longest_no_progress_interval"] >= EXCESSIVE_PROGRESS_GAP_TICKS:
        reasons.append("CONTACT_NO_INTERACTION_300_TICKS")
    if row["retreat_rows"] + row["backpedal_rows"] >= EXCESSIVE_PROGRESS_GAP_TICKS and row["forced_reengagement_count"] == 0:
        reasons.append("RETREAT_BACKPEDAL_NO_REENGAGE")
    if row["max_consecutive_ticks_one_movement_intent"] >= EXCESSIVE_PROGRESS_GAP_TICKS and row["longest_no_progress_interval"] and row["longest_no_progress_interval"] >= EXCESSIVE_PROGRESS_GAP_TICKS:
        reasons.append("SAME_INTENT_NO_PROGRESS")
    if row["search_point_changes"] >= 12 and row["first_spotted_tick"] is None:
        reasons.append("SEARCH_OSCILLATION_NO_CONTACT")
    if row["stamina_blocked_actions"] >= EXCESSIVE_PROGRESS_GAP_TICKS and row["longest_no_progress_interval"] and row["longest_no_progress_interval"] >= EXCESSIVE_PROGRESS_GAP_TICKS:
        reasons.append("STAMINA_BLOCKS_PROGRESS")
    if row["path_success_small_displacement"] >= EXCESSIVE_PROGRESS_GAP_TICKS:
        reasons.append("PATH_SUCCESS_NO_DISPLACEMENT")
    if row["alive_operational_at_timeout"] and row["longest_no_progress_interval"] and row["longest_no_progress_interval"] >= EXCESSIVE_PROGRESS_GAP_TICKS:
        reasons.append("OPERATIONAL_TIMEOUT_NO_RECENT_INTERACTION")
    return reasons


def _semantic_result(result: SimulationResult) -> dict[str, Any]:
    return {"winner": result.winner_team, "end_reason": result.end_reason, "ticks": result.total_ticks, "states": result.final_combatant_states, "events": [event.model_dump(mode="json") for event in result.events]}


def _first_suspicious_tick(result: SimulationResult) -> int | None:
    summary = result.decision_trace.summary() if result.decision_trace else {}
    last_interaction = summary.get("first_contact_tick")
    for event in result.events:
        if _event_name(event) in {"DAMAGE", "MISS", "DODGE", "COUNTER_DAMAGE", "COUNTER_MISS", "COUNTER_DODGE", "HAZARD_DAMAGE"}:
            last_interaction = int(event.tick)
    return int(last_interaction) + EXCESSIVE_PROGRESS_GAP_TICKS if last_interaction is not None else None


def _write_diagnostics(state: InitialBattleState, result: SimulationResult, item: dict[str, Any]) -> None:
    stem = f"{item['mode']}-{item['fixture']}-{item['seed']}"
    if result.decision_trace:
        (ARTIFACT_DIR / "traces" / f"{stem}.csv").write_text(result.decision_trace.to_csv_text(), encoding="utf-8")
        (ARTIFACT_DIR / "timelines" / f"{stem}.md").write_text(result.decision_trace.to_debug_table(max_rows=5000, compact=False), encoding="utf-8")
    replay = build_combat_v2_battle_trace_payload(initial_state=state, simulation_result=result, exported_at_utc="phase2-liveness-matrix")
    (ARTIFACT_DIR / "replays" / f"{stem}.json").write_text(json.dumps(replay, indent=2, sort_keys=True), encoding="utf-8")


def _write_matrix_artifacts(metrics: list[dict[str, Any]], suspicious: list[dict[str, Any]]) -> None:
    summary = {
        "schema_version": 1, "one_v_one_simulations": sum(row["mode"] == "one_v_one" for row in metrics),
        "five_v_five_simulations": sum(row["mode"] == "five_v_five" for row in metrics),
        "suspicious_seed_count": len(suspicious), "suspicious_by_reason": dict(Counter(reason for item in suspicious for reason in item["reasons"])),
        "end_reasons": dict(Counter(f"{row['mode']}:{row['end_reason']}" for row in metrics)),
        "total_elapsed_seconds": round(sum(float(row["elapsed_execution_seconds"]) for row in metrics), 6),
        "gates": {"progress_gap_ticks": EXCESSIVE_PROGRESS_GAP_TICKS, "meaningful_move_cm": MEANINGFUL_MOVE_CM},
    }
    (ARTIFACT_DIR / "matrix-summary.json").write_text(json.dumps(summary, indent=2, sort_keys=True), encoding="utf-8")
    (ARTIFACT_DIR / "suspicious-seeds.json").write_text(json.dumps(suspicious, indent=2, sort_keys=True), encoding="utf-8")
    fieldnames = list(metrics[0])
    with (ARTIFACT_DIR / "liveness-metrics.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in metrics:
            writer.writerow({key: json.dumps(value, sort_keys=True) if isinstance(value, (dict, list)) else value for key, value in row.items()})
