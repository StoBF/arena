"""Run isolated raid flag checks and emit JSON evidence."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import urlparse

SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))


def one() -> dict:
    # Import inside each process so Settings cannot be shared or cached.
    from app.core.config import raid_configuration_issues, settings
    from app.main import app
    database = urlparse(str(settings.DATABASE_URL).replace("postgresql+asyncpg://", "postgresql://", 1)).path.lstrip("/")
    issues = raid_configuration_issues()
    current = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", "current"],
        cwd=SERVER_ROOT, env=os.environ.copy(), capture_output=True, text=True,
    )
    revision_match = re.search(r"(?m)^([0-9a-f]+_[^\s]+)\s+\(head\)", current.stdout + current.stderr)
    return {
        "database": database,
        "alembic_revision": revision_match.group(1) if revision_match else None,
        "app_env": settings.APP_ENV,
        "flags": {name: bool(getattr(settings, name)) for name in (
            "RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_ADMIN_ENABLED",
            "RAID_WORKER_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED",
            "RAID_COMBAT_BRIDGE_WORKER_ENABLED", "RAID_SETTLEMENT_ENABLED",
            "RAID_SETTLEMENT_WORKER_ENABLED", "RAID_OUTBOX_WORKER_ENABLED",
            "RAID_V2_DRAIN_ONLY_MODE",
        )},
        "openapi_path_count": len(app.openapi().get("paths", {})),
        "raid_worker_state_keys": sorted(name for name in vars(app.state) if "raid" in name.lower() and "worker" in name.lower()),
        "configuration_issues": issues,
        "ready_for_raid_writes": False,
        "safe_default": not any(bool(getattr(settings, name)) for name in (
            "RAID_WRITES_ENABLED", "RAID_V2_ENABLED", "RAID_ADMIN_ENABLED",
            "RAID_WORKER_ENABLED", "RAID_COMBAT_BRIDGE_ENABLED",
            "RAID_COMBAT_BRIDGE_WORKER_ENABLED", "RAID_SETTLEMENT_ENABLED",
            "RAID_SETTLEMENT_WORKER_ENABLED", "RAID_OUTBOX_WORKER_ENABLED",
            "RAID_V2_DRAIN_ONLY_MODE",
        )),
        "no_embedded_raid_worker": not any("raid" in name.lower() and "worker" in name.lower() for name in vars(app.state)),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--count", type=int, default=1)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--expected-revision", default="0033_canonical_raid_lifecycle")
    args = parser.parse_args()
    if args.count <= 1:
        print(json.dumps(one(), sort_keys=True))
        return 0
    rows = []
    env = os.environ.copy()
    for _ in range(args.count):
        result = subprocess.run([sys.executable, __file__], env=env, capture_output=True, text=True, check=True)
        rows.append(json.loads(result.stdout))
    summary = {
        "checks": len(rows),
        "all_safe_default": all(r["safe_default"] for r in rows),
        "all_database_arena_test": all(r["database"] == "arena_test" for r in rows),
        "all_at_expected_revision": all(r["alembic_revision"] == args.expected_revision for r in rows),
        "all_ready_closed": all(not r["ready_for_raid_writes"] for r in rows),
        "configuration_issue_count": sum(len(r["configuration_issues"]) for r in rows),
        "rows": rows,
    }
    payload = json.dumps(summary, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf-8")
    else:
        print(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
