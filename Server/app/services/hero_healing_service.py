"""Legacy paid healing only; commands never commit their caller's transaction.

Lock order: hero -> payer -> body parts -> orders -> operation receipt.
This matches hero-auction settlement (lot -> hero -> sorted accounts).
Reads project expired orders; trusted commands materialize the same completion.
"""
from __future__ import annotations
from contextlib import asynccontextmanager
import hashlib
import json
import math
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import select, text
from app.core.game_config import cfg
from app.core.time import utcnow_naive
from app.database.models.game_systems import HeroHealOrder, HeroHealingOperation, HealStatus
from app.database.models.hero import Hero, HeroBodyPart, BodyPartStatus
from app.database.models.user import User
from app.domain.legacy_hero_health import LEGACY_PARTS, LEGACY_STATUSES, legacy_condition, status_value
from app.services.accounting import AccountingService
from app.services.hero_activity import require_owner_epoch
from app.services.base_service import BaseService

PART_PENALTIES = {
    "head": {"skill_accuracy": -0.25, "stamina": -0.15},
    "torso": {"max_hp": -0.20, "armor": -0.10},
    "left_arm": {"attack": -0.15}, "right_arm": {"attack": -0.20},
    "left_leg": {"speed": -0.20}, "right_leg": {"speed": -0.25},
}
ACTIVE = (HealStatus.queued, HealStatus.in_progress)


