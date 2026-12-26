"""Deterministic checksum helpers for Arena V2 definitions."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from app.services.combat_v2.arena.arena_schema import ArenaDefinition


_GAMEPLAY_FIELDS = (
    "arena_id",
    "arena_version",
    "bounds",
    "spawn_zones",
    "obstacles",
    "terrain_zones",
    "cover_zones",
    "elevation_zones",
    "water_zones",
    "hazard_zones",
    "jumpable_barriers",
)


def compute_arena_checksum(arena_definition_without_checksum_or_dict: ArenaDefinition | Mapping[str, Any]) -> str:
    """Return the canonical gameplay checksum for an arena definition."""

    if isinstance(arena_definition_without_checksum_or_dict, ArenaDefinition):
        raw = arena_definition_without_checksum_or_dict.model_dump(mode="json", exclude_none=True)
    else:
        raw = dict(arena_definition_without_checksum_or_dict)

    payload = {
        field: _strip_non_gameplay_metadata(raw.get(field))
        for field in _GAMEPLAY_FIELDS
        if field in raw
    }
    canonical = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )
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


__all__ = [
    "compute_arena_checksum",
    "validate_arena_checksum",
]
