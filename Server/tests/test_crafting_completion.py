from datetime import datetime, timedelta
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.database.models.craft import (
    CraftCompletionJournal,
    CraftDisenchantJournal,
    CraftInputReservation,
    CraftOutbox,
    CraftQueue,
    CraftRecipe,
    CraftRecipeResource,
    CraftOutput,
)
from app.database.models.models import InventorySlot, Item, ItemInstance, ItemLocationState, ItemOwnership
from app.database.models.resource import GameResource, ResourceCategory
from app.services.craft import CraftService
from app.services.crafting_completion import CraftCommandError, run_craft_completion_batch


async def _fixture(session, user, *, duration=0, quantity=5):
    material = Item(name=f"Canonical material {uuid4().hex[:6]}", description="", type="material", slot_type="artifact")
    result = Item(name=f"Canonical output {uuid4().hex[:6]}", description="", type="artifact", slot_type="artifact")
    session.add_all([material, result])
    await session.flush()
    # Historical craft tests seed explicit resource IDs without advancing the
    # PostgreSQL sequence.  Allocate above the current maximum so this focused
    # fixture remains deterministic when it follows those tests in a full run.
    next_resource_id = int((await session.execute(select(func.coalesce(func.max(GameResource.id), 0)))).scalar_one()) + 1
    resource = GameResource(id=next_resource_id, code=f"craft_{uuid4().hex}", name="Craft resource", category=ResourceCategory.basic)
    session.add(resource)
    await session.flush()
    recipe = CraftRecipe(name="Canonical recipe", item_type="artifact", grade=1, craft_time_sec=duration, result_item_id=result.id)
    session.add(recipe)
    await session.flush()
    session.add(CraftRecipeResource(recipe_id=recipe.id, resource_id=resource.id, item_template_id=material.id, quantity=2, type="physical"))
    instance = ItemInstance(owner_user_id=user.id, template_item_id=material.id, stack_qty=quantity)
    session.add(instance)
    await session.flush()
    session.add(InventorySlot(user_id=user.id, slot_index=0, item_instance_id=instance.id))
    session.add(ItemOwnership(item_instance_id=instance.id, owner_user_id=user.id, location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=0, warehouse_y=0, version=1))
    await session.commit()
    return recipe, material, result, instance


@pytest.mark.asyncio
async def test_start_reserves_partial_physical_input_and_snapshots_recipe(async_session, test_user):
    recipe, _material, _result, instance = await _fixture(async_session, test_user)
    queue = await CraftService(async_session).start_craft(
        test_user.id, recipe.id,
        [{"item_instance_id": instance.id, "expected_version": 1, "quantity": 2}],
        operation_key="craft-contract-start-1",
    )
    assert queue.status == "IN_PROGRESS"
    assert queue.recipe_snapshot["recipe_id"] == recipe.id
    assert queue.input_snapshot[0]["source_stack_split"] is True
    original = await async_session.get(ItemInstance, instance.id)
    assert original.stack_qty == 3
    reservation = (await async_session.execute(select(CraftInputReservation).where(CraftInputReservation.craft_job_id == queue.id))).scalars().one()
    assert reservation.state == "RESERVED"
    assert reservation.reserved_item_instance_id != instance.id
    reserved_owner = (await async_session.execute(
        select(ItemOwnership).where(ItemOwnership.item_instance_id == reservation.reserved_item_instance_id)
    )).scalars().one()
    assert reserved_owner.location_type == ItemLocationState.CRAFT_RESERVED.value


