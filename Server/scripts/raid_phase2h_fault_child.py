"""Process-kill fault child used only against the isolated Phase 2H clone."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from urllib.parse import urlparse

import httpx


SERVER = Path(__file__).resolve().parents[1]
if str(SERVER) not in sys.path:
    sys.path.insert(0, str(SERVER))


def _guard() -> None:
    value = os.environ.get("DATABASE_URL", "")
    database = urlparse(value.replace("postgresql+asyncpg://", "postgresql://", 1)).path.lstrip("/")
    if not (database.startswith("arena_raid_") and database.endswith("_test")):
        raise SystemExit("Phase 2H fault child requires an isolated arena_raid_*_test database")


async def _combat_claim_then_die(worker_id: str) -> None:
    from app.database.session import AsyncSessionLocal
    from app.services.raid_combat_bridge import RaidCombatBridgeService

    async with AsyncSessionLocal() as session:
        linkage = await RaidCombatBridgeService(session, worker_id=worker_id).claim_pending(actor=None)
        print(json.dumps({"point": "combat_claim_acquired", "worker_id": worker_id, "linkage_id": getattr(linkage, "id", None)}), flush=True)
    # Commit happened inside claim_pending.  Deliberately bypass all worker
    # cleanup immediately after that durable boundary.
    os._exit(70)


async def _lifecycle_claim_then_die(worker_id: str, incarnation_id: str) -> None:
    from app.database.session import AsyncSessionLocal
    from app.services.raid_lifecycle import RaidLifecycleWorkerService

    async with AsyncSessionLocal() as session:
        lease = await RaidLifecycleWorkerService(session, worker_id=worker_id).claim_lease(
            lease_key=f"incarnation:{incarnation_id}", subject_type="INCARNATION",
            subject_id=incarnation_id, lease_seconds=1,
        )
        assert lease is not None
        print(json.dumps({"point": "lifecycle_lease_acquired", "worker_id": worker_id, "lease_id": lease.id}), flush=True)
    os._exit(70)


async def _settlement_claim_then_die(worker_id: str) -> None:
    from app.database.session import AsyncSessionLocal
    from app.services.raid_settlement_worker import RaidSettlementWorkerService

    async with AsyncSessionLocal() as session:
        linkage = await RaidSettlementWorkerService(session, worker_id=worker_id).claim_pending()
        assert linkage is not None
        print(json.dumps({"point": "settlement_lease_acquired", "worker_id": worker_id, "linkage_id": linkage.id}), flush=True)
    os._exit(70)


async def _outbox_claim_then_die(worker_id: str) -> None:
    from app.database.session import AsyncSessionLocal
    from app.services.raid_reward_settlement import RaidRewardOutboxService

    async with AsyncSessionLocal() as session:
        row = await RaidRewardOutboxService(session).claim_pending(worker_id=worker_id)
        assert row is not None
        print(json.dumps({"point": "outbox_lease_acquired", "worker_id": worker_id, "outbox_id": row.id}), flush=True)
    os._exit(70)


async def _project(linkage_id: str) -> None:
    from app.database.session import AsyncSessionLocal
    from app.services.raid_contribution import RaidContributionService

    async with AsyncSessionLocal() as session:
        await RaidContributionService(session).project(linkage_id, commit=True)


async def _settle(linkage_id: str, worker_id: str) -> None:
    from app.database.session import AsyncSessionLocal
    from app.services.raid_reward_settlement import RaidRewardSettlementService
    from app.services.raid_settlement_worker import RaidSettlementWorkerService

    async with AsyncSessionLocal() as session:
        claim = await RaidSettlementWorkerService(session, worker_id=worker_id).claim_pending()
        if claim is None or claim.id != linkage_id:
            if claim is not None:
                await RaidSettlementWorkerService(session, worker_id=worker_id).release_lease(
                    claim.id, attempt_count=claim.attempt_count)
            raise RuntimeError("The controlled settlement is not the next eligible linkage")
        await RaidRewardSettlementService(session, worker_id=worker_id).settle(
            linkage_id, actor={"role": "worker"}, lease_attempt=claim.attempt_count,
        )


async def _outbox_timeout(worker_id: str) -> None:
    from app.database.session import AsyncSessionLocal
    from app.services.raid_reward_settlement import RaidRewardOutboxService, RaidSettlementError

    async def timeout(_: object) -> None:
        raise TimeoutError("phase2h controlled outbox publication timeout")

    async with AsyncSessionLocal() as session:
        service = RaidRewardOutboxService(session)
        row = await service.claim_pending(worker_id=worker_id)
        assert row is not None
        try:
            await service.deliver(row.id, worker_id=worker_id, attempt_count=row.attempt_count, callback=timeout)
        except RaidSettlementError as error:
            print(json.dumps({"point": "outbox_publication_timeout", "worker_id": worker_id, "outbox_id": row.id, "code": error.code}), flush=True)
            return
        raise AssertionError("controlled timeout did not fail delivery")


def _lock_then_die(base: str, token: str, room_id: str, key: str) -> None:
    response = httpx.post(
        f"{base}/raid-v2/rooms/{room_id}/lock",
        headers={"Authorization": f"Bearer {token}", "Idempotency-Key": key},
        json={}, timeout=20.0,
    )
    print(json.dumps({"point": "room_locked_before_combat_claim", "status_code": response.status_code, "body": response.json()}), flush=True)
    if response.status_code != 200:
        raise SystemExit(2)
    os._exit(70)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--point",
        choices=(
            "combat_claim_acquired", "lifecycle_lease_acquired",
            "settlement_lease_acquired", "outbox_lease_acquired",
            "contribution_calculation_claim", "first_reward_effect",
            "physical_item_materialization", "settlement_before_commit",
            "after_settlement_commit",
            "outbox_publication_timeout", "room_locked_before_combat_claim",
        ),
        required=True,
    )
    parser.add_argument("--worker-id", required=True)
    parser.add_argument("--linkage-id", default=None)
    parser.add_argument("--incarnation-id", default=None)
    parser.add_argument("--base", default=None)
    parser.add_argument("--token", default=None)
    parser.add_argument("--room-id", default=None)
    parser.add_argument("--idempotency-key", default=None)
    args = parser.parse_args()
    _guard()
    if args.point == "combat_claim_acquired":
        asyncio.run(_combat_claim_then_die(args.worker_id))
    elif args.point == "lifecycle_lease_acquired":
        if not args.incarnation_id:
            parser.error("--incarnation-id is required for lifecycle_lease_acquired")
        asyncio.run(_lifecycle_claim_then_die(args.worker_id, args.incarnation_id))
    elif args.point == "settlement_lease_acquired":
        asyncio.run(_settlement_claim_then_die(args.worker_id))
    elif args.point == "outbox_lease_acquired":
        asyncio.run(_outbox_claim_then_die(args.worker_id))
    elif args.point == "outbox_publication_timeout":
        asyncio.run(_outbox_timeout(args.worker_id))
    elif args.point == "room_locked_before_combat_claim":
        if not all((args.base, args.token, args.room_id, args.idempotency_key)):
            parser.error("--base, --token, --room-id, and --idempotency-key are required for room lock fault")
        _lock_then_die(args.base, args.token, args.room_id, args.idempotency_key)
    elif args.point == "contribution_calculation_claim":
        if not args.linkage_id:
            parser.error("--linkage-id is required for contribution_calculation_claim")
        asyncio.run(_project(args.linkage_id))
    else:
        if not args.linkage_id:
            parser.error("--linkage-id is required for settlement fault points")
        asyncio.run(_settle(args.linkage_id, args.worker_id))
    # Claim/lock/process-fault points use ``os._exit(70)`` at the precise
    # durable boundary.  The publication-timeout point is deliberately a
    # handled application timeout and therefore exits successfully after it
    # has committed the retryable outbox state.
    return 0 if args.point == "outbox_publication_timeout" else 70


if __name__ == "__main__":
    raise SystemExit(main())
