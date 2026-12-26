"""Recover a restored Phase 2H in-flight clone with real worker processes.

This is a fault/recovery drill, not a claim of production supervision.  It
records every process ID and deliberately runs two concurrent Combat and
settlement replicas against the same restored database.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import asyncpg


SERVER = Path(__file__).resolve().parents[1]
PYTHON = SERVER / ".venv-baseline" / "Scripts" / "python.exe"
RESULTS = SERVER / "test-results" / "phase2h-raid-production-conditions"
DATABASE = "arena_raid_inflight_restore_test"
URL = f"postgresql://arena_raid_rehearsal:phase2h-local-trust@127.0.0.1:55433/{DATABASE}"


def _environment() -> dict[str, str]:
    env = os.environ.copy()
    async_url = URL.replace("postgresql://", "postgresql+asyncpg://", 1)
    env.update({
        "APP_ENV": "testing", "DATABASE_URL": async_url, "ARENA_TEST_DATABASE_URL": async_url,
        "JWT_SECRET_KEY": "arena-test-only-jwt-secret-not-for-deployment", "REDIS_URL": "",
        "RUN_ALEMBIC_ON_STARTUP": "false", "RAID_WRITES_ENABLED": "true", "RAID_V2_ENABLED": "true",
        "RAID_WORKER_ENABLED": "true", "RAID_COMBAT_BRIDGE_ENABLED": "true",
        "RAID_COMBAT_BRIDGE_WORKER_ENABLED": "true", "RAID_SETTLEMENT_ENABLED": "true",
        "RAID_SETTLEMENT_WORKER_ENABLED": "true", "RAID_OUTBOX_WORKER_ENABLED": "true",
        "COMBAT_V2_AUTHORITY_MODE": "full_authority", "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY": "false",
        "COMBAT_V2_ROOM_ALLOWLIST": "", "PYTHONUNBUFFERED": "1",
    })
    return env


async def _state() -> dict[str, object]:
    conn = await asyncpg.connect(URL)
    try:
        async def scalar(query: str) -> int:
            return int(await conn.fetchval(query) or 0)
        return {
            "database": await conn.fetchval("select current_database()"),
            "revision": await conn.fetchval("select version_num from alembic_version limit 1"),
            "linkage_statuses": [dict(row) for row in await conn.fetch("select status, coalesce(outcome, '') as outcome, count(*) as count from raid_combat_linkages group by status,outcome order by status,outcome")],
            "outbox_states": [dict(row) for row in await conn.fetch("select state, count(*) as count from raid_outbox group by state order by state")],
            "battles": await scalar("select count(*) from combat_v2_battles"),
            "replays": await scalar("select count(*) from combat_v2_replay_manifests"),
            "contributions": await scalar("select count(*) from raid_contribution_snapshots"),
            "settlements": await scalar("select count(*) from raid_reward_settlements"),
            "effects": await scalar("select count(*) from raid_settlement_effects"),
            "physical_rewards": await scalar("select count(*) from raid_settlement_effects where effect_type='PHYSICAL_ITEM'"),
            "duplicate_battles": await scalar("select count(*) from (select battle_uuid from combat_v2_battles group by battle_uuid having count(*) > 1) x"),
            "duplicate_replays": await scalar("select count(*) from (select battle_uuid from combat_v2_replay_manifests group by battle_uuid having count(*) > 1) x"),
            "duplicate_contributions": await scalar("select count(*) from (select contribution_key from raid_contribution_snapshots group by contribution_key having count(*) > 1) x"),
            "duplicate_settlements": await scalar("select count(*) from (select settlement_business_key from raid_reward_settlements group by settlement_business_key having count(*) > 1) x"),
            "duplicate_effects": await scalar("select count(*) from (select effect_key from raid_settlement_effects group by effect_key having count(*) > 1) x"),
            "duplicate_physical_rewards": await scalar("select count(*) from (select physical_item_ownership_id from raid_settlement_effects where physical_item_ownership_id is not null group by physical_item_ownership_id having count(*) > 1) x"),
            "stale_claims": await scalar("select count(*) from raid_lifecycle_leases where status='CLAIMED' and lease_expires_at < current_timestamp"),
        }
    finally:
        await conn.close()


def _workers(label: str, script: str, count: int) -> list[dict[str, object]]:
    env = _environment()
    processes: list[tuple[subprocess.Popen[str], Path, Path, str]] = []
    for index in range(1, count + 1):
        worker_id = f"phase2h-{label}-{index}"
        stdout = RESULTS / f"{label}-{index}.stdout.log"
        stderr = RESULTS / f"{label}-{index}.stderr.log"
        proc = subprocess.Popen([str(PYTHON), f"scripts/{script}", "--once", "--worker-id", worker_id], cwd=SERVER, env=env, stdout=stdout.open("w", encoding="utf-8"), stderr=stderr.open("w", encoding="utf-8"))
        processes.append((proc, stdout, stderr, worker_id))
    rows = []
    for proc, stdout, stderr, worker_id in processes:
        rows.append({"pid": proc.pid, "worker_id": worker_id, "returncode": proc.wait(timeout=180), "stdout": str(stdout), "stderr": str(stderr)})
    return rows


def _reconcile() -> dict[str, object]:
    output = RESULTS / "inflight-recovery-final-reconciliation.json"
    completed = subprocess.run([str(PYTHON), "scripts/raid_readonly_reconciliation.py", "--output", str(output)], cwd=SERVER, env=_environment(), capture_output=True, text=True, timeout=120)
    return {"returncode": completed.returncode, "output": str(output), "payload": json.loads(output.read_text(encoding="utf-8")) if output.exists() else None}


async def main() -> int:
    if not (DATABASE.startswith("arena_raid_") and DATABASE.endswith("_test")):
        raise SystemExit("destination guard failed")
    RESULTS.mkdir(parents=True, exist_ok=True)
    before = await _state()
    lifecycle = _workers("lifecycle-recovery", "raid_lifecycle_worker.py", 1)
    after_lifecycle = await _state()
    combat = _workers("combat-recovery", "raid_combat_bridge_worker.py", 2)
    after_combat = await _state()
    settlement = _workers("settlement-recovery", "raid_settlement_worker.py", 2)
    after_settlement = await _state()
    pending_outbox = sum(row["count"] for row in after_settlement["outbox_states"] if row["state"] == "PENDING")
    outbox = _workers("outbox-recovery", "raid_reward_outbox_worker.py", max(1, int(pending_outbox)))
    after_outbox = await _state()
    reconciliation = _reconcile()
    duplicate_keys = ("duplicate_battles", "duplicate_replays", "duplicate_contributions", "duplicate_settlements", "duplicate_effects", "duplicate_physical_rewards")
    passed = (
        before["stale_claims"] >= 1 and after_lifecycle["stale_claims"] == 0
        and all(row["returncode"] == 0 for row in [*lifecycle, *combat, *settlement, *outbox])
        and all(after_outbox[key] == 0 for key in duplicate_keys)
        and reconciliation.get("payload", {}).get("unexplained_conflicts") == 0
        and not any(row["state"] in {"PENDING", "IN_FLIGHT"} for row in after_outbox["outbox_states"])
    )
    evidence = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(), "database": DATABASE,
        "supervisor": "direct concurrent process rehearsal only; not claimed as a production supervisor",
        "before": before, "lifecycle": lifecycle, "after_lifecycle": after_lifecycle,
        "combat_replicas": combat, "after_combat": after_combat,
        "settlement_replicas": settlement, "after_settlement": after_settlement,
        "outbox_workers": outbox, "after_outbox": after_outbox,
        "reconciliation": reconciliation.get("payload"), "passed": passed,
    }
    output = RESULTS / "inflight-recovery-evidence.json"
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
