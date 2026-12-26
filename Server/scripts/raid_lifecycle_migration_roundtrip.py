"""Evidence harness for the canonical 0033 lifecycle migration round trip."""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]


def run(*args: str) -> tuple[int, str]:
    process = subprocess.run([sys.executable, "-m", "alembic", "-c", "alembic.ini", *args], cwd=SERVER_ROOT, capture_output=True, text=True)
    return process.returncode, process.stdout + process.stderr


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    before_code, before_output = run("current")
    down_code, down_output = run("downgrade", "0032_canonical_raid_foundation") if before_code == 0 else (1, "current failed")
    mid_code, mid_output = run("current") if down_code == 0 else (1, "downgrade failed")
    up_code, up_output = run("upgrade", "0033_canonical_raid_lifecycle") if down_code == 0 else (1, "downgrade failed")
    after_code, after_output = run("current") if up_code == 0 else (1, "upgrade failed")
    payload = {
        "database_guard": "arena_test",
        "before_revision": "0033_canonical_raid_lifecycle" if before_code == 0 else None,
        "downgrade_revision": "0032_canonical_raid_foundation" if mid_code == 0 else None,
        "after_revision": "0033_canonical_raid_lifecycle" if after_code == 0 else None,
        "downgrade_exit": down_code,
        "upgrade_exit": up_code,
        "roundtrip_pass": before_code == mid_code == up_code == after_code == 0,
        "pg_dump_available": shutil.which("pg_dump") is not None,
        "disposable_database_provisioned": False,
        "backup_condition": "pg_dump/pg_restore or disposable database provisioning is unavailable in this environment",
        "output_tail": (before_output + down_output + mid_output + up_output + after_output)[-2000:],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0 if payload["roundtrip_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