@pytest.mark.asyncio
async def test_completion_is_exactly_once_and_worker_retry_safe(async_session, test_user):
    recipe, _material, _result, instance = await _fixture(async_session, test_user)
    service = CraftService(async_session)
    queue = await service.start_craft(test_user.id, recipe.id, [{"item_instance_id": instance.id, "expected_version": 1, "quantity": 2}], operation_key="craft-contract-start-2")
    crafted = await service.finish_craft(test_user.id, queue.id)
    again = await service.finish_craft(test_user.id, queue.id)
    assert again.id == crafted.id
    q = await async_session.get(CraftQueue, queue.id)
    assert q.status == "COMPLETED"
    assert (await async_session.execute(select(CraftCompletionJournal).where(CraftCompletionJournal.craft_job_id == queue.id))).scalars().all().__len__() == 1
    assert len((await async_session.execute(select(CraftOutput).where(CraftOutput.craft_job_id == queue.id))).scalars().all()) == 1
    assert len((await async_session.execute(select(CraftOutbox).where(CraftOutbox.craft_job_id == queue.id, CraftOutbox.event_type == "CRAFT_COMPLETED"))).scalars().all()) == 1
    # No eligible rows remain after completion.
    # Other focused cases may leave an eligible zero-duration compatibility
    # job in the shared PostgreSQL session; the worker may safely claim it,
    # but must not create a second output for this completed job.
    result = await run_craft_completion_batch(async_session)
    assert result["failed"] == 0


@pytest.mark.asyncio
async def test_start_idempotency_and_cancel_release(async_session, test_user):
    user_id = int(test_user.id)
    recipe, _material, _result, instance = await _fixture(async_session, test_user, duration=100)
    service = CraftService(async_session)
    body = [{"item_instance_id": instance.id, "expected_version": 1, "quantity": 2}]
    first = await service.start_craft(user_id, recipe.id, body, operation_key="craft-contract-idem")
    first_id = int(first.id)
    same = await service.start_craft(user_id, recipe.id, body, operation_key="craft-contract-idem")
    assert same.id == first_id
    with pytest.raises(CraftCommandError) as conflict:
        await service.start_craft(user_id, recipe.id, [{"item_instance_id": instance.id, "expected_version": 1, "quantity": 1}], operation_key="craft-contract-idem")
    assert conflict.value.code == "CRAFT_IDEMPOTENCY_CONFLICT"
    cancelled = await service.cancel_craft(user_id, first_id, operation_key="craft-contract-cancel")
    assert cancelled.status == "CANCELLED"
    reservation = (await async_session.execute(select(CraftInputReservation).where(CraftInputReservation.craft_job_id == first_id))).scalars().one()
    assert reservation.state == "RELEASED"
    released = (await async_session.execute(
        select(ItemOwnership).where(ItemOwnership.item_instance_id == reservation.reserved_item_instance_id)
    )).scalars().one()
    assert released.location_type == ItemLocationState.WAREHOUSE.value


@pytest.mark.asyncio
async def test_not_ready_and_failure_marker_then_retry(async_session, test_user):
    user_id = int(test_user.id)
    recipe, _material, _result, instance = await _fixture(async_session, test_user, duration=100)
    service = CraftService(async_session)
    queue = await service.start_craft(user_id, recipe.id, [{"item_instance_id": instance.id, "expected_version": 1, "quantity": 2}], operation_key="craft-contract-failure")
    queue_id = int(queue.id)
    with pytest.raises(CraftCommandError) as not_ready:
        await service.finish_craft(user_id, queue_id)
    assert not_ready.value.code == "CRAFT_JOB_NOT_READY"
    queue = await async_session.get(CraftQueue, queue_id)
    queue.completes_at = datetime.utcnow() - timedelta(seconds=1)
    queue.ready_at = queue.completes_at
    await async_session.commit()
    original_materialize = service.canonical._materialize_output
    async def fail_once(*args, **kwargs):
        raise RuntimeError("injected completion failure")
    service.canonical._materialize_output = fail_once
    with pytest.raises(CraftCommandError) as failed:
        await service.finish_craft(user_id, queue_id)
    assert failed.value.code == "CRAFT_COMPLETION_FAILED"
    failed_queue = await async_session.get(CraftQueue, queue_id)
    assert failed_queue.status == "FAILED_RETRYABLE"
    service.canonical._materialize_output = original_materialize
    crafted = await service.retry_craft(user_id, queue_id)
    assert crafted.source_craft_job_id == queue_id


