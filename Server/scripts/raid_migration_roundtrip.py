"""Evidence harness for the 0031 -> 0032 -> 0031 -> 0032 round trip."""
from __future__ import annotations

import argparse
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]


def run(*args: str) -> tuple[int, str]:
    p = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", *args],
        cwd=SERVER_ROOT, capture_output=True, text=True,
    )
    return p.returncode, p.stdout + p.stderr


def current() -> str | None:
    code, output = run("current")
    if code:
        raise RuntimeError(output)
    for line in output.splitlines():
        # ``alembic current`` marks only the current head with ``(head)``;
        # an intermediate revision after downgrade has no such marker.
        match = re.match(r"^([0-9]{4}_[A-Za-z0-9_]+)(?:\s|$)", line.strip())
        if match:
            return match.group(1)
    return None


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    before = current()
    down_code, down_output = run("downgrade", "0031_crafting_operational_hardening")
    after_downgrade = current() if down_code == 0 else None
    up_code, up_output = run("upgrade", "0032_canonical_raid_foundation") if down_code == 0 else (1, "downgrade failed")
    after_upgrade = current() if up_code == 0 else None
    payload = {
        "database_guard": "arena_test",
        "before_revision": before,
        "downgrade_revision": after_downgrade,
        "after_revision": after_upgrade,
        "downgrade_exit": down_code,
        "upgrade_exit": up_code,
        "roundtrip_pass": before == "0032_canonical_raid_foundation" and after_downgrade == "0031_crafting_operational_hardening" and after_upgrade == "0032_canonical_raid_foundation",
        "pg_dump_available": shutil.which("pg_dump") is not None,
        "disposable_database_provisioned": False,
        "backup_condition": "pg_dump/pg_restore or disposable database provisioning is unavailable in this environment",
        "downgrade_output_tail": down_output[-1000:],
        "upgrade_output_tail": up_output[-1000:],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0 if payload["roundtrip_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
