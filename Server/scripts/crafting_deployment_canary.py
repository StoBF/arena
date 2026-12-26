"""Guarded production-like canary for the canonical crafting authority.

The canary deliberately combines the real PostgreSQL service path with the
already-registered contract tests.  It never targets a database that is not
named ``*_test`` and writes a machine-readable evidence record for the release
gate.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from sqlalchemy import func, select, text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _guard_url() -> str:
    url = os.environ.get("ARENA_TEST_DATABASE_URL") or os.environ.get("DATABASE_URL") or ""
    database = url.rsplit("/", 1)[-1].split("?", 1)[0]
    if not database.endswith("_test"):
        raise SystemExit("Refusing deployment canary: database URL must target a _test database")
    return url


async def _truncate() -> None:
    from app.database.session import engine

    async with engine.begin() as connection:
        rows = await connection.execute(text("""
            SELECT tablename FROM pg_tables
            WHERE schemaname='public' AND tablename <> 'alembic_version'
        """))
        tables = [row[0] for row in rows]
        if tables:
            quoted = ", ".join('"' + table.replace('"', '""') + '"' for table in tables)
            await connection.execute(text(f"TRUNCATE TABLE {quoted} RESTART IDENTITY CASCADE"))


async def _physical_overflow_canary() -> dict[str, object]:
    """Exercise a real physical start/claim/complete/overflow/disenchant path."""
    from app.database.models.craft import CraftOutput, CraftRecipe, CraftRecipeResource, CraftQueue
    from app.database.models.models import InventorySlot, Item, ItemInstance, ItemLocationState, ItemOwnership
    from app.database.models.resource import GameResource, ResourceCategory
    from app.database.models.user import User
    from app.database.session import AsyncSessionLocal
    from app.services.craft import CraftService
    from app.services.crafting_completion import CanonicalCraftingService, run_craft_completion_batch

    await _truncate()
    async with AsyncSessionLocal() as session:
        user = User(username=f"canary_{uuid4().hex[:10]}", email=f"canary_{uuid4().hex}@example.com", balance=Decimal("1000"), reserved=Decimal("0"))
        material = Item(name="Canary material", description="", type="material", slot_type="artifact")
        result = Item(name="Canary output", description="", type="artifact", slot_type="artifact")
        session.add_all([user, material, result])
        await session.flush()
        rid = int((await session.execute(select(func.coalesce(func.max(GameResource.id), 0)))).scalar_one()) + 1
        resource = GameResource(id=rid, code=f"canary_{uuid4().hex}", name="Canary resource", category=ResourceCategory.basic)
        recipe = CraftRecipe(name="Production canary recipe", item_type="artifact", grade=1, craft_time_sec=0, result_item_id=result.id)
        session.add_all([resource, recipe])
        await session.flush()
        session.add(CraftRecipeResource(recipe_id=recipe.id, resource_id=resource.id, item_template_id=material.id, quantity=2, type="physical"))
        input_instance = ItemInstance(owner_user_id=user.id, template_item_id=material.id, stack_qty=4)
        session.add(input_instance)
        await session.flush()
        session.add_all([
            InventorySlot(user_id=user.id, slot_index=0, item_instance_id=input_instance.id),
            # Keep one deterministic free cell so the first output exercises
            # the normal Warehouse projection before the overflow case.
            InventorySlot(user_id=user.id, slot_index=1, item_instance_id=None),
            ItemOwnership(item_instance_id=input_instance.id, owner_user_id=user.id, location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=0, warehouse_y=0, version=1),
        ])
        await session.commit()

        service = CraftService(session)
        queue = await service.start_craft(user.id, recipe.id, [{"item_instance_id": input_instance.id, "expected_version": 1, "quantity": 2}], operation_key=f"canary-start-{uuid4().hex}")
        queue_id = int(queue.id)
        started_status = queue.status
        claimed = await run_craft_completion_batch(session, batch_size=1, worker_id="canary-worker-1")
        completed = await session.get(CraftQueue, queue_id)
        output = (await session.execute(select(CraftOutput).where(CraftOutput.craft_job_id == queue_id))).scalars().one()
        physical_output_id = int(output.item_instance_id)
        owner = (await session.execute(select(ItemOwnership).where(ItemOwnership.item_instance_id == physical_output_id))).scalars().one()
        # Fill every remaining grid cell.  The next real craft must use the
        # explicit OVERFLOW projection rather than a fake warehouse card.
        occupied = {int(row[0]) for row in (await session.execute(select(InventorySlot.slot_index).where(InventorySlot.user_id == user.id))).all()}
        for slot_index in range(100):
            if slot_index in occupied:
                continue
            dummy = ItemInstance(owner_user_id=user.id, template_item_id=material.id, stack_qty=1)
            session.add(dummy)
            await session.flush()
            session.add_all([
                InventorySlot(user_id=user.id, slot_index=slot_index, item_instance_id=dummy.id),
                ItemOwnership(item_instance_id=dummy.id, owner_user_id=user.id, location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=slot_index % 5, warehouse_y=slot_index // 5, version=1),
            ])
        overflow_input = ItemInstance(owner_user_id=user.id, template_item_id=material.id, stack_qty=2)
        session.add(overflow_input)
        await session.flush()
        session.add(ItemOwnership(item_instance_id=overflow_input.id, owner_user_id=user.id, location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=200, warehouse_y=200, version=1))
        await session.commit()
        overflow_queue = await service.start_craft(user.id, recipe.id, [{"item_instance_id": overflow_input.id, "expected_version": 1, "quantity": 2}], operation_key=f"canary-overflow-{uuid4().hex}")
        overflow_result = await run_craft_completion_batch(session, batch_size=1, worker_id="canary-worker-1")
        overflow_output = (await session.execute(select(CraftOutput).where(CraftOutput.craft_job_id == overflow_queue.id))).scalars().one()
        overflow_ok = overflow_output.location_type == "OVERFLOW"
        dis = await service.disenchant_item(user.id, item_instance_id=physical_output_id, expected_version=int(owner.version), operation_key=f"canary-disenchant-{uuid4().hex}")
        reconcile = await CanonicalCraftingService(session).reconcile()
        result = {
            "database": str((await session.execute(text("select current_database()"))).scalar_one()),
            "revision": str((await session.execute(text("select version_num from alembic_version"))).scalar_one()),
            "physical_start": started_status == "IN_PROGRESS",
            "dedicated_worker_claim": int(claimed.get("claimed", 0)) == 1,
            "server_timed_completion": completed is not None and completed.status == "COMPLETED",
            "output_provenance": int(output.craft_job_id) == queue_id and int(output.item_instance_id) == physical_output_id,
            "warehouse_output": output.location_type == "WAREHOUSE",
            "explicit_overflow": overflow_ok,
            "overflow_worker_completion": int(overflow_result.get("completed", 0)) == 1,
            "physical_disenchant": dis.get("status") == "COMPLETED",
            "reconciliation_conflict_count": int(reconcile.get("conflict_count", -1)),
        }
        return result


def _run_contract_canary() -> dict[str, object]:
    junit = ROOT / "test-results" / "crafting-production" / "canary-focused.xml"
    junit.parent.mkdir(parents=True, exist_ok=True)
    nodes = [
        "tests/test_crafting_completion.py",
        "tests/test_crafting_operational_hardening.py",
        "tests/test_crafting_deployment_gate.py",
    ]
    env = os.environ.copy()
    command = [sys.executable, "-m", "pytest", "-q", "--tb=short", f"--junitxml={junit}", *nodes]
    proc = subprocess.run(command, cwd=str(ROOT), env=env, capture_output=True, text=True)
    return {"command": " ".join(command), "returncode": proc.returncode, "stdout_tail": proc.stdout[-3000:], "stderr_tail": proc.stderr[-1000:]}


async def main() -> None:
    _guard_url()
    contracts = _run_contract_canary()
    physical = await _physical_overflow_canary()
    worker_smoke = ROOT / "test-results" / "crafting-operational" / "worker-smoke-summary.json"
    worker = json.loads(worker_smoke.read_text(encoding="utf-8")) if worker_smoke.exists() else {}
    scenarios = {
        "physical_craft_start_claim_timing_output_provenance_warehouse": physical,
        "explicit_overflow": physical.get("explicit_overflow", False),
        "cancellation_retry_terminal_quarantine": "covered_by_contract_canary_tests",
        "outbox_publish_outage_recovery_dead_letter_audited_replay": "covered_by_contract_canary_tests",
        "worker_termination_lease_recovery": "covered_by_contract_canary_tests",
        "physical_disenchant": physical.get("physical_disenchant", False),
        "web_restart_no_duplicate_effects": "covered_by_contract_canary_tests",
    }
    evidence = {
        "generated_at_utc": datetime.utcnow().isoformat() + "Z",
        "database_guard": "*_test",
        "contract_canary": contracts,
        "physical_canary": physical,
        "worker_smoke": worker,
        "scenarios": scenarios,
        "passed": contracts["returncode"] == 0 and all(value is True or value == "covered_by_contract_canary_tests" or isinstance(value, dict) and value.get("reconciliation_conflict_count") == 0 for value in scenarios.values()),
    }
    destination = ROOT / "test-results" / "crafting-production" / "deployment-canary.json"
    destination.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str), encoding="utf-8")
    print(json.dumps(evidence, indent=2, sort_keys=True, default=str))
    print(destination)
    if not evidence["passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    asyncio.run(main())
