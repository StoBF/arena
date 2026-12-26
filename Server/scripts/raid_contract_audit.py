"""Emit route/source evidence for the Phase 2A freeze."""
from __future__ import annotations

import argparse
import inspect
import json
import sys
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.main import app
from app.routers import battle, raid, raid_boss


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    paths = app.openapi()["paths"]
    raid_paths = sorted(path for path in paths if any(token in path for token in ("raid", "Raid")))
    source_checks = {
        "legacy_start_guard": "require_legacy_write_enabled" in inspect.getsource(raid.start_raid),
        "legacy_battle_guard": "require_legacy_write_enabled" in inspect.getsource(raid.battle_raid),
        "legacy_rewards_guard": "require_legacy_write_enabled" in inspect.getsource(raid.raid_rewards),
        "legacy_direct_combat_guard": "require_legacy_write_enabled" in inspect.getsource(battle.raid),
        "read_route_no_tick": "tick(" not in inspect.getsource(raid_boss.list_active_spawns),
        "admin_seed_guard": "require_admin_operation_enabled" in inspect.getsource(raid_boss.seed_bosses),
        "admin_spawn_guard": "require_admin_operation_enabled" in inspect.getsource(raid_boss.manual_spawn),
    }
    payload = {"openapi_raid_path_count": len(raid_paths), "raid_paths": raid_paths, "source_checks": source_checks, "all_source_checks_pass": all(source_checks.values()), "decision": "RAID_WRITES_REMAIN_DISABLED"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
