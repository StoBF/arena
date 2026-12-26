"""Prove per-role two-replica serialization on a guarded Phase 2H clone."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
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


def _guard(url: str) -> str:
    database = urlparse(url.replace("postgresql+asyncpg://", "postgresql://", 1)).path.lstrip("/").split("?", 1)[0]
    if not (database.startswith("arena_raid_") and database.endswith("_test")):
        raise SystemExit(f"replica rehearsal requires arena_raid_*_test, got {database!r}")
    return database


def _enabled_env(url: str) -> dict[str, str]:
    from raid_phase2h_stateful_matrix import _env
    return _env(url, drain_only=False)


def _parallel(env: dict[str, str], script: str, label: str, count: int = 2) -> list[dict[str, object]]:
    procs: list[tuple[subprocess.Popen[str], Path, Path, str]] = []
    for index in range(1, count + 1):
        worker_id = f"phase2h-replica-{label}-{index}-{uuid4().hex[:8]}"
        stdout = RESULTS / f"replica-{label}-{index}.stdout.log"
        stderr = RESULTS / f"replica-{label}-{index}.stderr.log"
        proc = subprocess.Popen([str(PYTHON), f"scripts/{script}", "--once", "--worker-id", worker_id], cwd=SERVER, env=env, stdout=stdout.open("w", encoding="utf-8"), stderr=stderr.open("w", encoding="utf-8"))
        procs.append((proc, stdout, stderr, worker_id))
    result = []
    for proc, stdout, stderr, worker_id in procs:
        result.append({"pid": proc.pid, "worker_id": worker_id, "returncode": proc.wait(timeout=240), "stdout": str(stdout), "stderr": str(stderr)})
    return result


def _single(env: dict[str, str], script: str, label: str) -> dict[str, object]:
    return _parallel(env, script, label, 1)[0]


def _child_lifecycle_claim(env: dict[str, str], incarnation_id: str) -> dict[str, object]:
    program = (
        "import asyncio, os\n"
        "from app.database.session import AsyncSessionLocal\n"
        "from app.services.raid_lifecycle import RaidLifecycleWorkerService\n"
        "async def main():\n"
        " async with AsyncSessionLocal() as session:\n"
        f"  lease=await RaidLifecycleWorkerService(session, worker_id='phase2h-lifecycle-killed').claim_lease(lease_key='incarnation:{incarnation_id}', subject_type='INCARNATION', subject_id={incarnation_id!r}, lease_seconds=1)\n"
        "  assert lease is not None\n"
        "asyncio.run(main())\n"
        "os._exit(70)\n"
    )
    done = subprocess.run([str(PYTHON), "-c", program], cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    return {"returncode": done.returncode, "stdout": done.stdout[-2000:], "stderr": done.stderr[-2000:]}


def _child_outbox_claim(env: dict[str, str]) -> dict[str, object]:
    program = (
        "import asyncio, os\n"
        "from app.database.session import AsyncSessionLocal\n"
        "from app.services.raid_reward_settlement import RaidRewardOutboxService\n"
        "async def main():\n"
        " async with AsyncSessionLocal() as session:\n"
        "  row=await RaidRewardOutboxService(session).claim_pending(worker_id='phase2h-outbox-killed')\n"
        "  assert row is not None\n"
        "asyncio.run(main())\n"
        "os._exit(70)\n"
    )
    done = subprocess.run([str(PYTHON), "-c", program], cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
    return {"returncode": done.returncode, "stdout": done.stdout[-2000:], "stderr": done.stderr[-2000:]}


async def _set_incarnation_scheduled(url: str, incarnation_id: str) -> None:
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        await conn.execute("update raid_boss_incarnations set state='SCHEDULED', spawned_at=null, challenged_at=null, current_challenge_room_id=null where id=$1", incarnation_id)
    finally:
        await conn.close()


async def _role_counts(url: str, room_id: str | None = None, incarnation_id: str | None = None) -> dict[str, object]:
    conn = await asyncpg.connect(url.replace("postgresql+asyncpg://", "postgresql://", 1))
    try:
        if incarnation_id:
            return {
                "incarnation_state": await conn.fetchval("select state from raid_boss_incarnations where id=$1", incarnation_id),
                "open_transitions": int(await conn.fetchval("select count(*) from raid_lifecycle_transitions where incarnation_id=$1 and operation='INCARNATION_OPEN'", incarnation_id) or 0),
                "lease": dict(await conn.fetchrow("select status,attempt_count from raid_lifecycle_leases where lease_key=$1", f"incarnation:{incarnation_id}")),
            }
        assert room_id is not None
        linkage = await conn.fetchrow("select id,status,outcome,combat_battle_uuid from raid_combat_linkages where room_id=$1", room_id)
        settlement = await conn.fetchrow("select id,state from raid_reward_settlements where room_id=$1", room_id)
        battle_count = int(await conn.fetchval("select count(*) from combat_v2_battles where battle_uuid=(select combat_battle_uuid from raid_combat_linkages where room_id=$1)", room_id) or 0)
        replay_count = int(await conn.fetchval("select count(*) from combat_v2_replay_manifests where battle_id in (select id from combat_v2_battles where battle_uuid=(select combat_battle_uuid from raid_combat_linkages where room_id=$1))", room_id) or 0)
        contribution_count = int(await conn.fetchval("select count(*) from raid_contribution_snapshots where room_id=$1", room_id) or 0)
        settlement_count = int(await conn.fetchval("select count(*) from raid_reward_settlements where room_id=$1", room_id) or 0)
        effect_count = int(await conn.fetchval("select count(*) from raid_settlement_effects where settlement_id in (select id from raid_reward_settlements where room_id=$1)", room_id) or 0)
        physical_count = int(await conn.fetchval("select count(*) from raid_settlement_effects where settlement_id in (select id from raid_reward_settlements where room_id=$1) and effect_type='PHYSICAL_ITEM'", room_id) or 0)
        outbox = [dict(row) for row in await conn.fetch("select state,count(*)::int as count from raid_outbox where aggregate_id in (select id from raid_reward_settlements where room_id=$1) group by state order by state", room_id)]
        leases = [dict(row) for row in await conn.fetch("select subject_type,status,count(*)::int as count from raid_lifecycle_leases where subject_id=$1 group by subject_type,status order by subject_type,status", str(linkage["id"]) if linkage else "")]
        return {"linkage": dict(linkage) if linkage else None, "settlement": dict(settlement) if settlement else None, "battle_count": battle_count, "replay_count": replay_count, "contribution_count": contribution_count, "settlement_count": settlement_count, "effect_count": effect_count, "physical_count": physical_count, "outbox": outbox, "leases": leases}
    finally:
        await conn.close()


def _clean_reconciliation(env: dict[str, str], output: Path) -> dict[str, object]:
    done = subprocess.run([str(PYTHON), "scripts/raid_readonly_reconciliation.py", "--output", str(output)], cwd=SERVER, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    payload = json.loads(output.read_text(encoding="utf-8")) if output.exists() else None
    return {"returncode": done.returncode, "payload": payload}


def _new_pending(base: str, token: str, user_id: int, env: dict[str, str], *, stop: str) -> dict[str, object]:
    from raid_phase2h_stateful_matrix import _seed, _create_to
    fixture = asyncio.run(_seed(user_id))
    created = _create_to(base, token, fixture, env, "combat_pending")
    room_id = str(created["room_id"])
    if stop in {"settlement_pending", "outbox_pending"}:
        result = _single(env, "raid_combat_bridge_worker.py", f"seed-combat-{uuid4().hex[:8]}")
        if result["returncode"] != 0:
            raise RuntimeError(f"combat seed failed: {result}")
    if stop == "outbox_pending":
        result = _single(env, "raid_settlement_worker.py", f"seed-settlement-{uuid4().hex[:8]}")
        if result["returncode"] != 0:
            raise RuntimeError(f"settlement seed failed: {result}")
    return {"room_id": room_id, "fixture": fixture, "created": created}


def _keep_one_outbox_pending(env: dict[str, str]) -> dict[str, object]:
    delivered = _single(env, "raid_reward_outbox_worker.py", f"seed-outbox-{uuid4().hex[:8]}")
    if delivered["returncode"] != 0:
        raise RuntimeError(f"outbox seed delivery failed: {delivered}")
    return delivered


def _drain_all_outbox(env: dict[str, str]) -> list[dict[str, object]]:
    """Clear prior scenario notifications before a global claim rehearsal."""
    return [_single(env, "raid_reward_outbox_worker.py", f"cleanup-outbox-{index}-{uuid4().hex[:8]}") for index in range(8)]


def _settle_existing_then_drain_outbox(env: dict[str, str]) -> dict[str, object]:
    """Close previous Combat scenarios before testing settlement contention.

    The replication gate must contain exactly one eligible business operation
    per role.  Serially closing preceding Combat scenarios prevents a later
    settlement race from becoming a workload test across unrelated rooms.
    """
    settlements = [_single(env, "raid_settlement_worker.py", f"cleanup-settlement-{index}-{uuid4().hex[:8]}") for index in range(8)]
    outbox = _drain_all_outbox(env)
    if any(row["returncode"] != 0 for row in [*settlements, *outbox]):
        raise RuntimeError(f"could not isolate settlement candidate: {settlements} {outbox}")
    return {"settlements": settlements, "outbox": outbox}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--label", default="replica-serialization-v1")
    args = parser.parse_args()
    database = _guard(args.database_url)
    if not PYTHON.exists():
        raise SystemExit(f"canonical Python unavailable: {PYTHON}")
    from raid_phase2h_stateful_matrix import _register, _start_web, _stop_web, _seed
    env = _enabled_env(args.database_url)
    output_dir = RESULTS / args.label
    output_dir.mkdir(parents=True, exist_ok=True)
    evidence: dict[str, object] = {"generated_at_utc": datetime.now(timezone.utc).isoformat(), "database": database, "roles": {}}
    web, base, _ = _start_web(env, args.label)
    try:
        token, user_id = _register(base)
        # Lifecycle: two workers race for a due incarnation, then a second one
        # recovers a killed claim after lease expiry.
        lifecycle_fixture = asyncio.run(_seed(user_id))
        incarnation_id = str(lifecycle_fixture["incarnation_id"])
        asyncio.run(_set_incarnation_scheduled(args.database_url, incarnation_id))
        lifecycle = {"two_replicas": _parallel(env, "raid_lifecycle_worker.py", "lifecycle-race")}
        lifecycle["after_race"] = asyncio.run(_role_counts(args.database_url, incarnation_id=incarnation_id))
        recovery_fixture = asyncio.run(_seed(user_id))
        recovery_id = str(recovery_fixture["incarnation_id"])
        asyncio.run(_set_incarnation_scheduled(args.database_url, recovery_id))
        lifecycle["killed_claim"] = _child_lifecycle_claim(env, recovery_id)
        time.sleep(1.35)
        lifecycle["recovery_replicas"] = _parallel(env, "raid_lifecycle_worker.py", "lifecycle-recovery")
        lifecycle["after_recovery"] = asyncio.run(_role_counts(args.database_url, incarnation_id=recovery_id))
        lifecycle["passed"] = all(row["returncode"] == 0 for row in [*lifecycle["two_replicas"], *lifecycle["recovery_replicas"]]) and lifecycle["killed_claim"]["returncode"] == 70 and lifecycle["after_race"]["incarnation_state"] == "ALIVE" and lifecycle["after_race"]["open_transitions"] == 1 and lifecycle["after_recovery"]["incarnation_state"] == "ALIVE" and lifecycle["after_recovery"]["open_transitions"] == 1
        evidence["roles"]["lifecycle"] = lifecycle

        # Combat: a pair race one linkage, followed by an actual winner death
        # at the durable claim boundary and lease-safe recovery.
        combat_seed = _new_pending(base, token, user_id, env, stop="combat_pending")
        combat = {"two_replicas": _parallel(env, "raid_combat_bridge_worker.py", "combat-race")}
        combat["after_race"] = asyncio.run(_role_counts(args.database_url, room_id=str(combat_seed["room_id"])))
        combat_recovery_seed = _new_pending(base, token, user_id, env, stop="combat_pending")
        from raid_phase2h_stateful_matrix import _claim_then_die
        combat["killed_claim"] = _claim_then_die(env, kind="combat", worker_id=f"replica-combat-killed-{uuid4().hex[:8]}")
        time.sleep(1.35)
        combat["recovery_lifecycle"] = _single(env, "raid_lifecycle_worker.py", "combat-recovery-lifecycle")
        combat["recovery_replicas"] = _parallel(env, "raid_combat_bridge_worker.py", "combat-recovery")
        combat["after_recovery"] = asyncio.run(_role_counts(args.database_url, room_id=str(combat_recovery_seed["room_id"])))
        combat["passed"] = all(row["returncode"] == 0 for row in [*combat["two_replicas"], combat["recovery_lifecycle"], *combat["recovery_replicas"]]) and combat["killed_claim"]["returncode"] == 70 and all(combat[key]["battle_count"] == 1 and combat[key]["replay_count"] == 1 for key in ("after_race", "after_recovery"))
        evidence["roles"]["combat"] = combat
        evidence["settlement_candidate_isolation"] = _settle_existing_then_drain_outbox(env)

        # Settlement: again one actual room and a stopped claimed winner.
        settlement_seed = _new_pending(base, token, user_id, env, stop="settlement_pending")
        settlement = {"two_replicas": _parallel(env, "raid_settlement_worker.py", "settlement-race")}
        settlement["after_race"] = asyncio.run(_role_counts(args.database_url, room_id=str(settlement_seed["room_id"])))
        settlement_recovery_seed = _new_pending(base, token, user_id, env, stop="settlement_pending")
        from raid_phase2h_stateful_matrix import _claim_then_die as claim_then_die
        settlement["killed_claim"] = claim_then_die(env, kind="settlement", worker_id=f"replica-settlement-killed-{uuid4().hex[:8]}")
        time.sleep(1.35)
        settlement["recovery_lifecycle"] = _single(env, "raid_lifecycle_worker.py", "settlement-recovery-lifecycle")
        settlement["recovery_replicas"] = _parallel(env, "raid_settlement_worker.py", "settlement-recovery")
        settlement["after_recovery"] = asyncio.run(_role_counts(args.database_url, room_id=str(settlement_recovery_seed["room_id"])))
        settlement["outbox_cleanup"] = _drain_all_outbox(env)
        settlement["passed"] = all(row["returncode"] == 0 for row in [*settlement["two_replicas"], settlement["recovery_lifecycle"], *settlement["recovery_replicas"]]) and settlement["killed_claim"]["returncode"] == 70 and all(settlement[key]["settlement_count"] == 1 for key in ("after_race", "after_recovery"))
        evidence["roles"]["settlement"] = settlement

        # Outbox: leave exactly one eligible event and make two workers race;
        # then repeat after a durable killed claim.
        outbox_seed = _new_pending(base, token, user_id, env, stop="outbox_pending")
        outbox = {"pre_deliver_one": _keep_one_outbox_pending(env), "two_replicas": _parallel(env, "raid_reward_outbox_worker.py", "outbox-race")}
        outbox["after_race"] = asyncio.run(_role_counts(args.database_url, room_id=str(outbox_seed["room_id"])))
        outbox_recovery_seed = _new_pending(base, token, user_id, env, stop="outbox_pending")
        outbox["pre_deliver_one_recovery"] = _keep_one_outbox_pending(env)
        outbox["killed_claim"] = _child_outbox_claim(env)
        time.sleep(1.35)
        outbox["recovery_lifecycle"] = _single(env, "raid_lifecycle_worker.py", "outbox-recovery-lifecycle")
        outbox["recovery_replicas"] = _parallel(env, "raid_reward_outbox_worker.py", "outbox-recovery")
        outbox["after_recovery"] = asyncio.run(_role_counts(args.database_url, room_id=str(outbox_recovery_seed["room_id"])))
        def all_delivered(counts: dict[str, object]) -> bool:
            return counts["outbox"] and all(row["state"] == "DELIVERED" for row in counts["outbox"])
        outbox["passed"] = all(row["returncode"] == 0 for row in [*outbox["two_replicas"], outbox["recovery_lifecycle"], *outbox["recovery_replicas"]]) and outbox["killed_claim"]["returncode"] == 70 and all_delivered(outbox["after_race"]) and all_delivered(outbox["after_recovery"])
        evidence["roles"]["outbox"] = outbox

        reconciliation = _clean_reconciliation(env, output_dir / "final-reconciliation.json")
        evidence["final_reconciliation"] = reconciliation["payload"]
        evidence["passed"] = all(row["passed"] for row in evidence["roles"].values()) and reconciliation.get("payload", {}).get("unexplained_conflicts") == 0
    finally:
        _stop_web(web)
    output = RESULTS / f"{args.label}-evidence.json"
    output.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    return 0 if evidence.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
