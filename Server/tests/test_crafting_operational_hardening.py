"""PostgreSQL-only operational safeguards for canonical crafting.

These tests deliberately exercise leases, retries, outbox delivery and
read-only reconciliation against the guarded arena_test database supplied by
tests/conftest.py.  No SQLite result is accepted as gate evidence.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import delete, func, select, text

from app.core.config import settings
from app.database.models.craft import (
    CraftAdminAction,
    CraftInputReservation,
    CraftOutbox,
    CraftQueue,
)
from app.database.models.models import InventorySlot, Item, ItemInstance, ItemLocationState, ItemOwnership
from app.database.models.resource import GameResource, ResourceCategory
from app.database.session import AsyncSessionLocal
from app.services.craft import CraftService
from app.services.craft_outbox import deliver_craft_outbox_once
from app.services.crafting_completion import (
    CanonicalCraftingService,
    CraftCommandError,
    _bounded_backoff_seconds,
    run_craft_completion_batch,
)
from app.services import craft_outbox as craft_outbox_module
from app.services import crafting_metrics


async def _job(session, user, *, duration: int = 0):
    material = Item(name=f"Operational material {uuid4().hex[:8]}", description="", type="material", slot_type="artifact")
    result = Item(name=f"Operational output {uuid4().hex[:8]}", description="", type="artifact", slot_type="artifact")
    session.add_all([material, result])
    await session.flush()
    resource_id = int((await session.execute(select(func.coalesce(func.max(GameResource.id), 0)))).scalar_one()) + 1
    resource = GameResource(id=resource_id, code=f"operational_{uuid4().hex}", name="Operational resource", category=ResourceCategory.basic)
    session.add(resource)
    await session.flush()
    from app.database.models.craft import CraftRecipe, CraftRecipeResource

    recipe = CraftRecipe(name="Operational recipe", item_type="artifact", grade=1, craft_time_sec=duration, result_item_id=result.id)
    session.add(recipe)
    await session.flush()
    session.add(CraftRecipeResource(recipe_id=recipe.id, resource_id=resource.id, item_template_id=material.id, quantity=2, type="physical"))
    instance = ItemInstance(owner_user_id=user.id, template_item_id=material.id, stack_qty=4)
    session.add(instance)
    await session.flush()
    session.add(InventorySlot(user_id=user.id, slot_index=0, item_instance_id=instance.id))
    session.add(ItemOwnership(item_instance_id=instance.id, owner_user_id=user.id, location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=0, warehouse_y=0, version=1))
    await session.commit()
    queue = await CraftService(session).start_craft(
        user.id, recipe.id, [{"item_instance_id": instance.id, "expected_version": 1, "quantity": 2}],
        operation_key=f"operational-{uuid4().hex}",
    )
    return queue


@pytest.mark.asyncio
async def test_operational_migration_head_and_columns(async_session):
    revision = (await async_session.execute(text("SELECT version_num FROM alembic_version"))).scalar_one()
    from tests.migration_assertions import current_source_head
    assert revision == current_source_head()
    for table, required in {
        "craft_queue": {"next_attempt_at", "max_attempts", "failure_history", "claim_expires_at"},
        "craft_outbox": {"state", "lease_owner", "lease_expires_at", "dead_letter_reason", "publish_timeout_ms"},
        "craft_admin_actions": {"action_key", "action_type", "actor_user_id"},
    }.items():
        names = {row[0] for row in (await async_session.execute(text("SELECT column_name FROM information_schema.columns WHERE table_name=:table"), {"table": table}))}
        assert required <= names


def test_retry_backoff_is_bounded_and_deterministic():
    values = [_bounded_backoff_seconds(i, base=5, maximum=30, jitter=1, seed="job-7") for i in range(1, 12)]
    assert values == [_bounded_backoff_seconds(i, base=5, maximum=30, jitter=1, seed="job-7") for i in range(1, 12)]
    assert values[0] >= 5 and all(value <= 30 for value in values)
    assert values[-1] <= 30


@pytest.mark.asyncio
async def test_retryable_failure_records_schedule_and_history(async_session, test_user, monkeypatch):
    queue = await _job(async_session, test_user)
    service = CraftService(async_session)

    async def fail(*_args, **_kwargs):
        raise RuntimeError("publisher-independent materialization failure")

    monkeypatch.setattr(service.canonical, "_materialize_output", fail)
    with pytest.raises(CraftCommandError) as error:
        await service.finish_craft(test_user.id, queue.id)
    assert error.value.code == "CRAFT_COMPLETION_FAILED"
    row = await async_session.get(CraftQueue, queue.id)
    assert row.status == "FAILED_RETRYABLE"
    assert row.next_attempt_at is not None and row.next_attempt_at > row.last_failure_at
    assert row.failure_classification == "RETRYABLE"
    assert row.failure_history and row.failure_history[-1]["attempt"] == 1


@pytest.mark.asyncio
async def test_retry_exhaustion_is_terminal_and_manual_retry_is_blocked(async_session, test_user, monkeypatch):
    queue = await _job(async_session, test_user)
    row = await async_session.get(CraftQueue, queue.id)
    row.max_attempts = 1
    await async_session.commit()
    service = CraftService(async_session)

    async def fail(*_args, **_kwargs):
        raise RuntimeError("terminal failure")

    monkeypatch.setattr(service.canonical, "_materialize_output", fail)
    with pytest.raises(CraftCommandError):
        await service.finish_craft(test_user.id, queue.id)
    row = await async_session.get(CraftQueue, queue.id)
    assert row.status == "FAILED_TERMINAL"
    assert row.retry_exhausted_at is not None and row.next_attempt_at is None
    queue_id = int(queue.id)
    user_id = int(row.user_id)
    with pytest.raises(CraftCommandError) as retry_error:
        await service.retry_craft(user_id, queue_id)
    assert retry_error.value.code == "CRAFT_RETRY_NOT_ELIGIBLE"


@pytest.mark.asyncio
async def test_structural_conflict_quarantines_without_synthetic_output(async_session, test_user, monkeypatch):
    queue = await _job(async_session, test_user)
    reservation = (await async_session.execute(select(CraftInputReservation).where(CraftInputReservation.craft_job_id == queue.id))).scalars().one()
    await async_session.delete(reservation)
    await async_session.commit()
    service = CraftService(async_session)

    async def fail(*_args, **_kwargs):
        raise RuntimeError("conflict after reservation removal")

    monkeypatch.setattr(service.canonical, "_materialize_output", fail)
    with pytest.raises(CraftCommandError) as error:
        await service.finish_craft(test_user.id, queue.id)
    assert error.value.code == "CRAFT_JOB_QUARANTINED"
    row = await async_session.get(CraftQueue, queue.id)
    assert row.status == "QUARANTINED"
    assert (await async_session.execute(select(CraftOutbox).where(CraftOutbox.craft_job_id == queue.id, CraftOutbox.event_type == "CRAFT_QUARANTINED"))).scalars().one()


@pytest.mark.asyncio
async def test_two_completion_workers_have_one_claim_winner(async_session, test_user):
    queue = await _job(async_session, test_user)
    row = await async_session.get(CraftQueue, queue.id)
    row.ready_at = row.completes_at = datetime(2000, 1, 1)
    await async_session.commit()

    async def worker(name):
        async with AsyncSessionLocal() as session:
            return await run_craft_completion_batch(session, batch_size=1, worker_id=name, lease_seconds=30)

    first, second = await asyncio.gather(worker("completion-a"), worker("completion-b"))
    async with AsyncSessionLocal() as session:
        row = await session.get(CraftQueue, queue.id)
        assert row.status == "COMPLETED"
        from app.database.models.craft import CraftCompletionJournal, CraftOutput

        assert len((await session.execute(select(CraftCompletionJournal).where(CraftCompletionJournal.craft_job_id == queue.id))).scalars().all()) == 1
        assert len((await session.execute(select(CraftOutput).where(CraftOutput.craft_job_id == queue.id))).scalars().all()) == 1


@pytest.mark.asyncio
async def test_bounded_batch_order_over_1000_overdue_jobs(async_session, test_user, monkeypatch):
    queue = await _job(async_session, test_user)
    recipe_id = queue.recipe_id
    now = datetime.utcnow() - timedelta(seconds=10)
    rows = [CraftQueue(user_id=test_user.id, recipe_id=recipe_id, ready_at=now, completes_at=now, status="IN_PROGRESS", operation_key=f"load-{uuid4().hex}-{i}", recipe_snapshot={}, input_snapshot=[], output_snapshot=[]) for i in range(1000)]
    async_session.add_all(rows)
    await async_session.commit()
    seen: list[int] = []

    async def fake_complete(_self, _user_id, queue_id, **_kwargs):
        seen.append(int(queue_id))
        return None

    monkeypatch.setattr(CanonicalCraftingService, "complete", fake_complete)
    result = await run_craft_completion_batch(async_session, batch_size=25, worker_id="load-worker")
    assert result["claimed"] == 25
    assert seen == sorted(seen)
    await async_session.execute(delete(CraftQueue).where(CraftQueue.operation_key.like("load-%")))
    await async_session.commit()


@pytest.mark.asyncio
async def test_claim_lease_expiry_recovers_after_worker_termination(async_session, test_user, monkeypatch):
    queue = await _job(async_session, test_user)
    row = await async_session.get(CraftQueue, queue.id)
    row.ready_at = row.completes_at = datetime(2000, 1, 1)
    await async_session.commit()
    async def cancelled(*_args, **_kwargs):
        raise asyncio.CancelledError()

    monkeypatch.setattr(CanonicalCraftingService, "complete", cancelled)
    with pytest.raises(asyncio.CancelledError):
        await run_craft_completion_batch(async_session, batch_size=1, worker_id="terminated-worker", lease_seconds=1, now=datetime.utcnow())
    row = (await async_session.execute(select(CraftQueue).where(CraftQueue.claim_owner == "terminated-worker").order_by(CraftQueue.id.desc()))).scalars().first()
    assert row is not None and row.claim_expires_at is not None
    row.claim_expires_at = datetime.utcnow() - timedelta(seconds=1)
    row.claim_owner = None
    await async_session.commit()
    monkeypatch.setattr(CanonicalCraftingService, "complete", lambda *_args, **_kwargs: asyncio.sleep(0, result=None))
    recovered = await run_craft_completion_batch(async_session, batch_size=1, worker_id="recovery-worker", lease_seconds=1, now=datetime.utcnow())
    assert recovered["claimed"] == 1


@pytest.mark.asyncio
async def test_outbox_publish_success_contains_business_key(async_session, test_user, monkeypatch):
    row = CraftOutbox(user_id=test_user.id, event_type="TEST_EVENT", business_key=f"business:{uuid4().hex}", payload={"value": 1}, max_attempts=2)
    async_session.add(row)
    await async_session.commit()
    await async_session.execute(text("UPDATE craft_outbox SET next_attempt_at='2100-01-01' WHERE id <> :id AND delivered_at IS NULL"), {"id": row.id})
    await async_session.commit()
    received = []

    async def publish(payload):
        received.append(payload)

    monkeypatch.setattr(craft_outbox_module, "publish_craft_update", publish)
    result = await deliver_craft_outbox_once(async_session, batch_size=1, worker_id="publisher-a")
    assert result["delivered"] == 1 and received[0]["business_key"] == row.business_key
    saved = await async_session.get(CraftOutbox, row.id)
    assert saved.state == "DELIVERED" and saved.delivered_at is not None


@pytest.mark.asyncio
async def test_outbox_timeout_retries_then_dead_letters(async_session, test_user, monkeypatch):
    row = CraftOutbox(user_id=test_user.id, event_type="POISON", business_key=f"poison:{uuid4().hex}", payload={}, max_attempts=1)
    async_session.add(row)
    await async_session.commit()
    await async_session.execute(text("UPDATE craft_outbox SET next_attempt_at='2100-01-01' WHERE id <> :id AND delivered_at IS NULL"), {"id": row.id})
    await async_session.commit()
    monkeypatch.setattr(settings, "CRAFT_PUBLISH_TIMEOUT_SECONDS", 0.01)

    async def hangs(_payload):
        await asyncio.sleep(0.1)

    monkeypatch.setattr(craft_outbox_module, "publish_craft_update", hangs)
    result = await deliver_craft_outbox_once(async_session, batch_size=1, worker_id="publisher-timeout")
    assert result["failed"] == 1
    saved = await async_session.get(CraftOutbox, row.id)
    assert saved.state == "DEAD_LETTER" and saved.dead_letter_reason == "DELIVERY_ATTEMPTS_EXHAUSTED"


@pytest.mark.asyncio
async def test_outbox_expired_lease_recovery_and_duplicate_race(async_session, test_user, monkeypatch):
    row = CraftOutbox(user_id=test_user.id, event_type="RACE", business_key=f"race:{uuid4().hex}", payload={}, state="IN_FLIGHT", lease_owner="dead", lease_acquired_at=datetime.utcnow() - timedelta(seconds=10), lease_expires_at=datetime.utcnow() - timedelta(seconds=1), max_attempts=3)
    async_session.add(row)
    await async_session.commit()
    await async_session.execute(text("UPDATE craft_outbox SET next_attempt_at='2100-01-01' WHERE id <> :id AND delivered_at IS NULL"), {"id": row.id})
    await async_session.commit()
    calls = 0

    async def publish(_payload):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)

    monkeypatch.setattr(craft_outbox_module, "publish_craft_update", publish)

    async def worker(name):
        async with AsyncSessionLocal() as session:
            return await deliver_craft_outbox_once(session, batch_size=1, worker_id=name)

    first, second = await asyncio.gather(worker("race-a"), worker("race-b"))
    assert calls == 1
    assert first["delivered"] + second["delivered"] == 1


@pytest.mark.asyncio
async def test_reconciliation_is_read_only_and_reports_operational_keys(async_session):
    before = int((await async_session.execute(select(func.count(CraftQueue.id)))).scalar_one())
    result = await CanonicalCraftingService(async_session).reconcile()
    after = int((await async_session.execute(select(func.count(CraftQueue.id)))).scalar_one())
    assert result["read_only"] is True and before == after
    expected = {"outputs_without_completed_job", "reservations_without_queue_job", "duplicate_active_inputs", "negative_item_stacks", "retry_exhausted_jobs", "dead_letter_outbox_events", "stale_claims", "stale_outbox_leases", "malformed_snapshots", "inconsistent_output_provenance"}
    assert expected <= set(result["conflicts"])


@pytest.mark.asyncio
async def test_admin_quarantine_is_typed_idempotent_and_journaled(async_session, test_user):
    queue = await _job(async_session, test_user)
    actor, job_id = test_user.id, queue.id
    service = CanonicalCraftingService(async_session)
    from fastapi import HTTPException
    with pytest.raises(HTTPException) as denied:
        await service.admin_quarantine(actor, job_id, "operator-q-1")
    assert denied.value.status_code == 403
    test_user.role = "moderator"
    await async_session.commit()
    first = await service.admin_quarantine(actor, job_id, "operator-q-1")
    second = await service.admin_quarantine(actor, job_id, "operator-q-1")
    assert first == second and first["status"] == "QUARANTINED"
    action = (await async_session.execute(select(CraftAdminAction).where(CraftAdminAction.action_key == "operator-q-1"))).scalars().one()
    assert action.action_type == "QUARANTINE"
    test_user.role = "user"
    await async_session.commit()
    with pytest.raises(HTTPException) as revoked:
        await service.admin_quarantine(actor, job_id, "operator-q-1")
    assert revoked.value.status_code == 403


@pytest.mark.asyncio
async def test_metrics_registry_contains_required_low_cardinality_names():
    snapshot = crafting_metrics.snapshot()
    assert set(crafting_metrics.REQUIRED_METRICS) <= set(snapshot)
    assert "user_id" not in str(snapshot)
