"""Update an Arena V2 JSON checksum using the canonical server checksum code."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any


SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.services.combat_v2.arena.arena_checksum import compute_arena_checksum
from app.services.combat_v2.arena.arena_checksum import validate_arena_checksum
from app.services.combat_v2.arena.arena_loader import load_arena_definition
from app.services.combat_v2.arena.arena_schema import ArenaDefinition


def _arena_path(arena_or_path: str) -> Path:
    candidate = Path(arena_or_path)
    if candidate.suffix == ".json" or candidate.exists():
        return candidate if candidate.is_absolute() else (Path.cwd() / candidate).resolve()
    return SERVER_ROOT / "data" / "combat_v2" / "arenas" / f"{arena_or_path}.json"


def update_checksum(arena_or_path: str) -> dict[str, Any]:
    path = _arena_path(arena_or_path)
    raw = json.loads(path.read_text(encoding="utf-8"))
    checksum = compute_arena_checksum(raw)
    raw["checksum"] = checksum
    path.write_text(
        json.dumps(raw, indent=2, sort_keys=False, ensure_ascii=True) + "\n",
        encoding="utf-8",
    )
    arena_id = str(raw.get("arena_id", ""))
    loaded = ArenaDefinition.model_validate(raw)
    if not validate_arena_checksum(loaded):
        raise RuntimeError(f"Updated arena checksum still does not validate for {path}.")
    canonical_path = SERVER_ROOT / "data" / "combat_v2" / "arenas" / f"{arena_id}.json"
    if path.resolve() == canonical_path.resolve():
        load_arena_definition.cache_clear()
        loaded = load_arena_definition(arena_id)
    return {
        "path": str(path),
        "arena_id": loaded.arena_id,
        "arena_version": loaded.arena_version,
        "checksum": loaded.checksum,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("arena", help="Arena id, e.g. arena_skirmish_v2, or a JSON path")
    args = parser.parse_args()
    try:
        result = update_checksum(args.arena)
    except Exception as exc:
        print(f"[arena-checksum] FAILED: {exc}", file=sys.stderr)
        return 1
    print(
        "[arena-checksum] updated arena_id={arena_id} version={arena_version} checksum={checksum} path={path}".format(
            **result
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