class HeroHealingService(BaseService):
    def __init__(self, db):
        super().__init__(db)
        self.db = db

    @asynccontextmanager
    async def _txn(self):
        # Leave the outer transaction open even when the caller has not read yet.
        if not self.db.in_transaction():
            await self.db.begin()
        connection = await self.db.connection()
        if connection.dialect.name == "sqlite":
            # sqlite legacy transaction control does not BEGIN for SELECT/SAVEPOINT.
            raw = await connection.get_raw_connection()
            if not raw.driver_connection.in_transaction:
                await connection.execute(text("BEGIN"))
        async with self.db.begin_nested():
            yield

    async def authorize(self, hero_id, user_id, *, lock=False, mutate=False):
        query = select(Hero).where(Hero.id == hero_id).execution_options(populate_existing=True)
        if lock:
            query = query.with_for_update(of=Hero)
        hero = await self.db.scalar(query)
        if hero is None or hero.is_deleted:
            raise HTTPException(404, "Hero not found")
        if hero.owner_id != user_id:
            raise HTTPException(403, "You don't own this hero")
        if mutate and (hero.is_dead or hero.is_permadead or hero.is_on_auction):
            raise HTTPException(409, "Hero is unavailable for healing")
        if mutate:
            from app.services.hero_activity import assert_idle
            await assert_idle(self.db, hero_id, allow_healing=True)
        return hero

    async def _payer(self, user_id):
        user = await self.db.scalar(select(User).where(User.id == user_id).with_for_update()
                                    .execution_options(populate_existing=True))
        if user is None:
            raise HTTPException(404, "User not found")
        return user

    @staticmethod
    def _identity(operation_id, payload):
        key = operation_id if operation_id is not None else str(uuid4())
        if not isinstance(key, str) or not key.strip() or len(key) > 128:
            raise HTTPException(422, "Invalid operation_id")
        return key, hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @staticmethod
    def _storage_key(kind, key):
        # The pre-existing unique index covers (user, operation_id) only.
        return "heal:" + kind + ":" + hashlib.sha256(key.encode()).hexdigest()

    async def _replay(self, user_id, key, checksum, kind):
        # Pre-upgrade rows used the public ID verbatim. Check the original ID
        # in the response too: an encoded value is not a second client alias.
        rows = await self.db.scalars(select(HeroHealingOperation).where(
            HeroHealingOperation.user_id == user_id, HeroHealingOperation.operation_kind == kind,
            HeroHealingOperation.operation_id.in_([self._storage_key(kind, key), key])))
        receipt = next((row for row in rows if row.result_json.get("operation_id") == key), None)
        if receipt is None:
            return None
        if receipt.payload_checksum != checksum:
            raise HTTPException(409, "Healing operation_id was used with a different payload")
        order = await self.db.get(HeroHealOrder, receipt.order_id)
        order._command_result = dict(receipt.result_json)
        return order

    async def _charge(self, user, amount, order, kind, key):
        if not amount.is_finite() or amount < 0:
            raise HTTPException(409, "Invalid healing price configuration")
        if Decimal(user.balance or 0) - Decimal(user.reserved or 0) < amount:
            raise HTTPException(400, "Insufficient available balance")
        if not amount:
            return None
        return await AccountingService(self.db).adjust_balance(
            user.id, -amount, "healing_" + kind, reference_id=order.id, business_id=[order.id, key])

    async def _record(self, user_id, key, checksum, kind, order, amount, tx, **extra):
        result = dict(order_id=order.id, hero_id=order.hero_id, part_name=order.part_name,
                      severity=order.severity, status=order.status.value,
                      completes_at=order.completes_at.isoformat() + "Z",
                      gold_spent=float(order.gold_spent), charged_gold=float(amount),
                      operation_id=key, completed=order.status == HealStatus.completed, **extra)
        if kind == "start":
            result["message"] = f"Healing {order.part_name} ? completes in {order.heal_duration_sec // 60} min."
        if kind == "speedup":
            result.update(new_completes_at=result["completes_at"],
                          remaining_sec=max(0, math.ceil((order.completes_at - utcnow_naive()).total_seconds())),
                          gold_per_hour=cfg.healing.speedup_gold_per_hour)
        self.db.add(HeroHealingOperation(user_id=user_id, operation_id=self._storage_key(kind, key),
                    payload_checksum=checksum, operation_kind=kind, order_id=order.id,
                    currency_transaction_id=tx.id if tx else None, amount=amount,
                    result_json=result, created_at=utcnow_naive()))
        await self.db.flush()
        order._command_result = result
        return order

    async def start_heal(self, hero_id, user_id, part_name, *, operation_id=None, expected_owner_epoch=None):
        if part_name not in LEGACY_PARTS:
            raise HTTPException(422, "Unknown legacy body part")
        intent = dict(kind="start", hero_id=hero_id, part_name=part_name)
        if expected_owner_epoch is not None:
            intent["expected_owner_epoch"] = expected_owner_epoch
        key, checksum = self._identity(operation_id, intent)
        async with self._txn():
            hero = await self.authorize(hero_id, user_id, lock=True, mutate=True)
            require_owner_epoch(hero, expected_owner_epoch)
            payer = await self._payer(user_id)
            replay = await self._replay(user_id, key, checksum, intent["kind"])
            if replay is not None:
                return replay
            await self._resolve_locked(hero, utcnow_naive())
            part = await self.db.scalar(select(HeroBodyPart).where(
                HeroBodyPart.hero_id == hero_id, HeroBodyPart.part_name == part_name).with_for_update())
            if part is None:
                raise HTTPException(404, "Body part not found")
            active = await self.db.scalar(select(HeroHealOrder).where(
                HeroHealOrder.hero_id == hero_id, HeroHealOrder.part_name == part_name,
                HeroHealOrder.status.in_(ACTIVE)).with_for_update())
            if active is not None:
                return await self._record(user_id, key, checksum, "start", active, Decimal(0), None)
            if part.status == BodyPartStatus.HEALTHY:
                raise HTTPException(409, "Body part is already healthy")
            # Preserve ambiguous statuses; never apply an implicit default tariff.
            if part.status != BodyPartStatus.INJURED:
                raise HTTPException(409, "LEGACY_STATUS_REVIEW_REQUIRED")
            severity = part.status.value
            duration = int(cfg.healing.duration(severity, part_name))
            amount = Decimal(str(cfg.healing.cost(severity, part_name)))
            if duration <= 0:
                raise HTTPException(409, "Invalid healing duration configuration")
            now = utcnow_naive()
            order = HeroHealOrder(hero_id=hero_id, user_id=user_id, part_name=part_name,
                severity=severity, heal_duration_sec=duration, started_at=now,
                completes_at=now + timedelta(seconds=duration), gold_spent=amount,
                status=HealStatus.in_progress, body_status_at_start=severity,
                body_updated_at_start=part.updated_at)
            self.db.add(order)
            await self.db.flush()
            tx = await self._charge(payer, amount, order, "start", key)
            return await self._record(user_id, key, checksum, "start", order, amount, tx)

    async def speedup_with_gold(self, user_id, order_id, hours, *, operation_id=None, expected_owner_epoch=None):
        if isinstance(hours, bool) or not isinstance(hours, int) or hours < 1 or hours > 1_000_000:
            raise HTTPException(422, "Invalid speedup hours")
        intent = dict(kind="speedup", order_id=order_id, hours=hours)
        if expected_owner_epoch is not None:
            intent["expected_owner_epoch"] = expected_owner_epoch
        key, checksum = self._identity(operation_id, intent)
        async with self._txn():
            hero_id = await self.db.scalar(select(HeroHealOrder.hero_id).where(HeroHealOrder.id == order_id))
            if hero_id is None:
                raise HTTPException(404, "Heal order not found")
            hero = await self.authorize(hero_id, user_id, lock=True, mutate=True)
            require_owner_epoch(hero, expected_owner_epoch)
            payer = await self._payer(user_id)
            replay = await self._replay(user_id, key, checksum, intent["kind"])
            if replay is not None:
                return replay
            now = utcnow_naive()
            await self._resolve_locked(hero, now)
            order = await self.db.scalar(select(HeroHealOrder).where(HeroHealOrder.id == order_id)
                                         .with_for_update().execution_options(populate_existing=True))
            if order.status == HealStatus.completed:
                return await self._record(user_id, key, checksum, "speedup", order, Decimal(0), None, hours_skipped=0)
            if order.status != HealStatus.in_progress:
                raise HTTPException(409, "Heal order is not in progress")
            actual_hours = min(hours, math.ceil(max(0, (order.completes_at - now).total_seconds()) / 3600))
            amount = Decimal(actual_hours) * Decimal(str(cfg.healing.speedup_gold_per_hour))
            tx = await self._charge(payer, amount, order, "speedup", key)
            order.gold_spent = Decimal(order.gold_spent or 0) + amount
            order.completes_at = max(now, order.completes_at - timedelta(hours=actual_hours))
            await self.db.flush()
            await self._resolve_locked(hero, now)
            return await self._record(user_id, key, checksum, "speedup", order, amount, tx, hours_skipped=actual_hours)

    @staticmethod
    def _completion_reason(hero, part, order):
        if int(order.user_id) != int(hero.owner_id):
            return "owner_changed_review"
        if hero.is_dead or hero.is_permadead or hero.is_deleted:
            return "hero_unavailable_review"
        if part is None:
            return "missing_body_part_review"
        expected = order.body_status_at_start or status_value(order.severity)
        if expected not in LEGACY_STATUSES:
            return "ambiguous_legacy_status_review"
        if part.status == BodyPartStatus.HEALTHY:
            return None
        if status_value(part.status) != expected:
            return "body_status_changed_review"
        if order.body_updated_at_start is not None and order.body_updated_at_start != part.updated_at:
            return "body_updated_during_treatment_review"
        if order.body_updated_at_start is None and part.updated_at and part.updated_at > order.started_at:
            return "legacy_body_updated_during_treatment_review"
        return None

    async def _rows(self, hero_id, *, lock=False):
        parts = select(HeroBodyPart).where(HeroBodyPart.hero_id == hero_id).order_by(HeroBodyPart.id).execution_options(populate_existing=True)
        orders = select(HeroHealOrder).where(HeroHealOrder.hero_id == hero_id).order_by(HeroHealOrder.id).execution_options(populate_existing=True)
        if lock:
            parts, orders = parts.with_for_update(), orders.with_for_update()
        return list((await self.db.scalars(parts)).all()), list((await self.db.scalars(orders)).all())

    async def _resolve_locked(self, hero, now):
        parts, orders = await self._rows(hero.id, lock=True)
        by_name = {part.part_name: part for part in parts}
        completed = []
        for order in orders:
            if order.status != HealStatus.in_progress or order.completes_at > now:
                continue
            part = by_name.get(order.part_name)
            reason = self._completion_reason(hero, part, order)
            if reason is None:
                part.status = BodyPartStatus.HEALTHY
            order.completion_review_reason = reason
            order.status = HealStatus.completed
            order.completed_at = order.completes_at
            completed.append(order)
        if completed:
            hero.condition = legacy_condition(hero, [part.status for part in parts])
            await self.db.flush()
        return completed

    async def resolve_for_hero(self, hero_id, user_id):
        """Authorized command; caller commits. No new rehabilitation clock."""
        async with self._txn():
            hero = await self.authorize(hero_id, user_id, lock=True)
            return await self._resolve_locked(hero, utcnow_naive())

    async def due_hero_ids(self):
        return list((await self.db.scalars(select(HeroHealOrder.hero_id).where(
            HeroHealOrder.status == HealStatus.in_progress, HeroHealOrder.completes_at <= utcnow_naive())
            .distinct().order_by(HeroHealOrder.hero_id))).all())

    async def close_due(self, hero_id):
        """Trusted command of app.tasks.healing, which owns transaction and scheduling."""
        async with self._txn():
            # A hero held by another command is closed by that command or the next pass.
            hero = await self.db.scalar(select(Hero).where(Hero.id == hero_id)
                .with_for_update(of=Hero, skip_locked=True).execution_options(populate_existing=True))
            return [] if hero is None else await self._resolve_locked(hero, utcnow_naive())

    async def project(self, hero):
        """Internal read model for a hero whose caller already checked visibility."""
        parts, orders = await self._rows(hero.id)
        now = utcnow_naive()
        values = {part.part_name: status_value(part.status) for part in parts}
        by_name = {part.part_name: part for part in parts}
        history, active = [], []
        for order in orders:
            due = order.status == HealStatus.in_progress and order.completes_at <= now
            reason = self._completion_reason(hero, by_name.get(order.part_name), order) if due else order.completion_review_reason
            if due and reason is None:
                values[order.part_name] = "healthy"
            effective = HealStatus.completed if due else order.status
            row = dict(order_id=order.id, part_name=order.part_name, status=effective.value,
                       committed_status=order.status.value, completion_projected=due,
                       completion_review_reason=reason, completes_at=order.completes_at.isoformat() + "Z",
                       remaining_sec=max(0, math.ceil((order.completes_at - now).total_seconds())),
                       gold_spent=float(order.gold_spent), payer_user_id=order.user_id)
            history.append(row)
            if effective in ACTIVE:
                row["speedup_gold_cost"] = cfg.healing.speedup_cost(row["remaining_sec"])
                active.append(row)
        penalties, body = {}, []
        for part in parts:
            value = values[part.part_name]
            mult = 0 if value == "healthy" else .5 if value == "injured" else 1
            actual = {key: amount * mult for key, amount in PART_PENALTIES.get(part.part_name, {}).items()}
            for key, amount in actual.items():
                penalties[key] = penalties.get(key, 0) + amount
            supported = value == "injured" and part.part_name in LEGACY_PARTS
            body.append(dict(part=part.part_name, status=value, penalty=actual,
                requires_review=value not in {"healthy", "injured"} or part.part_name not in LEGACY_PARTS,
                heal_cost_gold=cfg.healing.cost(value, part.part_name) if supported else None,
                heal_duration_sec=cfg.healing.duration(value, part.part_name) if supported else None))
        return dict(server_now=now.isoformat() + "Z", body_parts=body, active_heals=active,
                    healing_history=history, is_healing=bool(active),
                    condition=legacy_condition(hero, values.values()).value,
                    stat_penalties={key: max(-.80, amount) for key, amount in penalties.items() if amount})

    async def get_hero_heal_status(self, hero_id, user_id):
        hero = await self.authorize(hero_id, user_id)
        return await self.project(hero)

    async def get_effective_stat_penalties(self, hero_id, user_id):
        return (await self.get_hero_heal_status(hero_id, user_id))["stat_penalties"]
