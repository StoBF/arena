"""Developer-only full Combat V2 battle trace export."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.schemas.combat_v2_events import BattleEvent
from app.schemas.combat_v2_replay import InitialBattleState


_TRACE_EXPORT_ENABLED_ENV = "COMBAT_V2_TRACE_EXPORT_ENABLED"
_TRACE_EXPORT_DIR_ENV = "COMBAT_V2_TRACE_EXPORT_DIR"
_DEFAULT_EXPORT_DIR = "Server/logs/combat_replays"


def combat_v2_trace_export_enabled() -> bool:
    """Return whether the full developer trace export is enabled."""

    return str(os.getenv(_TRACE_EXPORT_ENABLED_ENV, "false")).strip().lower() in {
        "1",
        "true",
        "yes",
    }


def write_combat_v2_battle_trace(
    *,
    initial_state: InitialBattleState,
    simulation_result: Any,
    output_dir: str | Path | None = None,
) -> str:
    """Write one full debug trace JSON file and return its absolute path."""

    from app.services.combat_v2.hp_link_runtime import reject_experimental_result
    reject_experimental_result(simulation_result)
    export_dir = _resolve_export_dir(output_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    safe_uuid = _safe_filename(initial_state.battle_uuid)
    path = export_dir / f"battle_{safe_uuid}_{timestamp}.json"
    payload = build_combat_v2_battle_trace_payload(
        initial_state=initial_state,
        simulation_result=simulation_result,
        exported_at_utc=timestamp,
    )
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return str(path.resolve())


def build_combat_v2_battle_trace_payload(
    *,
    initial_state: InitialBattleState,
    simulation_result: Any,
    exported_at_utc: str | None = None,
) -> dict[str, Any]:
    """Build the JSON-safe full debug trace payload."""

    from app.services.combat_v2.hp_link_runtime import reject_experimental_result
    reject_experimental_result(simulation_result)
    exported_at = exported_at_utc or datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    events = list(getattr(simulation_result, "events", []) or [])
    decision_trace = getattr(simulation_result, "decision_trace", None)
    return {
        "schema_version": 1,
        "debug_only": True,
        "exported_at_utc": exported_at,
        "battle_uuid": str(initial_state.battle_uuid),
        "seed_fingerprint": str(initial_state.seed_fingerprint),
        "arena_id": str(initial_state.arena_id),
        "arena_version": int(initial_state.arena_version),
        "arena_checksum": str(initial_state.arena_checksum),
        "mode": str(initial_state.mode),
        "tick_rate": int(initial_state.tick_rate),
        "initial_state_summary": _initial_state_summary(initial_state),
        "snapshot_diagnostics_by_combatant": _snapshot_diagnostics(initial_state),
        "effective_combat_stats_by_combatant": _effective_stats(initial_state),
        "events": [_event_to_dict(event) for event in sorted(events, key=_event_sort_key)],
        "final_combatant_states": list(getattr(simulation_result, "final_combatant_states", []) or []),
        "winner_team": str(getattr(simulation_result, "winner_team", "draw") or "draw"),
        "end_reason": str(getattr(simulation_result, "end_reason", "unknown") or "unknown"),
        "total_ticks": int(getattr(simulation_result, "total_ticks", 0) or 0),
        "total_events": int(getattr(simulation_result, "total_events", len(events)) or len(events)),
        "decision_trace": decision_trace.to_dict() if decision_trace is not None else None,
    }


def _resolve_export_dir(output_dir: str | Path | None) -> Path:
    raw = Path(str(output_dir or os.getenv(_TRACE_EXPORT_DIR_ENV, _DEFAULT_EXPORT_DIR)))
    if raw.is_absolute():
        return raw
    server_root = _server_root()
    parts = raw.parts
    if parts and parts[0].lower() == "server":
        return server_root.parent / raw
    return server_root / raw


def _server_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _initial_state_summary(initial_state: InitialBattleState) -> dict[str, Any]:
    return {
        "battle_uuid": str(initial_state.battle_uuid),
        "room_id": initial_state.room_id,
        "mode": str(initial_state.mode),
        "arena_id": str(initial_state.arena_id),
        "tick_rate": int(initial_state.tick_rate),
        "participant_count": len(initial_state.participants),
        "participants": [
            {
                "combatant_id": participant.combatant_id,
                "hero_id": int(participant.hero_id),
                "team_id": participant.team_id,
                "slot_index": int(participant.slot_index),
                "display_name": participant.display_name,
                "primary_role": participant.primary_role,
                "max_hp": int(participant.max_hp),
                "starting_hp": int(participant.starting_hp),
                "starting_stamina": int(participant.starting_stamina),
                "spawn_x_cm": int(participant.spawn_x_cm),
                "spawn_z_cm": int(participant.spawn_z_cm),
            }
            for participant in initial_state.participants
        ],
        "build_warnings": list(initial_state.build_warnings),
    }


def _effective_stats(initial_state: InitialBattleState) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    for participant in initial_state.participants:
        stats[participant.combatant_id] = {
            "max_hp": int(participant.max_hp),
            "starting_stamina": int(participant.starting_stamina),
            "attack_power": int(participant.attack_power),
            "defense_base": int(participant.defense_base),
            "accuracy": int(participant.accuracy),
            "evasion": int(participant.evasion),
            "critical_chance_pct": float(participant.critical_chance_pct),
            "move_speed_cm_per_tick": int(participant.move_speed_cm_per_tick),
            "basic_attack_range_cm": int(participant.basic_attack_range_cm),
            "basic_attack_interval_ticks": int(participant.basic_attack_interval_ticks),
            "preferred_range_cm": int(participant.preferred_range_cm),
            "vision_range_cm": int(participant.vision_range_cm),
            "occupancy_radius_cm": int(participant.occupancy_radius_cm),
            "skills": [
                {
                    "skill_id": int(skill.skill_instance_id),
                    "skill_name": skill.name,
                    "skill_code": skill.skill_code,
                    "family": skill.family,
                    "range_cm": int(skill.range_cm),
                    "cooldown_ticks": int(skill.cooldown_ticks),
                    "stamina_cost": int(skill.stamina_cost),
                    "cast_type": skill.cast_type,
                    "cast_time_ticks": int(skill.cast_time_ticks),
                    "target_type": skill.target_type,
                    "target_team": skill.target_team,
                    "requires_vision": bool(skill.requires_vision),
                    "metadata": dict(skill.metadata),
                }
                for skill in participant.skills
            ],
            "snapshot_diagnostics": _snapshot_diagnostic_for_participant(participant),
        }
    return stats


def _snapshot_diagnostics(initial_state: InitialBattleState) -> dict[str, dict[str, Any]]:
    diagnostics: dict[str, dict[str, Any]] = {}
    for participant in initial_state.participants:
        diagnostics[participant.combatant_id] = _snapshot_diagnostic_for_participant(participant)
    return diagnostics


def _snapshot_diagnostic_for_participant(participant) -> dict[str, Any]:
    payload = dict(participant.snapshot_diagnostics or {})
    payload.setdefault("hero_id", int(participant.hero_id))
    payload.setdefault("combatant_id", str(participant.combatant_id))
    payload.setdefault("skills_loaded", [])
    payload.setdefault("skills_expected_from_catalog", [])
    payload.setdefault("skill_load_failure_reasons", ["unknown"] if not participant.skills else [])
    payload.setdefault("skills_compile_errors", [])
    payload.setdefault("perks_loaded", [])
    payload.setdefault("perks_compile_errors", [])
    payload.setdefault("hero_order_loaded", bool(participant.order_primary_action))
    payload.setdefault("loadout_source", "unknown")
    payload.setdefault("role_preferred_range_cm", int(participant.preferred_range_cm))
    payload.setdefault("effective_preferred_range_cm", int(participant.preferred_range_cm))
    payload.setdefault("preferred_range_reason", "unknown")
    payload.setdefault(
        "has_ranged_action",
        any(
            str(skill.target_team).strip().upper() == "ENEMY"
            and int(skill.range_cm) > max(int(participant.basic_attack_range_cm), 180) + 50
            for skill in participant.skills
        ),
    )
    payload.setdefault("has_melee_action", int(participant.basic_attack_range_cm) > 0)
    return payload


def _event_to_dict(event: Any) -> dict[str, Any]:
    if isinstance(event, BattleEvent):
        return event.model_dump(mode="json")
    if hasattr(event, "model_dump"):
        return event.model_dump(mode="json")
    return dict(event)


def _event_sort_key(event: Any) -> tuple[int, int]:
    return (int(getattr(event, "tick", 0) or 0), int(getattr(event, "seq", 0) or 0))


def _safe_filename(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in str(value)) or "battle"


__all__ = [
    "build_combat_v2_battle_trace_payload",
    "combat_v2_trace_export_enabled",
    "write_combat_v2_battle_trace",
]
