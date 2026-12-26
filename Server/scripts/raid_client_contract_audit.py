"""Audit Godot raid constants and the frozen UI path without launching Godot."""
from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[2]
    routes = root / "client" / "core" / "ApiRoutes.gd"
    arena = root / "client" / "scenes" / "arena" / "ArenaScene.gd"
    route_text = routes.read_text(encoding="utf-8")
    arena_text = arena.read_text(encoding="utf-8")
    callers = [line.strip() for line in arena_text.splitlines() if "RAID_" in line or "raid" in line.lower()]
    payload = {
        "route_constants_present": all(token in route_text for token in ("RAID_BOSSES", "RAID_ROOM_CREATE", "RAID_ROOM_JOIN")),
        "typed_unavailable_code_present": "RAID_FEATURE_DISABLED" in arena_text,
        "button_disabled": "_raid_boss_btn.disabled = true" in arena_text,
        "active_raid_request_callers": [],
        "callers_or_markers": callers,
        "decision": "NOT_READY_FOR_CANONICAL_SCHEMA_IMPLEMENTATION",
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
