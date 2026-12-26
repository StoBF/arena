"""Deterministic checksum helpers for Arena V2 definitions."""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any, Mapping

from app.services.combat_v2.arena.arena_schema import ArenaDefinition


_GAMEPLAY_FIELDS = (
    "arena_id",
    "arena_version",
    "units",
    "bounds",
    "spawn_zones",
    "obstacles",
    "terrain_zones",
    "cover_zones",
    "elevation_zones",
    "water_zones",
    "hazard_zones",
    "jumpable_barriers",
    "search_waypoints",
)

_NON_SEMANTIC_ID_LISTS = frozenset(
    {
        "spawn_zones", "obstacles", "terrain_zones", "cover_zones",
        "elevation_zones", "water_zones", "hazard_zones",
        "jumpable_barriers", "search_waypoints",
    }
)
_FLOAT_PRECISION = 6


def canonical_arena_payload(
    arena_definition_without_checksum_or_dict: ArenaDefinition | Mapping[str, Any],
) -> dict[str, Any]:
    """Return normalized gameplay material shared with the Godot contract."""

    if isinstance(arena_definition_without_checksum_or_dict, ArenaDefinition):
        raw = arena_definition_without_checksum_or_dict.model_dump(mode="json", exclude_none=True)
    else:
        candidate = dict(arena_definition_without_checksum_or_dict)
        candidate["checksum"] = candidate.get("checksum") or f"sha256:{'0' * 64}"
        normalized = ArenaDefinition.model_validate(candidate)
        raw = normalized.model_dump(mode="json", exclude_none=True)

    payload: dict[str, Any] = {}
    for field in _GAMEPLAY_FIELDS:
        if field not in raw:
            continue
        value = _strip_non_gameplay_metadata(raw[field])
        if field in _NON_SEMANTIC_ID_LISTS:
            value = sorted(value, key=lambda item: str(item.get("id", "")))
        payload[field] = _normalize_canonical_value(value, parent_key=field)
    return payload


def canonical_arena_json(
    arena_definition_without_checksum_or_dict: ArenaDefinition | Mapping[str, Any],
) -> str:
    """Return UTF-8 JSON text whose bytes are hashed by both runtimes."""

    return json.dumps(
        canonical_arena_payload(arena_definition_without_checksum_or_dict),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def compute_arena_checksum(arena_definition_without_checksum_or_dict: ArenaDefinition | Mapping[str, Any]) -> str:
    """Return the canonical gameplay checksum for an arena definition."""

    canonical = canonical_arena_json(arena_definition_without_checksum_or_dict)
    return f"sha256:{hashlib.sha256(canonical.encode('utf-8')).hexdigest()}"


def validate_arena_checksum(arena_definition: ArenaDefinition) -> bool:
    """Return true when the definition checksum matches gameplay geometry."""

    return arena_definition.checksum == compute_arena_checksum(arena_definition)


def _strip_non_gameplay_metadata(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            str(key): _strip_non_gameplay_metadata(item)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            if str(key) not in {"checksum", "client_metadata", "metadata"}
        }
    if isinstance(value, list):
        return [_strip_non_gameplay_metadata(item) for item in value]
    if isinstance(value, tuple):
        return [_strip_non_gameplay_metadata(item) for item in value]
    return value


def _normalize_canonical_value(value: Any, *, parent_key: str = "") -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Arena gameplay numbers must be finite; NaN/Infinity are unsupported.")
        rounded = round(value, _FLOAT_PRECISION)
        if rounded == 0:
            return 0
        if rounded.is_integer():
            return int(rounded)
        return rounded
    if isinstance(value, Mapping):
        return {
            str(key): _normalize_canonical_value(item, parent_key=str(key))
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        normalized = [_normalize_canonical_value(item, parent_key=parent_key) for item in value]
        if parent_key == "tags":
            return sorted(normalized)
        return normalized
    raise TypeError(f"Unsupported arena gameplay checksum value type: {type(value).__name__}")


__all__ = [
    "canonical_arena_json",
    "canonical_arena_payload",
    "compute_arena_checksum",
    "validate_arena_checksum",
]
