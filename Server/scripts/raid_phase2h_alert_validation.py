"""Exercise Phase 2H alert rules on one guarded PostgreSQL rehearsal clone.

This is deliberately a *rehearsal evaluator*, not a production alert manager.
It derives the same low-cardinality signals an external Raid metrics collector
must expose, records the rule transition, applies the documented recovery, and
proves that the signal resolves.  It is guarded to the disposable port-55433
cluster and never changes ``arena_test``.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

import asyncpg


SERVER = Path(__file__).resolve().parents[1]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))
PYTHON = SERVER / ".venv-baseline" / "Scripts" / "python.exe"
RESULTS = SERVER / "test-results" / "phase2h-raid-production-conditions"


RULES = {
    "RAID_LIFECYCLE_WORKER_STALE": {
        "metric": "raid_stale_leases",
        "expression": "raid_stale_leases > 0",
        "threshold": 0,
        "for": "30s",
        "severity": "critical",
        "owner": "Raid Duty Engineer",
    },
    "RAID_COMBAT_BACKLOG_HIGH": {
        "metric": "raid_rooms_waiting_for_combat",
        "expression": "raid_rooms_waiting_for_combat >= 2",
        "threshold": 2,
        "for": "60s",
        "severity": "warning",
        "owner": "Raid Duty Engineer",
    },
    "RAID_SETTLEMENT_BACKLOG_HIGH": {
        "metric": "raid_settlement_pending",
        "expression": "raid_settlement_pending >= 2",
        "threshold": 2,
        "for": "60s",
        "severity": "critical",
        "owner": "Raid Economy On-Call",
    },
    "RAID_OUTBOX_DEAD_LETTER_PRESENT": {
        "metric": "raid_outbox_dead_letter",
        "expression": "raid_outbox_dead_letter > 0",
        "threshold": 0,
        "for": "0s",
        "severity": "critical",
        "owner": "Raid Duty Engineer",
    },
    "RAID_RECONCILIATION_NONZERO": {
        "metric": "raid_reconciliation_conflicts",
        "expression": "raid_reconciliation_conflicts > 0",
        "threshold": 0,
        "for": "0s",
        "severity": "critical",
        "owner": "Backend Incident Commander",
    },
}


def _guard(value: str) -> str:
    parsed = urlparse(value.replace("postgresql+asyncpg://", "postgresql://", 1))
    database = parsed.path.lstrip("/").split("?", 1)[0]
    if parsed.hostname != "127.0.0.1" or parsed.port != 55433 or not (database.startswith("arena_raid_") and database.endswith("_test")):
        raise SystemExit("Phase 2H alert validation requires 127.0.0.1:55433/arena_raid_*_test")
    return database


async def _signals(url: str) -> dict[str, int]:
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        combat = await conn.fetchval(
            "select count(*) from raid_combat_linkages where status in ('PENDING','FAILED_RETRYABLE')"
        )
        settlement = await conn.fetchval(
            "select count(*) from raid_combat_linkages l "
            "join raid_canonical_rooms r on r.id=l.room_id "
            "left join raid_reward_settlements s on s.combat_linkage_id=l.id "
            "where l.status='COMPLETED' and l.outcome='RAIDERS_VICTORY' and r.state='COMPLETED' and s.id is null"
        )
        stale = await conn.fetchval(
            "select count(*) from raid_lifecycle_leases where status='CLAIMED' and lease_expires_at < current_timestamp"
        )
        dead_letter = await conn.fetchval("select count(*) from raid_outbox where state='DEAD_LETTER'")
        return {
            "raid_rooms_waiting_for_combat": int(combat or 0),
            "raid_settlement_pending": int(settlement or 0),
            "raid_stale_leases": int(stale or 0),
            "raid_outbox_dead_letter": int(dead_letter or 0),
        }
    finally:
        await conn.close()


def _run(command: list[str], env: dict[str, str], timeout: int = 240) -> dict[str, object]:
    import subprocess

    done = subprocess.run(command, cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return {"command": command, "returncode": done.returncode, "stdout": done.stdout[-2000:], "stderr": done.stderr[-2000:]}


def _worker(env: dict[str, str], script: str, worker_id: str) -> dict[str, object]:
    return _run([str(PYTHON), f"scripts/{script}", "--once", "--worker-id", worker_id], env)


def _reconcile(env: dict[str, str], output: Path) -> dict[str, object]:
    result = _run([str(PYTHON), "scripts/raid_readonly_reconciliation.py", "--output", str(output)], env, 120)
    result["payload"] = json.loads(output.read_text(encoding="utf-8")) if output.exists() else None
    return result


def _record(records: list[dict[str, object]], alert: str, before: dict[str, int], after: dict[str, int], recovery: object) -> None:
    rule = RULES[alert]
    metric = str(rule["metric"])
    records.append({
        "alert": alert,
        "rule": rule,
        "before_recovery": before,
        "firing": int(before.get(metric, 0)) > int(rule["threshold"]) if "> 0" in str(rule["expression"]) else int(before.get(metric, 0)) >= int(rule["threshold"]),
        "recovery": recovery,
        "after_recovery": after,
        "resolved": int(after.get(metric, 0)) <= int(rule["threshold"]) if "> 0" in str(rule["expression"]) else int(after.get(metric, 0)) < int(rule["threshold"]),
    })


async def _repair_dead_letter(url: str) -> None:
    """Documented clone-only operator retry after inspecting the payload."""
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await conn.execute(
            "update raid_outbox set state='PENDING', attempt_count=0, lease_owner=null, lease_expires_at=null, "
            "next_retry_at=null, dead_letter_reason=null where state='DEAD_LETTER'"
        )
    finally:
        await conn.close()


async def _inject_reconciliation_fixture(url: str) -> tuple[str, str]:
    """Hide one durable manifest reference only long enough to prove detection."""
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        row = await conn.fetchrow(
            "select l.id, l.replay_manifest_id from raid_combat_linkages l "
            "where l.status='COMPLETED' and l.replay_manifest_id is not null order by l.created_at limit 1"
        )
        if row is None:
            raise RuntimeError("no completed linkage available for reconciliation fixture")
        await conn.execute("update raid_combat_linkages set replay_manifest_id=null where id=$1", row["id"])
        return str(row["id"]), str(row["replay_manifest_id"])
    finally:
        await conn.close()


async def _repair_reconciliation_fixture(url: str, linkage_id: str, replay_manifest_id: str) -> None:
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await conn.execute("update raid_combat_linkages set replay_manifest_id=$2 where id=$1", linkage_id, replay_manifest_id)
    finally:
        await conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Phase 2H clone-only alert firing/recovery rehearsal")
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--label", default="alert-validation-v1")
    args = parser.parse_args()
    database = _guard(args.database_url)
    from raid_phase2h_fault_matrix import _env, _new_room
    from raid_phase2h_stateful_matrix import _register, _start_web, _stop_web
    from app.database.session import AsyncSessionLocal
    from app.services.raid_lifecycle import RaidLifecycleWorkerService

    RESULTS.mkdir(parents=True, exist_ok=True)
    output_dir = RESULTS / args.label
    output_dir.mkdir(parents=True, exist_ok=True)
    output = RESULTS / f"{args.label}-evidence.json"
    env = _env(args.database_url)
    os.environ.update(env)
    evidence: dict[str, object] = {
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "database": database,
        "scope": "guarded clone-only SQL metric evaluator plus real HTTP and worker recovery paths",
        "rules": RULES,
        "alerts": [],
    }
    web = None
    try:
        web, base, _ = _start_web(env, args.label)
        token, user_id = _register(base)

        # Stale mandatory lifecycle worker: a normal durable lifecycle lease
        # expires, then the lifecycle recovery path releases it.
        async def stale_lease() -> None:
            async with AsyncSessionLocal() as session:
                lease = await RaidLifecycleWorkerService(session, worker_id="phase2h-alert-lifecycle").claim_lease(
                    lease_key=f"phase2h-alert-stale:{uuid4()}", subject_type="ALERT_REHEARSAL", subject_id="lifecycle", lease_seconds=1
                )
                assert lease is not None
        asyncio.run(stale_lease())
        time.sleep(1.2)
        before = asyncio.run(_signals(args.database_url))
        recovery = _worker(env, "raid_lifecycle_worker.py", "phase2h-alert-stale-recovery")
        after = asyncio.run(_signals(args.database_url))
        _record(evidence["alerts"], "RAID_LIFECYCLE_WORKER_STALE", before, after, recovery)

        # A two-item Combat burst crosses the calibrated queue threshold.
        combat_seeds = [_new_room(base, token, user_id, env, stop="combat_pending") for _ in range(2)]
        before = asyncio.run(_signals(args.database_url))
        recovery = [_worker(env, "raid_combat_bridge_worker.py", f"phase2h-alert-combat-{index}") for index in range(2)]
        after = asyncio.run(_signals(args.database_url))
        _record(evidence["alerts"], "RAID_COMBAT_BACKLOG_HIGH", before, after, recovery)
        # Drain the first pair before independently measuring the settlement
        # backlog.  This keeps the latter's two eligible rows unambiguous.
        evidence["combat_backlog_cleanup"] = [
            _worker(env, "raid_settlement_worker.py", f"phase2h-alert-combat-cleanup-{index}")
            for index in range(2)
        ]

        # Build a separate two-item completed-linkage burst.  These normal
        # bridge executions create the exact settlement work that the worker
        # is responsible for claiming; nothing is inserted synthetically.
        settlement_seeds = [_new_room(base, token, user_id, env, stop="settlement_pending") for _ in range(2)]
        before = asyncio.run(_signals(args.database_url))
        recovery = [_worker(env, "raid_settlement_worker.py", f"phase2h-alert-settlement-{index}") for index in range(2)]
        after = asyncio.run(_signals(args.database_url))
        _record(evidence["alerts"], "RAID_SETTLEMENT_BACKLOG_HIGH", before, after, recovery)

        # A callback timeout with one allowed attempt produces a real durable
        # DEAD_LETTER.  The documented operator recovery requeues the checked
        # payload in this disposable clone; normal outbox workers then deliver.
        outbox_seed = _new_room(base, token, user_id, env, stop="outbox_pending")
        fault_env = {**env, "RAID_OUTBOX_MAX_ATTEMPTS": "1"}
        fault = _run([str(PYTHON), "scripts/raid_phase2h_fault_child.py", "--point", "outbox_publication_timeout", "--worker-id", "phase2h-alert-dead-letter", "--linkage-id", str(outbox_seed["linkage_id"])], fault_env)
        if fault["returncode"] != 0:
            raise RuntimeError(f"dead-letter fault did not complete: {fault}")
        before = asyncio.run(_signals(args.database_url))
        asyncio.run(_repair_dead_letter(args.database_url))
        recovery = {"operator_requeue": "completed", "workers": [_worker(env, "raid_reward_outbox_worker.py", f"phase2h-alert-outbox-{index}") for index in range(3)]}
        after = asyncio.run(_signals(args.database_url))
        _record(evidence["alerts"], "RAID_OUTBOX_DEAD_LETTER_PRESENT", before, after, recovery)

        # The fixture alters no economic result: it temporarily removes a
        # pointer to an already durable replay, verifies the read-only
        # reconciliation rule, then restores that exact original pointer.
        linkage_id, manifest_id = asyncio.run(_inject_reconciliation_fixture(args.database_url))
        before_reconciliation = _reconcile(env, output_dir / "reconciliation-firing.json")["payload"]
        before = {**asyncio.run(_signals(args.database_url)), "raid_reconciliation_conflicts": int(before_reconciliation["unexplained_conflicts"])}
        asyncio.run(_repair_reconciliation_fixture(args.database_url, linkage_id, manifest_id))
        after_reconciliation = _reconcile(env, output_dir / "reconciliation-resolved.json")["payload"]
        after = {**asyncio.run(_signals(args.database_url)), "raid_reconciliation_conflicts": int(after_reconciliation["unexplained_conflicts"])}
        _record(evidence["alerts"], "RAID_RECONCILIATION_NONZERO", before, after, {"fixture": "replay_manifest_pointer_temporarily_cleared", "restored_linkage_id": linkage_id})

        final_reconciliation = _reconcile(env, output_dir / "final-reconciliation.json")["payload"]
        evidence["final_reconciliation"] = final_reconciliation
        evidence["passed"] = (
            all(bool(row["firing"]) and bool(row["resolved"]) for row in evidence["alerts"])
            and int(final_reconciliation["unexplained_conflicts"]) == 0
        )
        evidence["sampled_terminal_linkages"] = [str(row["linkage_id"]) for row in combat_seeds + settlement_seeds + [outbox_seed]]
    except Exception as exc:
        evidence["passed"] = False
        evidence["error_type"] = type(exc).__name__
        evidence["error"] = str(exc)
    finally:
        if web is not None:
            evidence["web_exit"] = _stop_web(web)
        output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")

    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if evidence.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
