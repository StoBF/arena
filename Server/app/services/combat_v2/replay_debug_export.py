"""Developer-only compact Combat V2 replay/debug JSON export."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.replay_versioning import (
    CURRENT_CHECKPOINT_SCHEMA_VERSION,
    CURRENT_ENGINE_VERSION,
    CURRENT_EVENT_SCHEMA_VERSION,
    CURRENT_REPLAY_SCHEMA_VERSION,
)


_COMPACT_MOVE_KEYS = (
    "movement_reason",
    "distance_to_target_cm",
    "preferred_range_cm",
    "basic_attack_range_cm",
    "current_move_speed_cm_per_tick",
)


def _server_root() -> Path:
    return Path(__file__).resolve().parents[3]


def build_compact_replay_debug_trace(
    *,
    battle_uuid: str,
    initial_state: InitialBattleState | dict[str, Any],
    events: Iterable[Any],
    winner_team: str | None = None,
    end_reason: str | None = None,
) -> dict[str, Any]:
    """Build a compact JSON-serializable event trace for local debugging."""

    from app.services.combat_v2.hp_link_runtime import reject_experimental_result
    events = list(events)
    reject_experimental_result(initial_state)
    reject_experimental_result(events)
    initial = _initial_state_dict(initial_state)
    hp_by_combatant = _initial_hp_by_combatant(initial)
    rows: list[dict[str, Any]] = []
    resolved_winner = winner_team
    resolved_end_reason = end_reason

    for event in sorted(events, key=lambda item: (_event_int(item, "tick"), _event_int(item, "seq"))):
        event_type = _event_type_name(event)
        payload = _event_payload(event)
        row: dict[str, Any] = {
            "tick": _event_int(event, "tick"),
            "actor_id": _event_str(event, "actor_combatant_id"),
            "event_type": event_type,
        }

        if event_type == "MOVE":
            for key in _COMPACT_MOVE_KEYS:
                row[key] = _payload_value(payload, key)
            # Backward-compatible alias for older movement payloads.
            if row["distance_to_target_cm"] is None:
                row["distance_to_target_cm"] = _payload_value(payload, "distance_to_target")
            if row["distance_to_target_cm"] is None:
                row["distance_to_target_cm"] = _payload_value(payload, "distance_cm")

        if event_type == "DAMAGE":
            target_id = _target_id(event, payload)
            if target_id:
                remaining_hp = _payload_value(payload, "remaining_hp")
                if remaining_hp is not None:
                    hp_by_combatant[target_id] = int(remaining_hp)

        if event_type == "DEATH":
            target_id = _target_id(event, payload)
            if target_id:
                hp_by_combatant[target_id] = 0

        if event_type in {"ATTACK", "DAMAGE"}:
            row["hp_by_combatant"] = dict(sorted(hp_by_combatant.items()))

        if event_type == "BATTLE_ENDED":
            resolved_winner = str(payload.get("winner_team") or resolved_winner or "draw")
            resolved_end_reason = str(payload.get("end_reason") or resolved_end_reason or "unknown")

        rows.append(row)

    return {
        "schema_version": initial.get("replay_schema_version", 1),
        "replay_schema_version": initial.get("replay_schema_version", 1),
        "event_schema_version": initial.get("event_schema_version", 1),
        "checkpoint_schema_version": initial.get("checkpoint_schema_version", 1),
        "engine_version": CURRENT_ENGINE_VERSION,
        "debug_only": True,
        "battle_uuid": str(battle_uuid),
        "winner_team": resolved_winner or "draw",
        "end_reason": resolved_end_reason or "unknown",
        "combatant_ids": sorted(hp_by_combatant),
        "event_count": len(rows),
        "rows": rows,
    }


def write_compact_replay_debug_trace(
    *,
    battle_uuid: str,
    initial_state: InitialBattleState | dict[str, Any],
    events: Iterable[Any],
    winner_team: str | None = None,
    end_reason: str | None = None,
    output_path: str | Path | None = None,
) -> str:
    """Write the compact debug trace JSON and return the resolved path."""

    payload = build_compact_replay_debug_trace(
        battle_uuid=battle_uuid,
        initial_state=initial_state,
        events=events,
        winner_team=winner_team,
        end_reason=end_reason,
    )
    if output_path is None:
        base = _server_root() / "data" / "debug" / "combat_v2_replay_debug"
        safe_uuid = str(battle_uuid).replace("/", "_").replace("\\", "_")
        path = base / f"{safe_uuid}.compact.json"
    else:
        path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return str(path.resolve())


def _initial_state_dict(initial_state: InitialBattleState | dict[str, Any]) -> dict[str, Any]:
    if isinstance(initial_state, InitialBattleState):
        return initial_state.model_dump(mode="json")
    return dict(initial_state)


def _initial_hp_by_combatant(initial_state: dict[str, Any]) -> dict[str, int]:
    hp_by_combatant: dict[str, int] = {}
    for raw in list(initial_state.get("participants") or []):
        if not isinstance(raw, dict):
            continue
        combatant_id = str(raw.get("combatant_id") or "").strip()
        if not combatant_id:
            continue
        hp = raw.get("starting_hp", raw.get("max_hp", 0))
        hp_by_combatant[combatant_id] = int(hp or 0)
    return hp_by_combatant


def _event_int(event: Any, name: str) -> int:
    return int(getattr(event, name, 0) or 0)


def _event_str(event: Any, name: str) -> str | None:
    value = getattr(event, name, None)
    if value in (None, ""):
        return None
    return str(value)


def _event_type_name(event: Any) -> str:
    value = getattr(event, "event_type", "")
    if hasattr(value, "value"):
        return str(value.value)
    return str(value)


def _event_payload(event: Any) -> dict[str, Any]:
    if hasattr(event, "payload"):
        payload = getattr(event, "payload")
    else:
        payload = getattr(event, "payload_json", None)
    return dict(payload or {}) if isinstance(payload, dict) else {}


def _target_ids(event: Any) -> list[str]:
    if hasattr(event, "target_ids"):
        raw = getattr(event, "target_ids")
    else:
        raw = getattr(event, "target_ids_json", None)
    if not isinstance(raw, list):
        return []
    return [str(item) for item in raw if item not in (None, "")]


def _target_id(event: Any, payload: dict[str, Any]) -> str | None:
    target_id = payload.get("target_id")
    if target_id not in (None, ""):
        return str(target_id)
    primary = getattr(event, "primary_target_combatant_id", None)
    if primary not in (None, ""):
        return str(primary)
    targets = _target_ids(event)
    return targets[0] if targets else None


def _payload_value(payload: dict[str, Any], key: str) -> Any:
    value = payload.get(key)
    if value is None:
        return None
    if isinstance(value, (int, float, str, bool)):
        return value
    return value


__all__ = ["build_compact_replay_debug_trace", "write_compact_replay_debug_trace"]