@pytest.mark.asyncio
async def test_physical_disenchant_is_linked_and_idempotent(async_session, test_user):
    recipe, _material, _result, instance = await _fixture(async_session, test_user)
    service = CraftService(async_session)
    queue = await service.start_craft(test_user.id, recipe.id, [{"item_instance_id": instance.id, "expected_version": 1, "quantity": 2}], operation_key="craft-contract-disenchant-start")
    crafted = await service.finish_craft(test_user.id, queue.id)
    output_owner = (await async_session.execute(
        select(ItemOwnership).where(ItemOwnership.item_instance_id == crafted.output_item_instance_id)
    )).scalars().one()
    # An HTTP retry resends the original revision, not the in-session ORM
    # object's updated revision after the first command consumed the item.
    accepted_version = output_owner.version
    result = await service.disenchant_item(test_user.id, item_instance_id=crafted.output_item_instance_id, expected_version=accepted_version, operation_key="craft-contract-disenchant")
    again = await service.disenchant_item(test_user.id, item_instance_id=crafted.output_item_instance_id, expected_version=accepted_version, operation_key="craft-contract-disenchant")
    with pytest.raises(CraftCommandError) as changed:
        await service.disenchant_item(test_user.id, item_instance_id=crafted.output_item_instance_id, expected_version=accepted_version + 1, operation_key="craft-contract-disenchant")
    assert changed.value.code == "CRAFT_IDEMPOTENCY_CONFLICT"
    assert result["status"] == "COMPLETED"
    assert again["output_item_instance_ids"] == result["output_item_instance_ids"]
    assert (await async_session.execute(select(CraftDisenchantJournal).where(CraftDisenchantJournal.source_item_instance_id == crafted.output_item_instance_id))).scalars().all().__len__() == 1
    consumed = (await async_session.execute(
        select(ItemOwnership).where(ItemOwnership.item_instance_id == crafted.output_item_instance_id)
    )).scalars().one()
    assert consumed.location_type == ItemLocationState.CONSUMED.value


@pytest.mark.asyncio
async def test_disenchant_receipt_cannot_be_replayed_by_another_account(async_session, test_user):
    """A known operation key must not bypass actor authorization after consume."""
    from decimal import Decimal
    from app.database.models.user import User

    owner_id = int(test_user.id)
    other = User(username="disenchant_other_" + uuid4().hex[:10],
                 email=uuid4().hex + "@example.test", balance=Decimal("1000"), reserved=Decimal("0"))
    async_session.add(other)
    await async_session.commit()
    other_id = int(other.id)
    recipe, _material, _result, instance = await _fixture(async_session, test_user)
    service = CraftService(async_session)
    operation = "cross-account-disenchant-" + uuid4().hex
    queue = await service.start_craft(owner_id, int(recipe.id),
        [{"item_instance_id": int(instance.id), "expected_version": 1, "quantity": 2}],
        operation_key=operation + "-start")
    crafted = await service.finish_craft(owner_id, int(queue.id))
    output_id = int(crafted.output_item_instance_id)
    ownership = (await async_session.execute(select(ItemOwnership).where(
        ItemOwnership.item_instance_id == output_id))).scalars().one()
    version = int(ownership.version)
    result = await service.disenchant_item(owner_id, item_instance_id=output_id,
        expected_version=version, operation_key=operation)
    receipt_count = (await async_session.execute(select(func.count()).select_from(CraftDisenchantJournal))).scalar_one()
    outbox_count = (await async_session.execute(select(func.count()).select_from(CraftOutbox))).scalar_one()
    instance_count = (await async_session.execute(select(func.count()).select_from(ItemInstance))).scalar_one()

    with pytest.raises(CraftCommandError) as denied:
        await service.disenchant_item(other_id, item_instance_id=output_id,
            expected_version=version, operation_key=operation)
    assert denied.value.status_code == 403
    assert denied.value.code == "ITEM_NOT_OWNED"
    assert (await async_session.execute(select(func.count()).select_from(CraftDisenchantJournal))).scalar_one() == receipt_count
    assert (await async_session.execute(select(func.count()).select_from(CraftOutbox))).scalar_one() == outbox_count
    assert (await async_session.execute(select(func.count()).select_from(ItemInstance))).scalar_one() == instance_count
    replay = await service.disenchant_item(owner_id, item_instance_id=output_id,
        expected_version=version, operation_key=operation)
    assert replay == result
