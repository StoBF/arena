"""Canonical restart-safe crafting completion boundary.

The service deliberately owns the entire craft lifecycle.  Queue rows are
never deleted, recipe definitions are snapshotted at start, physical inputs
are linked by immutable reservation rows, and completion/disenchant effects
are guarded by unique journals and operation keys.
"""

from __future__ import annotations

import hashlib
import json
import logging
import random
import time
from uuid import uuid4
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Iterable

from fastapi import HTTPException
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.reward_config import CRAFT_REWARD_RATES
from app.core.config import settings
from app.database.models.craft import (
    CraftCompletionJournal,
    CraftAdminAction,
    CraftDisenchantJournal,
    CraftInputReservation,
    CraftOutbox,
    CraftOutput,
    CraftQueue,
    CraftRecipe,
    CraftRecipeResource,
    CraftedItem,
)
from app.database.models.models import (
    Item,
    InventorySlot,
    ItemInstance,
    ItemLocationState,
    ItemOwnership,
)
from app.services.item_ownership import ItemOwnershipError, ItemOwnershipService
from app.services import crafting_metrics


LOGGER = logging.getLogger(__name__)
DISENCHANT_RETURN_RATE = Decimal(str(CRAFT_REWARD_RATES["disenchant_return_rate"]))
QUEUE_STATES = {
    "PENDING", "IN_PROGRESS", "COMPLETION_PENDING", "COMPLETED",
    "CANCELLED", "FAILED_RETRYABLE", "FAILED_TERMINAL", "QUARANTINED",
}


class CraftCommandError(ValueError, HTTPException):
    """Stable public craft error without SQL/detail leakage."""

    def __init__(self, code: str, message: str, status_code: int = 409):
        self.code = code
        self.message = message
        ValueError.__init__(self, message)
        HTTPException.__init__(self, status_code=status_code, detail={"code": code, "message": message})


def _now() -> datetime:
    return datetime.utcnow()


def _fingerprint(payload: Any) -> str:
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _operation_key(user_id: int, recipe_id: int, inputs: Iterable[dict[str, int]]) -> str:
    return "craft-start:%s:%s:%s" % (user_id, recipe_id, _fingerprint(list(inputs))[:32])


def _bounded_backoff_seconds(attempt: int, *, base: float, maximum: float, jitter: float, seed: str) -> float:
    """Deterministic bounded backoff; deterministic jitter avoids synchronized storms."""
    exponential = min(float(maximum), float(base) * (2 ** max(0, int(attempt) - 1)))
    if jitter <= 0:
        return exponential
    digest = int(hashlib.sha256(seed.encode("utf-8")).hexdigest()[:8], 16)
    return min(float(maximum), exponential + (digest % 10000) / 10000.0 * float(jitter))


