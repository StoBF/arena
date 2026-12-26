"""Read-only Phase 2E reward reconciliation command."""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

from app.database.session import AsyncSessionLocal
from app.services.raid_reward_reconciliation import RaidRewardReconciliationService


async def run() -> int:
    async with AsyncSessionLocal() as session:
        result = await RaidRewardReconciliationService(session).collect()
    print(json.dumps(result, sort_keys=True, indent=2))
    return 0 if not any(result.values()) else 2


def main() -> int:
    argparse.ArgumentParser(description="Read-only canonical raid reward reconciliation").parse_args()
    return asyncio.run(run())


if __name__ == "__main__":
    raise SystemExit(main())
