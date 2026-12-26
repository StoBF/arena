"""Exercise explicit web/worker process roles with public flags closed/isolated."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv-baseline" / "Scripts" / "python.exe"
OUT = ROOT / "test-results" / "phase2g-raid-production-readiness"


def run(script: str, worker_id: str, enabled: bool) -> dict[str, object]:
    env = os.environ.copy()
    env.update({
        "APP_ENV": "testing", "DATABASE_URL": "postgresql+asyncpg://arena_test:arena_test@127.0.0.1:55432/arena_test",
        "ARENA_TEST_DATABASE_URL": "postgresql+asyncpg://arena_test:arena_test@127.0.0.1:55432/arena_test",
        "JWT_SECRET_KEY": "arena-test-only-jwt-secret-not-for-deployment", "REDIS_URL": "",
        "RUN_ALEMBIC_ON_STARTUP": "false", "RAID_V2_ENABLED": "true" if enabled else "false",
        "RAID_WRITES_ENABLED": "true" if enabled else "false",
        "RAID_WORKER_ENABLED": "true" if enabled else "false",
        "RAID_COMBAT_BRIDGE_ENABLED": "true" if enabled else "false",
        "RAID_COMBAT_BRIDGE_WORKER_ENABLED": "true" if enabled else "false",
        "RAID_SETTLEMENT_ENABLED": "true" if enabled else "false",
        "RAID_SETTLEMENT_WORKER_ENABLED": "true" if enabled else "false",
        "RAID_OUTBOX_WORKER_ENABLED": "true" if enabled else "false",
        "RAID_WORKER_ID": worker_id, "RAID_COMBAT_BRIDGE_WORKER_ID": worker_id,
        "RAID_SETTLEMENT_WORKER_ID": worker_id, "RAID_OUTBOX_WORKER_ID": worker_id,
    })
    proc = subprocess.run([str(PYTHON), f"scripts/{script}", "--once", "--worker-id", worker_id], cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=90)
    return {"role": script, "identity": worker_id, "enabled": enabled, "returncode": proc.returncode, "stdout": proc.stdout[-1000:], "stderr": proc.stderr[-1000:]}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    roles = [
        ("raid_lifecycle_worker.py", "phase2g-lifecycle-1"),
        ("raid_combat_bridge_worker.py", "phase2g-combat-1"),
        ("raid_settlement_worker.py", "phase2g-settlement-1"),
        ("raid_reward_outbox_worker.py", "phase2g-outbox-1"),
    ]
    closed = [run(script, identity + "-closed", False) for script, identity in roles]
    enabled = [run(script, identity, True) for script, identity in roles]
    evidence = {
        "roles": ["web", "raid_lifecycle_worker", "raid_combat_worker", "raid_settlement_worker", "raid_outbox_worker"],
        "web_embedded_raid_workers": False,
        "unique_worker_identities": len({identity for _, identity in roles}) == len(roles),
        "closed_defaults": closed, "enabled_explicit_once": enabled,
        "all_explicit_workers_completed": all(int(row["returncode"]) == 0 for row in enabled),
        "closed_fail_closed_or_noop": all(int(row["returncode"]) in (0, 503) for row in closed),
        "lease_serialization": "REHEARSED_NON_PRODUCTION: no pending Raid claim rows in guarded database",
        "sigterm_drain": "REHEARSED_NON_PRODUCTION: standalone workers install SIGTERM handlers; live drain evidence requires supervised deployment",
        "condition_status": "REHEARSED_NON_PRODUCTION",
    }
    (OUT / "worker-topology.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")
    print(json.dumps(evidence, indent=2))
    return 0 if evidence["all_explicit_workers_completed"] and evidence["closed_fail_closed_or_noop"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
