"""Validate an Arena V2 JSON file or arena id against the canonical server schema."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from pydantic import ValidationError


SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.services.combat_v2.arena.arena_checksum import compute_arena_checksum, validate_arena_checksum
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.arena.arena_schema import ArenaDefinition


def _arena_path(arena_or_path: str) -> Path:
    candidate = Path(arena_or_path)
    if candidate.suffix == ".json" or candidate.exists():
        return candidate if candidate.is_absolute() else (Path.cwd() / candidate).resolve()
    return SERVER_ROOT / "data" / "combat_v2" / "arenas" / f"{arena_or_path}.json"


def validate_arena(arena_or_path: str) -> dict[str, Any]:
    path = _arena_path(arena_or_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    definition = ArenaDefinition.model_validate(raw)
    computed = compute_arena_checksum(definition)
    checksum_ok = validate_arena_checksum(definition)
    if not checksum_ok:
        raise ValueError(f"checksum mismatch declared={definition.checksum} computed={computed}")
    warnings = _arena_warnings(definition)
    return {
        "path": str(path),
        "arena_id": definition.arena_id,
        "arena_version": definition.arena_version,
        "checksum": definition.checksum,
        "spawn_zones": len(definition.spawn_zones),
        "obstacles": len(definition.obstacles),
        "terrain_zones": len(definition.terrain_zones),
        "cover_zones": len(definition.cover_zones),
        "elevation_zones": len(definition.elevation_zones),
        "water_zones": len(definition.water_zones),
        "hazard_zones": len(definition.hazard_zones),
        "jumpable_barriers": len(definition.jumpable_barriers),
        "search_waypoints": len(definition.search_waypoints),
        "warnings": warnings,
        "warning_count": len(warnings),
    }


def _arena_warnings(definition: ArenaDefinition) -> list[str]:
    warnings: list[str] = []
    runtime = ArenaRuntime(definition)
    if len([obstacle for obstacle in definition.obstacles if "blocking" in obstacle.tags]) < 4:
        warnings.append("fewer than 4 blocking obstacles")
    if len([obstacle for obstacle in definition.obstacles if "vision_blocking" in obstacle.tags]) < 4:
        warnings.append("fewer than 4 vision_blocking obstacles")
    if len(definition.search_waypoints) < 3:
        warnings.append("fewer than 3 search waypoints")
    try:
        team_a = runtime.get_spawn_position("a", 0, 1).position_cm
        team_b = runtime.get_spawn_position("b", 0, 1).position_cm
        if runtime.has_line_of_sight(team_a, team_b):
            warnings.append("Team A slot 0 has clear LOS to Team B slot 0 at spawn")
    except Exception as exc:
        warnings.append(f"spawn LOS check skipped: {exc}")
    return warnings


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arena", help="Arena id, e.g. arena_skirmish_v2, or a JSON path")
    args = parser.parse_args()
    try:
        result = validate_arena(args.arena)
    except (ValidationError, Exception) as exc:
        print(f"[arena-validate] FAILED: {exc}", file=sys.stderr)
        return 1
    print(
        "[arena-validate] ok arena_id={arena_id} version={arena_version} checksum={checksum} "
        "spawn_zones={spawn_zones} obstacles={obstacles} terrain={terrain_zones} cover={cover_zones} "
        "elevation={elevation_zones} water={water_zones} hazard={hazard_zones} jumpable={jumpable_barriers} "
        "search_waypoints={search_waypoints} warnings={warning_count} "
        "path={path}".format(**result)
    )
    for warning in result["warnings"]:
        print(f"[arena-validate][WARN] {warning}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
