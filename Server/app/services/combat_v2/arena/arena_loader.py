"""Canonical Arena V2 definition loader."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.services.combat_v2.arena.arena_checksum import validate_arena_checksum
from app.services.combat_v2.arena.arena_schema import ArenaDefinition


DEFAULT_ARENA_ID = "arena_skirmish_v2"


class ArenaDefinitionLoadError(RuntimeError):
    """Raised when a canonical Arena V2 definition cannot be loaded."""


def get_default_arena_id() -> str:
    return DEFAULT_ARENA_ID


def load_default_arena_definition() -> ArenaDefinition:
    return load_arena_definition(DEFAULT_ARENA_ID)


def validate_arena_identity(
    *,
    arena_id: str,
    arena_version: int,
    arena_checksum: str,
    definition: ArenaDefinition | None = None,
) -> ArenaDefinition:
    """Resolve and verify the exact gameplay arena requested by a battle/replay."""

    definition = definition or load_arena_definition(arena_id)
    if int(arena_version) != int(definition.arena_version) or str(arena_checksum) != str(definition.checksum):
        raise ArenaDefinitionLoadError(
            "Arena V2 identity mismatch: "
            f"expected arena_id={arena_id!r} version={arena_version} checksum={arena_checksum!r}; "
            f"local arena_id={definition.arena_id!r} version={definition.arena_version} "
            f"checksum={definition.checksum!r}; supported arena_version=1."
        )
    return definition


@lru_cache(maxsize=32)
def load_arena_definition(arena_id: str) -> ArenaDefinition:
    normalized_id = str(arena_id).strip()
    if not normalized_id:
        raise ArenaDefinitionLoadError("arena_id must be non-empty.")

    arena_path = _arena_data_dir() / f"{normalized_id}.json"
    if not arena_path.exists():
        raise ArenaDefinitionLoadError(
            f"Unknown Arena V2 arena_id={normalized_id!r}; expected file {arena_path}."
        )

    try:
        raw: dict[str, Any] = json.loads(arena_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ArenaDefinitionLoadError(f"Arena V2 file {arena_path} is not valid JSON.") from exc
    except OSError as exc:
        raise ArenaDefinitionLoadError(f"Arena V2 file {arena_path} could not be read.") from exc

    if raw.get("arena_id") != normalized_id:
        raise ArenaDefinitionLoadError(
            f"Arena V2 file {arena_path} declares arena_id={raw.get('arena_id')!r}, expected {normalized_id!r}."
        )

    try:
        definition = ArenaDefinition.model_validate(raw)
    except ValidationError as exc:
        raise ArenaDefinitionLoadError(f"Arena V2 definition {normalized_id!r} is invalid: {exc}") from exc

    if not validate_arena_checksum(definition):
        raise ArenaDefinitionLoadError(
            f"Arena V2 definition {normalized_id!r} checksum mismatch: "
            f"declared {definition.checksum}, computed checksum differs."
        )
    return definition


def _arena_data_dir() -> Path:
    server_root = Path(__file__).resolve().parents[4]
    return server_root / "data" / "combat_v2" / "arenas"


__all__ = [
    "ArenaDefinitionLoadError",
    "DEFAULT_ARENA_ID",
    "get_default_arena_id",
    "load_arena_definition",
    "load_default_arena_definition",
    "validate_arena_identity",
]