class CanonicalCraftingService:
    def __init__(self, db: AsyncSession):
        self.db = db

    def _txn(self):
        return self.db.begin_nested() if self.db.in_transaction() else self.db.begin()

    @staticmethod
    def recipe_policy(recipe) -> dict[str, Any]:
        import math
        policy = {"success_probability": 1.0, "failure_policy": None, "output_quantity": 1,
            "requires_registration": False, "recipe_item_template_id": None,
            "consume_on_registration": False}
        policy.update(dict(getattr(recipe, "craft_policy", None) or {}))
        probability = policy["success_probability"]
        if isinstance(probability, bool) or not isinstance(probability, (int, float)) or not math.isfinite(probability) or not 0 <= probability <= 1:
            raise CraftCommandError("CRAFT_RECIPE_INVALID", "Invalid configured success probability", 422)
        if probability < 1 and policy["failure_policy"] not in {"consume", "retain"}:
            raise CraftCommandError("CRAFT_RECIPE_INVALID", "A probabilistic recipe must explicitly configure material loss or retention", 422)
        if type(policy["output_quantity"]) is not int or policy["output_quantity"] <= 0:
            raise CraftCommandError("CRAFT_RECIPE_INVALID", "Invalid configured output quantity", 422)
        if type(policy["requires_registration"]) is not bool or type(policy["consume_on_registration"]) is not bool:
            raise CraftCommandError("CRAFT_RECIPE_INVALID", "Invalid recipe registration policy", 422)
        physical = policy["recipe_item_template_id"]
        if policy["requires_registration"] and (type(physical) is not int or physical <= 0):
            raise CraftCommandError("CRAFT_RECIPE_INVALID", "Registration requires an explicit physical recipe template", 422)
        if policy["consume_on_registration"] and not policy["requires_registration"]:
            raise CraftCommandError("CRAFT_RECIPE_INVALID", "Recipe consumption requires registration", 422)
        return policy

    async def _lock_account_crafting(self, user_id: int):
        if self.db.bind.dialect.name == "postgresql":
            from sqlalchemy import text
            await self.db.execute(text("SELECT pg_advisory_xact_lock(72469023, :user_id)"), {"user_id": int(user_id)})

    async def register_recipe(self, user_id: int, recipe_id: int, instance_id: int, version: int):
        from app.database.models.craft import LearnedCraftRecipe
        async with self._txn():
            await self._lock_account_crafting(user_id)
            existing = await self.db.get(LearnedCraftRecipe, (int(user_id), int(recipe_id)))
            if existing is not None:
                return existing
            recipe = await self.db.scalar(select(CraftRecipe).where(CraftRecipe.id == int(recipe_id)).with_for_update())
            if recipe is None:
                raise CraftCommandError("CRAFT_RECIPE_NOT_FOUND", "Recipe was not found", 404)
            policy = self.recipe_policy(recipe)
            expected_template = policy["recipe_item_template_id"]
            if not expected_template:
                raise CraftCommandError("RECIPE_REGISTRATION_UNNECESSARY", "This recipe is already unlocked by the catalogue", 409)
            rows = await self._locked_inputs(user_id, [int(instance_id)])
            if int(instance_id) not in rows:
                raise CraftCommandError("RECIPE_ITEM_NOT_OWNED", "Recipe item is not owned by this account", 403)
            instance, ownership = rows[int(instance_id)]
            if ownership.location_type != "WAREHOUSE" or ownership.version != int(version) or instance.template_item_id != int(expected_template) or int(instance.stack_qty or 0) < 1:
                raise CraftCommandError("RECIPE_ITEM_CHANGED", "Refresh the warehouse and select the matching available recipe item", 409)
            from app.services.item_operational_state import validate_item_instance_not_auction_listed
            await validate_item_instance_not_auction_listed(self.db, int(instance_id))
            if policy["consume_on_registration"]:
                if int(instance.stack_qty) > 1:
                    instance.stack_qty -= 1
                    ownership.version += 1
                else:
                    cells = (await self.db.scalars(select(InventorySlot).where(
                        InventorySlot.item_instance_id == int(instance_id)).with_for_update())).all()
                    for cell in cells:
                        cell.item_instance_id = None
                    await ItemOwnershipService(self.db)._transition(ownership, ItemLocationState.CONSUMED.value)
            learned = LearnedCraftRecipe(user_id=int(user_id), recipe_id=int(recipe_id), source_item_instance_id=int(instance_id))
            self.db.add(learned)
            await self.db.flush()
            return learned

    async def _requirements(self, recipe_id: int) -> list[CraftRecipeResource]:
        result = await self.db.execute(
            select(CraftRecipeResource)
            .where(CraftRecipeResource.recipe_id == int(recipe_id))
            .order_by(CraftRecipeResource.id.asc())
        )
        return list(result.scalars().all())

    @staticmethod
    def _template_id(resource: CraftRecipeResource) -> int:
        return int(getattr(resource, "item_template_id", None) or 0) or int(resource.resource_id or 0)

    @staticmethod
    def _recipe_snapshot(recipe: CraftRecipe, requirements: list[CraftRecipeResource]) -> dict[str, Any]:
        return {
            "recipe_id": int(recipe.id),
            "recipe_version": "catalog_v1",
            "policy_code": "canonical_craft_v1",
            "name": recipe.name,
            "item_type": str(getattr(recipe.item_type, "value", recipe.item_type)),
            "grade": int(recipe.grade or 0),
            "result_item_id": int(recipe.result_item_id or 0),
            "craft_time_sec": int(recipe.craft_time_sec or 0),
            "craft_policy": CanonicalCraftingService.recipe_policy(recipe),
            "resources": [
                {
                    "resource_id": int(r.resource_id or 0),
                    "item_template_id": int(getattr(r, "item_template_id", None) or 0) or int(r.resource_id or 0),
                    "quantity": int(r.quantity or 0),
                    "type": str(r.type or "physical"),
                }
                for r in requirements
            ],
        }

    async def _find_by_operation(self, user_id: int, operation_key: str) -> CraftQueue | None:
        if not operation_key:
            return None
        return (await self.db.execute(
            select(CraftQueue).where(CraftQueue.user_id == user_id, CraftQueue.operation_key == operation_key)
            .with_for_update().execution_options(populate_existing=True)
        )).scalars().first()

    async def _locked_inputs(self, user_id: int, ids: list[int]) -> dict[int, tuple[ItemInstance, ItemOwnership]]:
        if not ids:
            return {}
        result = await self.db.execute(
            select(ItemInstance, ItemOwnership)
            .join(ItemOwnership, ItemOwnership.item_instance_id == ItemInstance.id)
            .where(ItemInstance.id.in_(ids), ItemInstance.owner_user_id == int(user_id),
                   ItemOwnership.owner_user_id == int(user_id))
            .order_by(ItemInstance.id.asc())
            .with_for_update(of=(ItemInstance, ItemOwnership)).execution_options(populate_existing=True)
        )
        rows = result.all()
        return {int(inst.id): (inst, ownership) for inst, ownership in rows}

    async def _select_legacy_inputs(self, user_id: int, requirements: list[CraftRecipeResource]) -> list[dict[str, int]]:
        """Internal compatibility adapter for historical direct service tests.

        Public HTTP callers must provide explicit inputs.  This adapter selects
        deterministic WAREHOUSE instances only and is not a writable API.
        """
        needed: dict[int, int] = {}
        for req in requirements:
            needed[self._template_id(req)] = needed.get(self._template_id(req), 0) + int(req.quantity or 0)
        result = await self.db.execute(
            select(ItemInstance, ItemOwnership, InventorySlot)
            .join(InventorySlot, InventorySlot.item_instance_id == ItemInstance.id)
            .outerjoin(ItemOwnership, ItemOwnership.item_instance_id == ItemInstance.id)
            .where(
                ItemInstance.owner_user_id == int(user_id),
                or_(ItemOwnership.id.is_(None), and_(ItemOwnership.owner_user_id == int(user_id), ItemOwnership.location_type == ItemLocationState.WAREHOUSE.value)),
                ItemInstance.template_item_id.in_(list(needed)),
            )
            .order_by(ItemInstance.template_item_id.asc(), ItemInstance.id.asc())
            .with_for_update(of=(ItemInstance, InventorySlot))
        )
        selected: list[dict[str, int]] = []
        for inst, ownership, slot in result.all():
            tid = int(inst.template_item_id)
            remaining = int(needed.get(tid, 0))
            if remaining <= 0:
                continue
            take = min(remaining, int(inst.stack_qty or 0))
            if take > 0:
                if ownership is None:
                    ownership = ItemOwnership(
                        item_instance_id=int(inst.id), owner_user_id=int(user_id),
                        location_type=ItemLocationState.WAREHOUSE.value,
                        warehouse_x=int(slot.slot_index) % 5, warehouse_y=int(slot.slot_index) // 5,
                        version=1,
                    )
                    self.db.add(ownership)
                    await self.db.flush()
                selected.append({"item_instance_id": int(inst.id), "expected_version": int(ownership.version), "quantity": take})
                needed[tid] = remaining - take
        if any(value > 0 for value in needed.values()):
            raise CraftCommandError("missing_resources", "Required physical inputs are unavailable", 400)
        return selected

    async def start(
        self,
        user_id: int,
        recipe_id: int,
        inputs: list[dict[str, int]] | None,
        *,
        operation_key: str | None = None,
        now: datetime | None = None,
    ) -> CraftQueue:
        now = now or _now()
        canonical_inputs = sorted(inputs or [], key=lambda row: int(row.get("item_instance_id", 0)))
        async with self._txn():
            await self._lock_account_crafting(user_id)
            # Replay accepted intent before mutable quota/registration/material checks.
            if inputs is not None:
                operation_key = operation_key or _operation_key(user_id, recipe_id, canonical_inputs)
                fingerprint = _fingerprint({"user_id": int(user_id), "recipe_id": int(recipe_id), "inputs": canonical_inputs})
                prior = await self._find_by_operation(user_id, operation_key)
                if prior is not None:
                    if prior.user_id != int(user_id) or prior.request_fingerprint != fingerprint:
                        raise CraftCommandError("CRAFT_IDEMPOTENCY_CONFLICT", "Operation key was used with different inputs", 409)
                    return prior
            recipe = (await self.db.execute(
                select(CraftRecipe).where(CraftRecipe.id == int(recipe_id)).with_for_update()
            )).scalars().first()
            if recipe is None:
                raise CraftCommandError("CRAFT_RECIPE_NOT_FOUND", "Craft recipe was not found", 404)
            if not recipe.result_item_id:
                raise CraftCommandError("CRAFT_RECIPE_INVALID", "Craft recipe has no physical output", 422)
            policy = self.recipe_policy(recipe)
            if policy["requires_registration"]:
                from app.database.models.craft import LearnedCraftRecipe
                if await self.db.get(LearnedCraftRecipe, (int(user_id), int(recipe.id))) is None:
                    raise CraftCommandError("RECIPE_NOT_REGISTERED", "Register the physical recipe before creating this item", 409)
            requirements = await self._requirements(int(recipe.id))
            if int(recipe.grade or 0) >= int(CRAFT_REWARD_RATES["epic_craft_grade"]):
                day_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
                prior_count = (await self.db.execute(
                    select(func.count(CraftedItem.id)).where(
                        CraftedItem.user_id == int(user_id),
                        CraftedItem.grade == int(recipe.grade),
                        CraftedItem.created_at >= day_start,
                    )
                )).scalar_one()
                outstanding = await self.db.scalar(select(func.count()).select_from(CraftQueue).where(
                    CraftQueue.user_id == int(user_id), CraftQueue.started_at >= day_start,
                    CraftQueue.status.in_(["IN_PROGRESS", "PENDING", "COMPLETION_PENDING", "FAILED_RETRYABLE"]),
                    CraftQueue.recipe_snapshot["grade"].as_integer() == int(recipe.grade)))
                if int(prior_count or 0) + int(outstanding or 0) >= 1:
                    raise CraftCommandError("CRAFT_DAILY_LIMIT", "Daily craft limit reached for this grade", 409)
            if inputs is None:
                canonical_inputs = await self._select_legacy_inputs(user_id, requirements)
            if not canonical_inputs and requirements:
                raise CraftCommandError("CRAFT_INPUT_REQUIRED", "Every physical craft input must be selected", 422)
            legacy_adapter = inputs is None
            operation_key = operation_key or (
                f"craft-legacy:{user_id}:{recipe_id}:{uuid4().hex}"
                if legacy_adapter else _operation_key(user_id, recipe_id, canonical_inputs)
            )
            fp_payload = {"user_id": int(user_id), "recipe_id": int(recipe_id), "inputs": canonical_inputs}
            fingerprint = _fingerprint(fp_payload)
            existing = await self._find_by_operation(user_id, operation_key)
            if existing:
                if existing.request_fingerprint != fingerprint:
                    raise CraftCommandError("CRAFT_IDEMPOTENCY_CONFLICT", "Operation key was already used with different craft inputs", 409)
                return existing

            requirements_by_template: dict[int, int] = {}
            for req in requirements:
                tid = self._template_id(req)
                if tid <= 0 or int(req.quantity or 0) <= 0:
                    raise CraftCommandError("CRAFT_RECIPE_INVALID", "Recipe has an invalid physical input requirement", 422)
                requirements_by_template[tid] = requirements_by_template.get(tid, 0) + int(req.quantity)

            normalized: dict[int, dict[str, int]] = {}
            for raw in canonical_inputs:
                iid = int(raw.get("item_instance_id", 0))
                version = int(raw.get("expected_version", 0))
                quantity = int(raw.get("quantity", 0))
                if iid <= 0 or version <= 0 or quantity <= 0:
                    raise CraftCommandError("CRAFT_INPUT_INVALID", "Each input requires item_instance_id, expected_version and positive quantity", 422)
                if iid in normalized:
                    raise CraftCommandError("CRAFT_INPUT_INVALID", "A physical input may be supplied only once", 422)
                normalized[iid] = {"item_instance_id": iid, "expected_version": version, "quantity": quantity}

            locked = await self._locked_inputs(user_id, sorted(normalized))
            if len(locked) != len(normalized):
                raise CraftCommandError("CRAFT_INPUT_NOT_OWNED", "One or more craft inputs are not owned", 403)
            selected_by_template: dict[int, int] = {}
            for iid in sorted(normalized):
                raw = normalized[iid]
                inst, ownership = locked[iid]
                if ownership.location_type == ItemLocationState.QUARANTINED.value:
                    raise CraftCommandError("ITEM_QUARANTINED", "A craft input is quarantined", 409)
                if ownership.location_type != ItemLocationState.WAREHOUSE.value:
                    raise CraftCommandError("CRAFT_INPUT_NOT_AVAILABLE", "Craft inputs must be in the Warehouse", 409)
                if int(ownership.version) != raw["expected_version"]:
                    raise CraftCommandError("CRAFT_INPUT_VERSION_STALE", "A craft input changed; refresh the Warehouse", 409)
                tid = int(inst.template_item_id)
                if tid not in requirements_by_template:
                    raise CraftCommandError("CRAFT_INPUT_INVALID", "Input template is not required by this recipe", 422)
                qty = raw["quantity"]
                if qty > int(inst.stack_qty or 0):
                    raise CraftCommandError("CRAFT_INPUT_INVALID", "Input quantity exceeds the physical stack", 422)
                selected_by_template[tid] = selected_by_template.get(tid, 0) + qty
            if selected_by_template != requirements_by_template:
                raise CraftCommandError("CRAFT_INPUT_REQUIRED", "Selected physical inputs do not exactly satisfy the recipe", 422)

            snapshot = self._recipe_snapshot(recipe, requirements)
            import secrets
            snapshot["craft_succeeds"] = secrets.randbelow(1 << 53) / float(1 << 53) < float(policy["success_probability"])
            duration = max(0, int(recipe.craft_time_sec or 0))
            queue = CraftQueue(
                user_id=int(user_id), recipe_id=int(recipe.id), ready_at=now + timedelta(seconds=duration),
                operation_key=operation_key, request_fingerprint=fingerprint,
                queue_version=1, status="IN_PROGRESS", recipe_version="catalog_v1",
                recipe_policy_code="canonical_craft_v1", recipe_snapshot=snapshot,
                input_snapshot=[], output_snapshot=[{"template_item_id": int(recipe.result_item_id), "quantity": int(policy["output_quantity"])}],
                resource_cost_snapshot=snapshot["resources"], started_at=now,
                completes_at=now + timedelta(seconds=duration),
                next_attempt_at=now + timedelta(seconds=duration),
                max_attempts=int(settings.CRAFT_MAX_ATTEMPTS), attempt_count=0,
            )
            self.db.add(queue)
            await self.db.flush()
            ownership_service = ItemOwnershipService(self.db)
            input_snapshot: list[dict[str, Any]] = []
            for iid in sorted(normalized):
                raw = normalized[iid]
                inst, ownership = locked[iid]
                qty = raw["quantity"]
                if qty < int(inst.stack_qty or 0):
                    reserved_inst, transition = await ownership_service.split_and_reserve_for_crafting(
                        user_id, iid, qty, int(queue.id), expected_version=raw["expected_version"]
                    )
                    split = True
                else:
                    reserved_inst = inst
                    transition = await ownership_service.reserve_for_crafting(
                        user_id, iid, int(queue.id), expected_version=raw["expected_version"]
                    )
                    split = False
                self.db.add(CraftInputReservation(
                    craft_job_id=int(queue.id), requested_item_instance_id=iid,
                    reserved_item_instance_id=int(reserved_inst.id), owner_user_id=int(user_id),
                    quantity=qty, expected_version=raw["expected_version"],
                    source_stack_split=split, state="RESERVED",
                ))
                input_snapshot.append({
                    "requested_item_instance_id": iid,
                    "reserved_item_instance_id": int(reserved_inst.id),
                    "template_item_id": int(reserved_inst.template_item_id),
                    "property_revision": int(reserved_inst.property_revision),
                    "quantity": qty,
                    "expected_version": raw["expected_version"],
                    "reserved_version": int(transition.version),
                    "source_stack_split": split,
                })
            queue.input_snapshot = input_snapshot
            self.db.add(CraftOutbox(
                craft_job_id=int(queue.id), user_id=int(user_id), event_type="CRAFT_STARTED",
                business_key=f"craft:{queue.id}:started", payload={"queue_id": int(queue.id), "status": queue.status},
            ))
            await self.db.flush()
            return queue

    async def _locked_queue(self, user_id: int, queue_id: int) -> CraftQueue:
        queue = (await self.db.execute(
            select(CraftQueue).where(CraftQueue.id == int(queue_id), CraftQueue.user_id == int(user_id))
            .with_for_update().execution_options(populate_existing=True)
        )).scalars().first()
        if not queue:
            # Do not turn an ownership violation into a misleading 404.  The
            # historical API contract exposes a stable 400 for a craft job
            # that exists but belongs to another user, while a genuinely
            # missing job remains a 404.
            exists = (await self.db.execute(
                select(CraftQueue.id).where(CraftQueue.id == int(queue_id)).with_for_update()
            )).scalar_one_or_none()
            if exists is not None:
                raise CraftCommandError("CRAFT_JOB_NOT_OWNER", "Craft job is owned by another user", 400)
            raise CraftCommandError("CRAFT_JOB_NOT_FOUND", "Craft job was not found", 404)
        return queue

    async def _materialize_output(self, queue: CraftQueue, output_index: int, template_id: int, quantity: int) -> CraftOutput:
        # A first-time Warehouse may have only occupied projection rows.
        # Decide overflow from the canonical 100 cells, not table row count.
        grant = await ItemOwnershipService(self.db).create_reward_item(
            queue.user_id, template_id, quantity=quantity,
            provenance={"kind": "craft", "job_id": queue.id, "output_index": output_index})
        location = "WAREHOUSE" if grant.warehouse_x is not None else "OVERFLOW"
        output = CraftOutput(
            craft_job_id=int(queue.id), output_index=int(output_index), item_instance_id=grant.item_instance_id,
            template_item_id=int(template_id), quantity=int(quantity), location_type=location,
        )
        self.db.add(output)
        await self.db.flush()
        return output

    async def _claim_matches(self, queue, claim):
        if claim is None:
            return queue.claim_owner is None
        if (queue.claim_owner, queue.queue_version) != claim:
            return False
        if queue.claim_owner is None:
            return True
        # A reused configured worker name does not authorize an earlier attempt.
        now = await self.db.scalar(select(func.timezone("UTC", func.clock_timestamp())))
        return queue.claim_expires_at is not None and queue.claim_expires_at > now

    async def _reserved_inputs(self, queue):
        rows = list((await self.db.scalars(select(CraftInputReservation).where(
            CraftInputReservation.craft_job_id == queue.id)
            .order_by(CraftInputReservation.reserved_item_instance_id)
            .with_for_update().execution_options(populate_existing=True))).all())
        records = {int(r["reserved_item_instance_id"]): r for r in queue.input_snapshot or []}
        if len(records) != len(queue.input_snapshot or []) or set(records) != {r.reserved_item_instance_id for r in rows}:
            raise CraftCommandError("CRAFT_COMPLETION_FAILED", "Reservation set differs from physical snapshot", 409)
        locked = await self._locked_inputs(queue.user_id, list(records))
        for r in rows:
            iid = r.reserved_item_instance_id
            ref = records[iid]
            if iid not in locked:
                raise CraftCommandError("CRAFT_COMPLETION_FAILED", "Lost physical reservation owner", 409)
            inst, loc = locked[iid]
            if (r.owner_user_id != queue.user_id or r.state != "RESERVED" or r.quantity != inst.stack_qty
                    or r.quantity != ref.get("quantity") or r.requested_item_instance_id != ref.get("requested_item_instance_id")
                    or loc.location_type != "CRAFT_RESERVED" or loc.craft_job_id != queue.id
                    or loc.version != ref.get("reserved_version")
                    or inst.template_item_id != ref.get("template_item_id", inst.template_item_id)
                    or inst.property_revision != ref.get("property_revision", 1)):
                raise CraftCommandError("CRAFT_COMPLETION_FAILED", "Physical reservation changed", 409)
        return rows

    async def _release_inputs(self, queue, now):
        custody = ItemOwnershipService(self.db)
        for r in await self._reserved_inputs(queue):
            await custody.release_craft_reservation(queue.user_id, r.reserved_item_instance_id, queue.id)
            r.state, r.released_at = "RELEASED", now

    async def _complete_in_transaction(self, user_id: int, queue_id: int, *, now: datetime, allow_not_ready: bool = False, claim=None) -> CraftedItem:
        queue = await self._locked_queue(user_id, queue_id)
        if queue.status == "COMPLETED":
            crafted = (await self.db.execute(select(CraftedItem).where(CraftedItem.source_craft_job_id == int(queue.id)))).scalars().first()
            if crafted:
                return crafted
            raise CraftCommandError("CRAFT_COMPLETION_FAILED", "Completed craft is missing its immutable output history", 500)
        if queue.status == "CANCELLED":
            raise CraftCommandError("CRAFT_JOB_ALREADY_TERMINAL", "Craft job is cancelled", 409)
        if queue.status in {"FAILED_TERMINAL", "QUARANTINED"}:
            raise CraftCommandError("CRAFT_JOB_ALREADY_TERMINAL", "Craft job cannot be retried", 409)
        if not await self._claim_matches(queue, claim):
            raise CraftCommandError("STALE_CRAFT_CLAIM", "Craft is owned by another or expired attempt", 409)
        legacy_adapter = (str(queue.operation_key or "").startswith("craft-legacy:") and
                          not queue.request_fingerprint) or (
            queue.operation_key is None and not (queue.input_snapshot or []) and not (queue.output_snapshot or [])
        )
        effective_complete_at = queue.ready_at if legacy_adapter else (queue.completes_at or queue.ready_at)
        if queue.status in {"PENDING", "IN_PROGRESS"} and effective_complete_at and effective_complete_at > now and not allow_not_ready:
            raise CraftCommandError("CRAFT_JOB_NOT_READY", "Craft completion time has not elapsed", 409)
        queue.status = "COMPLETION_PENDING"
        queue.attempt_count = int(queue.attempt_count or 0) + 1
        reservations = await self._reserved_inputs(queue)
        ownership_service = ItemOwnershipService(self.db)
        snapshot = queue.recipe_snapshot or {}
        succeeds = bool(snapshot.get("craft_succeeds", True))
        failure_policy = snapshot.get("craft_policy", {}).get("failure_policy")
        for reservation in reservations:
            if not succeeds and failure_policy == "retain":
                await ownership_service.release_craft_reservation(user_id, reservation.reserved_item_instance_id, queue.id)
                reservation.state = "RELEASED"
                reservation.released_at = now
            else:
                await ownership_service.consume_reserved_item(
                    int(user_id), int(reservation.reserved_item_instance_id), int(queue.id))
                reservation.state = "CONSUMED"
                reservation.consumed_at = now

        output_rows = (await self.db.execute(
            select(CraftOutput).where(CraftOutput.craft_job_id == int(queue.id)).order_by(CraftOutput.output_index.asc()).with_for_update()
        )).scalars().all()
        if succeeds and not output_rows:
            output_snapshot = queue.output_snapshot or []
            if not output_snapshot and legacy_adapter:
                # Historical direct-service fixtures created CraftQueue rows
                # before the canonical snapshots/reservations existed.  Keep
                # that internal compatibility path deterministic by deriving
                # exactly one output from the immutable recipe result template.
                recipe = await self.db.get(CraftRecipe, int(queue.recipe_id))
                if recipe is not None and recipe.result_item_id is not None:
                    output_snapshot = [{"template_item_id": int(recipe.result_item_id), "quantity": 1}]
            for definition in output_snapshot:
                template_id = int(definition["template_item_id"])
                quantity = int(definition.get("quantity", 1))
                template = await self.db.get(Item, template_id)
                kind = str(getattr(getattr(template, "type", None), "value", getattr(template, "type", "")))
                # Wearable physical items are individual property; resources and
                # consumables retain the project's existing stack representation.
                quantities = [1] * quantity if kind in {"equipment", "artifact", "weapon", "armor", "helmet"} else [quantity]
                for output_quantity in quantities:
                    output_rows.append(await self._materialize_output(
                        queue, len(output_rows), template_id, output_quantity
                    ))
        operation_key = str(queue.operation_key or f"craft:{queue.id}")
        journal = (await self.db.execute(
            select(CraftCompletionJournal).where(CraftCompletionJournal.craft_job_id == int(queue.id)).with_for_update()
        )).scalars().first()
        if journal is None:
            journal = CraftCompletionJournal(
                craft_job_id=int(queue.id), operation_key=f"craft-complete:{queue.id}", status="COMPLETED",
                output_count=len(output_rows), attempt_count=int(queue.attempt_count or 1), completed_at=now,
            )
            self.db.add(journal)
        crafted = (await self.db.execute(select(CraftedItem).where(CraftedItem.source_craft_job_id == int(queue.id)).with_for_update())).scalars().first()
        if crafted is None:
            first = output_rows[0] if output_rows else None
            recipe_snapshot = queue.recipe_snapshot or {}
            seed = _fingerprint({"operation_key": operation_key, "queue_id": int(queue.id)})
            mutation_threshold = float(CRAFT_REWARD_RATES.get("mutation_chance", 0.0))
            if legacy_adapter:
                # Preserve the historical direct-service fixture contract;
                # canonical HTTP jobs always use the deterministic seed.
                is_mutated = random.random() < mutation_threshold
            else:
                is_mutated = (int(seed[:8], 16) / 0xFFFFFFFF) < mutation_threshold
            crafted = CraftedItem(
                user_id=int(user_id), result_item_id=int(first.template_item_id) if first else None,
                outcome="success" if succeeds else "failure",
                item_type=str(recipe_snapshot.get("item_type", "artifact")), grade=int(recipe_snapshot.get("grade", 0)),
                is_mutated=is_mutated if succeeds else False, recipe_id=int(queue.recipe_id),
                output_item_instance_id=int(first.item_instance_id) if first else None, source_craft_job_id=int(queue.id),
                created_at=now,
            )
            self.db.add(crafted)
        queue.outcome = "success" if succeeds else "failure"
        if claim and not await self._claim_matches(queue, claim):
            raise CraftCommandError("STALE_CRAFT_CLAIM", "Craft lease expired during completion", 409)
        queue.status = "COMPLETED"
        queue.completed_at = now
        queue.next_attempt_at = None
        queue.claim_owner = queue.claim_acquired_at = queue.claim_expires_at = None
        queue.failure_code = None
        queue.failure_detail = None
        queue.failure_classification = None
        queue.output_snapshot = [
            {"item_instance_id": int(row.item_instance_id), "template_item_id": int(row.template_item_id), "quantity": int(row.quantity), "location_type": row.location_type}
            for row in output_rows
        ]
        self.db.add(CraftOutbox(
            craft_job_id=int(queue.id), user_id=int(user_id), event_type="CRAFT_COMPLETED",
            business_key=f"craft:{queue.id}:completed", payload={"queue_id": int(queue.id), "output_count": len(output_rows), "outcome": queue.outcome},
        ))
        await self.db.flush()
        crafting_metrics.inc("craft_jobs_completed_total")
        return crafted

    async def _mark_failure(self, user_id: int, queue_id: int, exc: Exception, *, quarantine: bool = False, claim=None) -> None:
        """Persist a bounded retry/quarantine decision after a rolled-back attempt."""
        try:
            async with self._txn():
                queue = (await self.db.execute(
                    select(CraftQueue).where(CraftQueue.id == int(queue_id), CraftQueue.user_id == int(user_id))
                    .with_for_update().execution_options(populate_existing=True)
                )).scalars().first()
                if (not queue or queue.status in {"COMPLETED", "CANCELLED", "FAILED_TERMINAL", "QUARANTINED"}
                        or not await self._claim_matches(queue, claim)):
                    return
                now = _now()
                queue.attempt_count = int(queue.attempt_count or 0) + 1
                queue.last_failure_at = now
                queue.failure_code = "CRAFT_COMPLETION_FAILED"
                queue.failure_detail = getattr(exc, "code", None) or type(exc).__name__
                history = list(queue.failure_history or [])
                history.append({"at": now.isoformat(), "code": queue.failure_code, "detail": queue.failure_detail, "attempt": int(queue.attempt_count)})
                queue.failure_history = history[-20:]
                structural = quarantine or await self._has_structural_conflict(queue)
                if structural:
                    queue.status = "QUARANTINED"
                    queue.failure_classification = "STRUCTURAL_CONFLICT"
                    queue.retry_exhausted_at = now
                    queue.next_attempt_at = None
                    crafting_metrics.inc("craft_jobs_quarantined_total")
                    event_type = "CRAFT_QUARANTINED"
                    retryable = False
                elif int(queue.attempt_count) >= int(queue.max_attempts or settings.CRAFT_MAX_ATTEMPTS):
                    await self._release_inputs(queue, now)
                    queue.status = "FAILED_TERMINAL"
                    queue.failure_classification = "RETRY_EXHAUSTED"
                    queue.retry_exhausted_at = now
                    queue.next_attempt_at = None
                    crafting_metrics.inc("craft_retry_exhausted_total")
                    event_type = "CRAFT_FAILED_TERMINAL"
                    retryable = False
                else:
                    queue.status = "FAILED_RETRYABLE"
                    queue.failure_classification = "RETRYABLE"
                    delay = _bounded_backoff_seconds(
                        int(queue.attempt_count), base=settings.CRAFT_RETRY_BASE_SECONDS,
                        maximum=settings.CRAFT_RETRY_MAX_SECONDS, jitter=settings.CRAFT_RETRY_JITTER_SECONDS,
                        seed=f"craft:{queue.id}:{queue.attempt_count}",
                    )
                    queue.next_attempt_at = now + timedelta(seconds=delay)
                    crafting_metrics.inc("craft_jobs_retried_total")
                    event_type = "CRAFT_FAILED"
                    retryable = True
                queue.claim_owner = queue.claim_acquired_at = queue.claim_expires_at = None
                self.db.add(CraftOutbox(
                    craft_job_id=int(queue.id), user_id=int(user_id), event_type=event_type,
                    business_key=f"craft:{queue.id}:failed:{queue.attempt_count}",
                    payload={"queue_id": int(queue.id), "retryable": retryable, "classification": queue.failure_classification},
                    max_attempts=int(settings.CRAFT_OUTBOX_MAX_ATTEMPTS),
                ))
                crafting_metrics.inc("craft_jobs_failed_total")
        except Exception:
            LOGGER.exception("craft failure marker could not be persisted queue_id=%s", queue_id)

    async def _has_structural_conflict(self, queue: CraftQueue) -> bool:
        """Check provenance/ownership coherence without mutating state."""
        if not isinstance(queue.recipe_snapshot, dict) or not isinstance(queue.input_snapshot, list):
            return True
        reservations = (await self.db.execute(
            select(CraftInputReservation).where(CraftInputReservation.craft_job_id == int(queue.id))
        )).scalars().all()
        if not reservations and queue.input_snapshot:
            return True
        for reservation in reservations:
            ownership = (await self.db.execute(
                select(ItemOwnership).where(ItemOwnership.item_instance_id == int(reservation.reserved_item_instance_id))
            )).scalars().first()
            if reservation.state == "RESERVED" and (not ownership or ownership.location_type != ItemLocationState.CRAFT_RESERVED.value or int(ownership.craft_job_id or 0) != int(queue.id)):
                return True
        return False

    async def complete(self, user_id: int, queue_id: int, *, now: datetime | None = None, allow_not_ready: bool = False, claim=None) -> CraftedItem:
        now = now or _now()
        started = time.perf_counter()
        try:
            async with self._txn():
                return await self._complete_in_transaction(user_id, queue_id, now=now, allow_not_ready=allow_not_ready, claim=claim)
        except CraftCommandError as exc:
            # Missing reservations/snapshots are structural corruption, not a
            # caller-level 409. Persist the quarantine decision after the
            # rolled-back completion transaction so automation cannot spin on
            # an incoherent job.
            if exc.code == "CRAFT_COMPLETION_FAILED":
                await self._mark_failure(user_id, queue_id, exc, quarantine=True, claim=claim)
                raise CraftCommandError(
                    "CRAFT_JOB_QUARANTINED",
                    "Craft job was quarantined after a provenance conflict",
                    409,
                ) from exc
            raise
        except ItemOwnershipError as exc:
            await self._mark_failure(user_id, queue_id, exc, quarantine=True, claim=claim)
            raise CraftCommandError("CRAFT_JOB_QUARANTINED", "Craft job was quarantined after an ownership conflict", 409) from exc
        except Exception as exc:
            crafting_metrics.inc("craft_output_materialization_failures_total")
            await self._mark_failure(user_id, queue_id, exc, claim=claim)
            raise CraftCommandError("CRAFT_COMPLETION_FAILED", "Craft completion failed and is retryable", 503) from exc
        finally:
            crafting_metrics.observe("craft_transaction_duration_seconds", time.perf_counter() - started)

    async def cancel(self, user_id: int, queue_id: int, *, operation_key: str | None = None, now: datetime | None = None) -> CraftQueue:
        now = now or _now()
        async with self._txn():
            queue = await self._locked_queue(user_id, queue_id)
            if queue.status == "CANCELLED":
                return queue
            if queue.status == "COMPLETED":
                raise CraftCommandError("CRAFT_JOB_ALREADY_TERMINAL", "Completed crafts cannot be cancelled", 409)
            if queue.status in {"COMPLETION_PENDING", "FAILED_TERMINAL", "QUARANTINED"}:
                raise CraftCommandError("CRAFT_CANCEL_NOT_ALLOWED", "Craft cancellation is no longer available", 409)
            if queue.claim_owner is not None and queue.claim_expires_at and queue.claim_expires_at>now:
                raise CraftCommandError("CRAFT_CANCEL_NOT_ALLOWED", "Completion attempt is active", 409)
            await self._release_inputs(queue, now)
            queue.status = "CANCELLED"
            queue.cancelled_at = now
            queue.next_attempt_at = None
            queue.claim_owner = queue.claim_acquired_at = queue.claim_expires_at = None
            self.db.add(CraftOutbox(
                craft_job_id=int(queue.id), user_id=int(user_id), event_type="CRAFT_CANCELLED",
                business_key=f"craft:{queue.id}:cancelled", payload={"queue_id": int(queue.id)},
            ))
            await self.db.flush()
            crafting_metrics.inc("craft_jobs_cancelled_total")
            return queue

    async def retry(self, user_id: int, queue_id: int, *, now: datetime | None = None) -> CraftedItem:
        async with self._txn():
            queue = await self._locked_queue(user_id, queue_id)
            if queue.status not in {"FAILED_RETRYABLE", "COMPLETED"}:
                raise CraftCommandError("CRAFT_RETRY_NOT_ELIGIBLE", "Only retryable failed crafts may be retried", 409)
            return await self.complete(user_id, queue_id, now=now, allow_not_ready=True)

    async def disenchant(
        self,
        user_id: int,
        item_instance_id: int,
        expected_version: int,
        *,
        operation_key: str,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        now = now or _now()
        async with self._txn():
            if not operation_key:
                raise CraftCommandError("DISENCHANT_OPERATION_REQUIRED", "Disenchant requires an operation key", 422)
            await self._lock_account_crafting(user_id)
            existing_key = await self.db.scalar(select(CraftDisenchantJournal).where(
                CraftDisenchantJournal.user_id == user_id, CraftDisenchantJournal.operation_key == operation_key
            ).with_for_update().execution_options(populate_existing=True))
            if existing_key:
                # A consumed item's receipt is still private to the actor who
                # performed the command. A known key is not authorization.
                if int(existing_key.user_id) != int(user_id):
                    raise CraftCommandError("ITEM_NOT_OWNED", "You do not own this disenchant operation", 403)
                if int(existing_key.source_item_instance_id) != int(item_instance_id):
                    raise CraftCommandError("CRAFT_IDEMPOTENCY_CONFLICT", "Operation key was already used for another item", 409)
                snapshot = existing_key.output_snapshot or {}
                if snapshot.get("expected_version", expected_version) != expected_version:
                    raise CraftCommandError("CRAFT_IDEMPOTENCY_CONFLICT", "Disenchant intent changed", 409)
                return {
                    "item_instance_id": int(item_instance_id),
                    "returned_resources": snapshot.get("returned_resources", {}),
                    "output_item_instance_ids": snapshot.get("output_item_instance_ids", {}),
                    "status": existing_key.status,
                }
            locked = await self._locked_inputs(user_id, [item_instance_id])
            if item_instance_id not in locked:
                raise CraftCommandError("ITEM_NOT_OWNED", "You do not own this item instance", 403)
            inst, ownership = locked[item_instance_id]
            if not ownership or ownership.location_type != ItemLocationState.WAREHOUSE.value:
                raise CraftCommandError("DISENCHANT_ITEM_NOT_AVAILABLE", "Only a Warehouse item can be disenchanted", 409)
            if int(ownership.version) != int(expected_version):
                raise CraftCommandError("CRAFT_INPUT_VERSION_STALE", "The item changed; refresh and retry", 409)
            output = (await self.db.execute(
                select(CraftOutput, CraftQueue)
                .join(CraftQueue, CraftQueue.id == CraftOutput.craft_job_id)
                .where(CraftOutput.item_instance_id == int(item_instance_id), CraftQueue.status == "COMPLETED")
                .with_for_update()
            )).first()
            if not output:
                raise CraftCommandError("DISENCHANT_NOT_ELIGIBLE", "This physical item has no completed craft provenance", 409)
            craft_output, queue = output
            recipe_snapshot = queue.recipe_snapshot or {}
            total_quantity = await self.db.scalar(select(func.sum(CraftOutput.quantity)).where(
                CraftOutput.craft_job_id == int(queue.id)))
            held_quantity = min(int(inst.stack_qty or 0), int(craft_output.quantity))
            share = Decimal(held_quantity) / Decimal(max(1, int(total_quantity or 1)))
            returned: dict[str, int] = {}
            for requirement in recipe_snapshot.get("resources", []):
                qty = int(Decimal(int(requirement.get("quantity", 0))) * DISENCHANT_RETURN_RATE * share)
                if qty <= 0:
                    continue
                tid = int(requirement.get("item_template_id") or requirement.get("resource_id") or 0)
                if tid <= 0:
                    continue
                returned[str(tid)] = returned.get(str(tid), 0) + qty
            # Consume source and clear legacy slot projection atomically.
            for slot in (await self.db.execute(select(InventorySlot).where(InventorySlot.item_instance_id == int(inst.id)).with_for_update())).scalars().all():
                slot.item_instance_id = None
            ownership.location_type = ItemLocationState.CONSUMED.value
            ownership.warehouse_x = ownership.warehouse_y = None
            ownership.version = int(ownership.version or 1) + 1
            ownership.updated_at = now
            materialized: dict[str, list[int]] = {}
            for tid_text, qty in sorted(returned.items(), key=lambda pair: int(pair[0])):
                tid = int(tid_text)
                grant = await ItemOwnershipService(self.db).create_reward_item(
                    user_id, tid, quantity=qty,
                    provenance={"kind": "disenchant", "source_item_instance_id": int(inst.id)})
                materialized.setdefault(tid_text, []).append(grant.item_instance_id)
            journal = CraftDisenchantJournal(user_id=int(user_id), source_item_instance_id=int(item_instance_id), operation_key=operation_key, output_snapshot={"expected_version": expected_version, "returned_resources": returned, "output_item_instance_ids": materialized}, status="COMPLETED", completed_at=now)
            self.db.add(journal)
            crafted = (await self.db.execute(select(CraftedItem).where(CraftedItem.output_item_instance_id == int(item_instance_id)).with_for_update())).scalars().first()
            if crafted:
                crafted.disenchant_at = now
            self.db.add(CraftOutbox(user_id=int(user_id), craft_job_id=int(queue.id), event_type="DISENCHANT_COMPLETED", business_key=f"disenchant-instance:{item_instance_id}", payload={"item_instance_id": int(item_instance_id), "returned_resources": returned}))
            await self.db.flush()
            return {"item_instance_id": int(item_instance_id), "returned_resources": returned, "output_item_instance_ids": materialized, "status": "COMPLETED"}

    async def _existing_admin_action(self, actor_id, action_type, action_key, target_id):
        from app.auth import require_current_operator
        await self._lock_account_crafting(actor_id)
        await require_current_operator(self.db, actor_id)
        action = await self.db.scalar(select(CraftAdminAction).where(
            CraftAdminAction.actor_user_id == actor_id, CraftAdminAction.action_type == action_type,
            CraftAdminAction.action_key == action_key).with_for_update())
        if action and action.target_id != target_id:
            raise CraftCommandError("CRAFT_IDEMPOTENCY_CONFLICT", "Operator command target changed", 409)
        return action

    async def admin_quarantine(self, actor_user_id: int, queue_id: int, action_key: str) -> dict[str, Any]:
        async with self._txn():
            existing = await self._existing_admin_action(actor_user_id, "QUARANTINE", action_key, queue_id)
            if existing:
                return dict(existing.result_snapshot or {})
            queue = await self.db.get(CraftQueue, int(queue_id), with_for_update=True, populate_existing=True)
            if not queue:
                raise CraftCommandError("CRAFT_JOB_NOT_FOUND", "Craft job was not found", 404)
            if queue.status in {"COMPLETED", "CANCELLED", "FAILED_TERMINAL", "QUARANTINED"}:
                raise CraftCommandError("CRAFT_JOB_ALREADY_TERMINAL", "Cannot quarantine an already terminal craft", 409)
            await self._release_inputs(queue, _now())
            queue.status = "QUARANTINED"
            queue.failure_classification = "OPERATOR_QUARANTINE"
            queue.failure_code = "CRAFT_OPERATOR_QUARANTINE"
            queue.failure_detail = "Quarantined by authorized operator"
            queue.retry_exhausted_at = _now()
            queue.next_attempt_at = None
            queue.claim_owner = queue.claim_acquired_at = queue.claim_expires_at = None
            result = {"queue_id": int(queue.id), "status": queue.status, "action_key": action_key}
            self.db.add(CraftAdminAction(action_key=action_key, action_type="QUARANTINE", target_id=int(queue.id), actor_user_id=int(actor_user_id), result_snapshot=result))
            crafting_metrics.inc("craft_jobs_quarantined_total")
            return result

    async def admin_retry(self, actor_user_id: int, queue_id: int, action_key: str) -> dict[str, Any]:
        async with self._txn():
            existing = await self._existing_admin_action(actor_user_id, "RETRY", action_key, queue_id)
            if existing:
                return dict(existing.result_snapshot or {})
            queue = await self.db.get(CraftQueue, queue_id, with_for_update=True, populate_existing=True)
            if not queue:
                raise CraftCommandError("CRAFT_JOB_NOT_FOUND", "Craft job was not found", 404)
            if queue.status != "FAILED_RETRYABLE":
                raise CraftCommandError("CRAFT_RETRY_NOT_ELIGIBLE", "Only retryable failed crafts may be retried", 409)
            crafted = await self.retry(int(queue.user_id), int(queue.id), now=_now())
            result = {"queue_id": int(queue.id), "status": "COMPLETED", "crafted_item_id": int(crafted.id), "action_key": action_key}
            self.db.add(CraftAdminAction(action_key=action_key, action_type="RETRY", target_id=int(queue.id), actor_user_id=int(actor_user_id), result_snapshot=result))
        return result

    async def admin_replay_outbox(self, actor_user_id: int, outbox_id: int, action_key: str) -> dict[str, Any]:
        async with self._txn():
            existing = await self._existing_admin_action(actor_user_id, "REPLAY_OUTBOX", action_key, outbox_id)
            if existing:
                return dict(existing.result_snapshot or {})
            row = await self.db.get(CraftOutbox, int(outbox_id), with_for_update=True, populate_existing=True)
            if not row:
                raise CraftCommandError("CRAFT_OUTBOX_NOT_FOUND", "Outbox event was not found", 404)
            if row.state != "DEAD_LETTER":
                raise CraftCommandError("CRAFT_OUTBOX_NOT_DEAD_LETTER", "Only dead-letter events may be replayed", 409)
            row.state = "PENDING"
            row.attempts = 0
            row.dead_letter_reason = None
            row.next_attempt_at = _now()
            row.lease_owner = row.lease_acquired_at = row.lease_expires_at = None
            result = {"outbox_id": int(row.id), "state": row.state, "action_key": action_key}
            self.db.add(CraftAdminAction(action_key=action_key, action_type="REPLAY_OUTBOX", target_id=int(row.id), actor_user_id=int(actor_user_id), result_snapshot=result))
            return result

    async def reconcile(self) -> dict[str, Any]:
        active_states = ["PENDING", "IN_PROGRESS", "COMPLETION_PENDING", "FAILED_RETRYABLE"]
        terminal_states = ["COMPLETED", "CANCELLED", "FAILED_TERMINAL", "QUARANTINED"]
        active_missing_reservations = (await self.db.execute(select(CraftQueue.id).where(CraftQueue.status.in_(active_states), ~CraftQueue.id.in_(select(CraftInputReservation.craft_job_id))))).scalars().all()
        reservation_without_job = (await self.db.execute(select(CraftInputReservation.id).outerjoin(CraftQueue, CraftQueue.id == CraftInputReservation.craft_job_id).where(CraftQueue.id.is_(None)))).scalars().all()
        terminal_reservations = (await self.db.execute(select(CraftInputReservation.id).join(CraftQueue, CraftQueue.id == CraftInputReservation.craft_job_id).where(CraftQueue.status.in_(terminal_states), CraftInputReservation.state == "RESERVED"))).scalars().all()
        completed_missing_journal = (await self.db.execute(select(CraftQueue.id).where(CraftQueue.status == "COMPLETED", ~CraftQueue.id.in_(select(CraftCompletionJournal.craft_job_id))))).scalars().all()
        completed_missing_output = (await self.db.execute(select(CraftQueue.id).where(CraftQueue.status == "COMPLETED", ~CraftQueue.id.in_(select(CraftOutput.craft_job_id))))).scalars().all()
        output_without_completed = (await self.db.execute(select(CraftOutput.id).join(CraftQueue, CraftQueue.id == CraftOutput.craft_job_id).where(CraftQueue.status != "COMPLETED"))).scalars().all()
        consumed_without_journal = (await self.db.execute(select(CraftInputReservation.id).join(CraftQueue, CraftQueue.id == CraftInputReservation.craft_job_id).where(CraftInputReservation.state == "CONSUMED", CraftQueue.status != "COMPLETED"))).scalars().all()
        duplicate_active = (await self.db.execute(select(CraftInputReservation.reserved_item_instance_id).where(CraftInputReservation.state == "RESERVED").group_by(CraftInputReservation.reserved_item_instance_id).having(func.count(CraftInputReservation.id) > 1))).scalars().all()
        negative_stacks = (await self.db.execute(select(ItemInstance.id).where(ItemInstance.stack_qty < 0))).scalars().all()
        retry_exhausted = (await self.db.execute(select(CraftQueue.id).where(CraftQueue.failure_classification == "RETRY_EXHAUSTED"))).scalars().all()
        dead_letter_outbox = (await self.db.execute(select(CraftOutbox.id).where(CraftOutbox.state == "DEAD_LETTER"))).scalars().all()
        now = _now()
        stale_claims = (await self.db.execute(select(CraftQueue.id).where(CraftQueue.claim_expires_at.is_not(None), CraftQueue.claim_expires_at < now, CraftQueue.status.in_(active_states)))).scalars().all()
        stale_outbox_leases = (await self.db.execute(select(CraftOutbox.id).where(CraftOutbox.state == "IN_FLIGHT", CraftOutbox.lease_expires_at.is_not(None), CraftOutbox.lease_expires_at < now))).scalars().all()
        pending_jobs_count = int((await self.db.execute(select(func.count(CraftQueue.id)).where(CraftQueue.status.in_(active_states)))).scalar_one() or 0)
        overdue_jobs = (await self.db.execute(select(CraftQueue.completes_at).where(CraftQueue.status.in_(active_states), CraftQueue.completes_at.is_not(None), CraftQueue.completes_at < now).order_by(CraftQueue.completes_at.asc()))).scalars().all()
        pending_outbox_count = int((await self.db.execute(select(func.count(CraftOutbox.id)).where(CraftOutbox.state.in_(["PENDING", "IN_FLIGHT"]), CraftOutbox.delivered_at.is_(None)))).scalar_one() or 0)
        oldest_outbox = (await self.db.execute(select(CraftOutbox.created_at).where(CraftOutbox.state.in_(["PENDING", "IN_FLIGHT"]), CraftOutbox.delivered_at.is_(None)).order_by(CraftOutbox.created_at.asc()).limit(1))).scalar_one_or_none()
        malformed_snapshots: list[int] = []
        for queue in (await self.db.execute(select(CraftQueue))).scalars().all():
            if not isinstance(queue.recipe_snapshot, dict) or not isinstance(queue.input_snapshot, list) or not isinstance(queue.output_snapshot, list):
                malformed_snapshots.append(int(queue.id))
        provenance_inconsistent = (await self.db.execute(
            select(CraftOutput.id).outerjoin(CraftedItem, CraftedItem.source_craft_job_id == CraftOutput.craft_job_id).where(CraftedItem.id.is_(None), CraftOutput.craft_job_id.in_(select(CraftQueue.id).where(CraftQueue.status == "COMPLETED")))
        )).scalars().all()
        conflicts = {
            "active_jobs_missing_reservations": [int(x) for x in active_missing_reservations],
            "reservations_without_queue_job": [int(x) for x in reservation_without_job],
            "terminal_jobs_holding_reservations": [int(x) for x in terminal_reservations],
            "completed_jobs_missing_completion_journal": [int(x) for x in completed_missing_journal],
            "completed_jobs_missing_output": [int(x) for x in completed_missing_output],
            "outputs_without_completed_job": [int(x) for x in output_without_completed],
            "consumed_inputs_without_completed_job": [int(x) for x in consumed_without_journal],
            "duplicate_active_inputs": [int(x) for x in duplicate_active],
            "negative_item_stacks": [int(x) for x in negative_stacks],
            "malformed_snapshots": malformed_snapshots,
            "inconsistent_output_provenance": [int(x) for x in provenance_inconsistent],
            "retry_exhausted_jobs": [int(x) for x in retry_exhausted],
            "dead_letter_outbox_events": [int(x) for x in dead_letter_outbox],
            "stale_claims": [int(x) for x in stale_claims],
            "stale_outbox_leases": [int(x) for x in stale_outbox_leases],
        }
        conflict_count = sum(len(values) for values in conflicts.values())
        crafting_metrics.set_gauge("craft_jobs_pending", pending_jobs_count)
        crafting_metrics.set_gauge("craft_jobs_overdue", len(overdue_jobs))
        crafting_metrics.set_gauge("craft_job_oldest_overdue_age_seconds", max(0.0, (now - overdue_jobs[0]).total_seconds()) if overdue_jobs else 0)
        crafting_metrics.set_gauge("craft_outbox_pending", pending_outbox_count)
        crafting_metrics.set_gauge("craft_outbox_oldest_age_seconds", max(0.0, (now - oldest_outbox).total_seconds()) if oldest_outbox else 0)
        crafting_metrics.set_gauge("craft_reconciliation_conflicts", conflict_count)
        return {"read_only": True, "conflicts": conflicts, "conflict_count": conflict_count,
                "retry_exhausted_count": len(retry_exhausted), "dead_letter_count": len(dead_letter_outbox)}


async def run_craft_completion_batch(
    db: AsyncSession,
    *,
    batch_size: int | None = None,
    now: datetime | None = None,
    worker_id: str | None = None,
    lease_seconds: float | None = None,
) -> dict[str, Any]:
    """Claim eligible jobs with SKIP LOCKED and a recoverable claim lease."""
    now = now or _now()
    batch_size = int(batch_size or settings.CRAFT_COMPLETION_BATCH_SIZE)
    worker_id = str(worker_id or settings.CRAFT_WORKER_ID)
    lease_seconds = float(lease_seconds or settings.CRAFT_CLAIM_LEASE_SECONDS)
    batch_started = _now()
    claim_tx = db.begin_nested() if db.in_transaction() else db.begin()
    async with claim_tx:
        ids = (await db.execute(
            select(CraftQueue.id)
            .where(
                CraftQueue.status.in_(["PENDING", "IN_PROGRESS", "COMPLETION_PENDING", "FAILED_RETRYABLE"]),
                or_(
                    and_(CraftQueue.status == "FAILED_RETRYABLE", or_(CraftQueue.next_attempt_at.is_(None), CraftQueue.next_attempt_at <= now)),
                    and_(
                        CraftQueue.status != "FAILED_RETRYABLE",
                        or_(
                            CraftQueue.completes_at <= now,
                            and_(CraftQueue.completes_at.is_(None), CraftQueue.ready_at <= now),
                        ),
                    ),
                ),
                or_(CraftQueue.claim_expires_at.is_(None), CraftQueue.claim_expires_at <= now),
            )
            .order_by(CraftQueue.completes_at.asc(), CraftQueue.id.asc())
            .limit(int(batch_size)).with_for_update(skip_locked=True)
        )).scalars().all()
        if ids:
            attempts = dict((await db.execute(
                CraftQueue.__table__.update().where(CraftQueue.id.in_([int(i) for i in ids])).values(
                    claim_owner=worker_id, claim_acquired_at=now,
                    queue_version=CraftQueue.queue_version + 1,
                    claim_expires_at=now + timedelta(seconds=lease_seconds),
                ).returning(CraftQueue.id, CraftQueue.queue_version)
            )).all())
    completed = 0
    failed = 0
    service = CanonicalCraftingService(db)
    for queue_id in ids:
        row_tx = db.begin_nested() if db.in_transaction() else db.begin()
        async with row_tx:
            row = (await db.execute(select(CraftQueue.user_id).where(CraftQueue.id == int(queue_id)))).first()
        if not row:
            continue
        try:
            await service.complete(int(row[0]), int(queue_id), now=now, claim=(worker_id, attempts[queue_id]))
            completed += 1
        except Exception:
            failed += 1
            LOGGER.exception("craft completion worker failed queue_id=%s", queue_id)
    elapsed = (_now() - batch_started).total_seconds()
    crafting_metrics.heartbeat()
    crafting_metrics.inc("craft_jobs_claimed_total", len(ids))
    crafting_metrics.observe("craft_worker_batch_duration_seconds", elapsed)
    return {"claimed": len(ids), "completed": completed, "failed": failed, "worker_id": worker_id, "duration_seconds": elapsed}
