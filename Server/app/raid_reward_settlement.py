"""Automatic exactly-once Phase 2E reward settlement authority."""
from __future__ import annotations

import hashlib
import json
from datetime import timedelta
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Mapping
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import cast, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.config import raid_configuration_issues, settings
from app.database.models.combat_v2 import (
    CombatV2Battle, CombatV2BattleCheckpoint, CombatV2BattleEvent,
    CombatV2ReplayManifest,
)
from app.database.models.raid_canonical import (
    CanonicalRaidRoom, RaidBossIncarnation, RaidCombatLinkage,
    RaidContributionSnapshot, RaidEffectType, RaidLifecycleLease,
    RaidLifecycleLeaseStatus, RaidOutbox, RaidRewardSettlement,
    RaidRoomLockSnapshot, RaidSettlementEffect, RaidSettlementState, RaidOutboxState,
)
from app.services.base_service import BaseService
from app.services.raid_contribution import (
    ContributionProjection, RaidContributionError, RaidContributionService,
)
from app.services.raid_lifecycle import ActorContext, RaidLifecycleError, now_utc
from app.services.raid_reward_effects import RaidRewardEffectError, RaidRewardEffectService
from app.services.raid_reward_policy import (
    RaidRewardPolicyError, RaidRewardPolicyResolver, RewardEntry,
    RewardPolicySnapshot, deterministic_int, deterministic_unit,
)
from app.services.raid_settlement_metrics import raid_settlement_metrics
from app.services.raid_phase2h_faults import inject as phase2h_fault_inject


class RaidSettlementError(RaidLifecycleError):
    def __init__(self, code: str, message: str, status_code: int = 409, *, retryable: bool = False, quarantine: bool = False):
        super().__init__(code, message, status_code)
        self.retryable = retryable
        self.quarantine = quarantine


def _canonical(value: Any) -> bytes:
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")


def _sha(value: Any) -> str:
    raw = value if isinstance(value, bytes) else _canonical(value)
    return hashlib.sha256(raw).hexdigest()


def _enum(value: Any) -> str:
    return str(getattr(value, "value", value))


async def _lease_time(session):
    # One clock across replicas, sampled after any row-lock wait.
    if session.get_bind().dialect.name == "postgresql":
        from sqlalchemy import func
        return await session.scalar(select(func.clock_timestamp()))
    return now_utc()


async def _locked_settlement_lease(session, linkage_id):
    return await session.scalar(select(RaidLifecycleLease).where(
        RaidLifecycleLease.lease_key == f"raid-settlement:{linkage_id}"
    ).with_for_update().execution_options(populate_existing=True))


def _owns_settlement_attempt(lease, owner, attempt, now):
    return (lease is not None and _enum(lease.status) == RaidLifecycleLeaseStatus.CLAIMED.value
            and lease.owner_id == owner and type(attempt) is int and attempt > 0
            and lease.attempt_count == attempt and lease.lease_expires_at > now)


class RaidRewardSettlementService(BaseService):
    """Single room-level transaction for contribution and all reward effects."""

    def __init__(self, session: Any, *, worker_id: str | None = None):
        super().__init__(session)
        self.worker_id = worker_id or settings.RAID_SETTLEMENT_WORKER_ID
        self.contributions = RaidContributionService(session)
        self.policy_resolver = RaidRewardPolicyResolver()
        self.effects = RaidRewardEffectService(session)

    def _require_enabled(self) -> None:
        if not settings.RAID_SETTLEMENT_ENABLED or not settings.RAID_V2_ENABLED or not settings.RAID_WRITES_ENABLED:
            raise RaidSettlementError("RAID_SETTLEMENT_DISABLED", "Canonical raid settlement is disabled.", 503)
        issues = raid_configuration_issues()
        if issues:
            raise RaidSettlementError("RAID_CONFIGURATION_INVALID", "; ".join(issues), 503)

    @staticmethod
    def _require_worker(actor: Any) -> None:
        if actor is None:
            return
        principal = ActorContext.from_value(actor)
        if principal.role not in {"worker", "admin"}:
            raise RaidSettlementError("RAID_SETTLEMENT_WORKER_REQUIRED", "Only the supervised settlement worker may settle rewards.", 403)

    async def _verify_attempt(self, lease, attempt):
        now = await _lease_time(self.session)
        if not _owns_settlement_attempt(lease, self.worker_id, attempt, now):
            raise RaidSettlementError("RAID_SETTLEMENT_LEASE_CONFLICT", "The settlement attempt no longer owns a live lease.", 409, retryable=True)
        return now

    async def settle(self, linkage_id: str, *, actor: Any = None,
                     lease_attempt: int | None = None) -> RaidRewardSettlement:
        self._require_enabled()
        self._require_worker(actor)
        # Match claim's linkage -> lease order, including when a lease does
        # not exist yet. Hold both locks through all reward writes and commit.
        async with self.session.begin_nested():
            linkage = await self.session.scalar(select(RaidCombatLinkage).where(
                RaidCombatLinkage.id == linkage_id
            ).with_for_update().execution_options(populate_existing=True))
            if linkage is None:
                raise RaidSettlementError("RAID_LINKAGE_NOT_FOUND", "Raid combat linkage was not found.", 404)
            lease = await _locked_settlement_lease(self.session, linkage_id)
            claimed = lease is not None and _enum(lease.status) == RaidLifecycleLeaseStatus.CLAIMED.value
            is_worker = actor is not None and ActorContext.from_value(actor).role == "worker"
            if claimed or is_worker or lease_attempt is not None:
                await self._verify_attempt(lease, lease_attempt)
        if _enum(linkage.status) != "COMPLETED" or _enum(linkage.outcome) != "RAIDERS_VICTORY":
            raise RaidSettlementError("RAID_SETTLEMENT_NOT_ELIGIBLE", "Only a completed raider victory may settle rewards.", 409)
        context = (await self.session.execute(
            select(CanonicalRaidRoom, RaidBossIncarnation).join(RaidBossIncarnation, RaidBossIncarnation.id == CanonicalRaidRoom.incarnation_id).where(CanonicalRaidRoom.id == linkage.room_id)
        )).first()
        if context is None:
            raise RaidSettlementError("RAID_ROOM_NOT_FOUND", "Canonical raid room was not found.", 404)
        room, incarnation = context
        if _enum(room.state) != "COMPLETED" or _enum(incarnation.state) != "DEFEATED":
            raise RaidSettlementError("RAID_SETTLEMENT_LIFECYCLE_INCOMPLETE", "Raid victory finalization is incomplete.", 409)
        lock = await self.session.scalar(select(RaidRoomLockSnapshot).where(RaidRoomLockSnapshot.room_id == room.id))
        if lock is None:
            raise RaidSettlementError("RAID_SETTLEMENT_LOCK_MISSING", "Immutable lock snapshot is missing.", 422)
        from app.core.mvp_raid_profile import selected, matches_policy, require_owned
        if selected() or matches_policy(lock.snapshot_json):
            await require_owned(self.session)
            if not matches_policy(lock.snapshot_json):
                raise RaidSettlementError("MVP_RAID_SCOPE_REJECTED", "Owned local settlement requires its original local lock; old encounters are not retroactive.", 409)
        battle = await self.session.scalar(select(CombatV2Battle).where(CombatV2Battle.battle_uuid == linkage.combat_battle_uuid))
        manifest = await self.session.scalar(select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id)) if battle is not None else None
        events = list((await self.session.scalars(select(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id).order_by(CombatV2BattleEvent.seq))).all()) if battle is not None else []
        checkpoints = list((await self.session.scalars(select(CombatV2BattleCheckpoint).where(CombatV2BattleCheckpoint.battle_id == battle.id).order_by(CombatV2BattleCheckpoint.tick))).all()) if battle is not None else []
        if battle is None or manifest is None or battle.status != "completed" or not checkpoints:
            raise RaidSettlementError("RAID_SETTLEMENT_REPLAY_INCOMPLETE", "Reward settlement requires a coherent completed replay.", 422)
        try:
            policy = self.policy_resolver.resolve(lock)
        except RaidRewardPolicyError as exc:
            raise RaidSettlementError(exc.code, exc.message, exc.status_code) from exc

        locked_transaction = self.session.sync_session.get_transaction()
        projection = await self.contributions.project(linkage.id, commit=False)
        # Projection can recover a unique-key race by rolling back and reading
        # another projection. That snapshot no longer holds our admission locks.
        if self.session.sync_session.get_transaction() is not locked_transaction:
            raise RaidSettlementError("RAID_SETTLEMENT_CONCURRENCY_CONFLICT", "Settlement lost its locked transaction.", 503, retryable=True)
        business_key = self._business_key(room.id, battle.battle_uuid, policy.version, projection.projection_key)
        existing = await self.session.scalar(select(RaidRewardSettlement).where(RaidRewardSettlement.settlement_business_key == business_key).with_for_update().execution_options(populate_existing=True))
        if existing is not None:
            if _enum(existing.outcome) != "RAIDERS_VICTORY" or str((existing.input_snapshot or {}).get("source_checksum", projection.source_checksum)) != projection.source_checksum:
                if claimed:
                    await self._verify_attempt(lease, lease_attempt)
                existing.state = RaidSettlementState.QUARANTINED.value
                existing.terminal_reason = "incompatible-settlement-input"
                await self.session.commit()
                raise RaidSettlementError("RAID_SETTLEMENT_INPUT_CONFLICT", "Settlement business key has incompatible input.", 409, quarantine=True)
            if _enum(existing.state) == RaidSettlementState.COMPLETED.value:
                return existing
            existing.state = RaidSettlementState.IN_PROGRESS.value
            existing.attempt_count = int(existing.attempt_count or 0) + 1
            settlement = existing
        else:
            settlement = RaidRewardSettlement(
                id=str(uuid5(NAMESPACE_URL, business_key)), room_id=room.id,
                combat_linkage_id=linkage.id, outcome="RAIDERS_VICTORY",
                policy_version=policy.version, settlement_business_key=business_key,
                state=RaidSettlementState.IN_PROGRESS.value, attempt_count=1,
                input_snapshot=self._input_snapshot(room, incarnation, linkage, battle, manifest, projection, policy),
            )
            self.session.add(settlement)
        try:
            async with self._txn():
                await self.session.flush()
                plans = self._plan_effects(settlement, projection, policy, room_category=str(room.room_category), battle_uuid=battle.battle_uuid)
                effect_rows: list[RaidSettlementEffect] = []
                applied_results: list[dict[str, Any]] = []
                provenance = {
                    "room_id": str(room.id), "incarnation_id": str(incarnation.id),
                    "battle_uuid": battle.battle_uuid, "settlement_id": settlement.id,
                    "reward_policy_version": policy.version,
                }
                for plan in plans:
                    effect = RaidSettlementEffect(
                        id=str(uuid5(NAMESPACE_URL, str(plan["effect_key"]))),
                        settlement_id=settlement.id, effect_key=str(plan["effect_key"]),
                        effect_type=str(plan["effect_type"]), user_id=plan.get("user_id"),
                        clan_id=plan.get("clan_id"), payload_snapshot=dict(plan["payload"]), state="PENDING",
                    )
                    self.session.add(effect)
                    effect_rows.append(effect)
                await self.session.flush()
                for effect in effect_rows:
                    effect_provenance = {**provenance, "effect_key": effect.effect_key}
                    applied_results.append(await self.effects.apply(effect, provenance=effect_provenance))
                    raid_settlement_metrics.inc("effects_applied", effect_type=_enum(effect.effect_type))
                    if len(applied_results) == 1:
                        phase2h_fault_inject("first_reward_effect")
                plan_snapshot = {"effects": plans, "plan_checksum": _sha(plans), "source_checksum": projection.source_checksum}
                settlement.result_snapshot = {"plan_checksum": plan_snapshot["plan_checksum"], "effects": applied_results, "effect_count": len(effect_rows)}
                settlement.state = RaidSettlementState.COMPLETED.value
                settlement.completed_at = now_utc()
                settlement.lease_owner = self.worker_id
                settlement.lease_expires_at = None
                await RaidRewardOutboxService(self.session).ensure_events(settlement, applied_results)
                await self.session.flush()
            phase2h_fault_inject("settlement_before_commit")
            if claimed:
                # The work may have outlasted the lease even while a successor
                # was blocked. Expired attempts roll back every effect.
                finished_at = await self._verify_attempt(lease, lease_attempt)
                lease.status = RaidLifecycleLeaseStatus.RELEASED.value
                lease.released_at = lease.lease_expires_at = finished_at
            await self.session.commit()
            phase2h_fault_inject("after_settlement_commit")
            raid_settlement_metrics.inc("settlements_completed", state="COMPLETED", outcome="RAIDERS_VICTORY")
            return settlement
        except IntegrityError:
            await self.session.rollback()
            existing = await self.session.scalar(select(RaidRewardSettlement).where(RaidRewardSettlement.settlement_business_key == business_key))
            if existing is not None and _enum(existing.state) == RaidSettlementState.COMPLETED.value:
                return existing
            raise RaidSettlementError("RAID_SETTLEMENT_CONCURRENCY_CONFLICT", "Concurrent settlement creation conflicted.", 503, retryable=True)
        except RaidRewardEffectError as exc:
            await self.session.rollback()
            raise RaidSettlementError(exc.code, exc.message, exc.status_code, retryable=exc.retryable) from exc
        except SQLAlchemyError as exc:
            await self.session.rollback()
            raise RaidSettlementError("RAID_SETTLEMENT_TRANSIENT_FAILURE", "Settlement transaction failed.", 503, retryable=True) from exc
        except Exception:
            # Worker lease cleanup commits its own coordination transaction.
            # It must never commit preflushed settlement/effects left by a
            # non-SQL failure in this business transaction.
            await self.session.rollback()
            raise

    @staticmethod
    def _business_key(room_id: str, battle_uuid: str, policy_version: str, projection_key: str) -> str:
        return "raid-settlement:" + _sha({"room_id": room_id, "battle_uuid": battle_uuid, "policy_version": policy_version, "projection_key": projection_key})

    @staticmethod
    def _input_snapshot(room: Any, incarnation: Any, linkage: Any, battle: Any, manifest: Any, projection: ContributionProjection, policy: RewardPolicySnapshot) -> dict[str, Any]:
        return {
            "room_id": str(room.id), "incarnation_id": str(incarnation.id),
            "linkage_id": str(linkage.id), "battle_uuid": str(battle.battle_uuid),
            "replay_manifest_id": str(manifest.id), "source_checksum": projection.source_checksum,
            "event_count": projection.event_count, "policy_version": policy.version,
            "policy_snapshot": dict(policy.raw), "contribution_projection_key": projection.projection_key,
            "contribution_rows": [
                {"scope": _enum(row.scope_type), "user_id": row.user_id, "hero_id": row.hero_id, "clan_id": row.clan_id, "score": str(row.score), "normalized_share": str(row.normalized_share), "meaningful_action": bool(row.meaningful_action), "eligible": bool(row.eligible), "component_snapshot": row.component_snapshot}
                for row in projection.rows
            ],
        }

    def _plan_effects(self, settlement: Any, projection: ContributionProjection, policy: RewardPolicySnapshot, *, room_category: str, battle_uuid: str) -> list[dict[str, Any]]:
        player_rows = {int(row.user_id): row for row in projection.rows if _enum(row.scope_type) == "PLAYER" and row.user_id is not None}
        clan_rows = {int(row.clan_id): row for row in projection.rows if _enum(row.scope_type) == "CLAN" and row.clan_id is not None}
        eligible_players = [(uid, row) for uid, row in sorted(player_rows.items()) if bool(row.eligible)]
        eligible_clans = [(cid, row) for cid, row in sorted(clan_rows.items()) if bool(row.eligible)]
        plans: list[dict[str, Any]] = []
        for entry in policy.entries:
            if entry.scope == "ULTRA_RARE" or entry.ultra_rare:
                if eligible_players:
                    selected = self._weighted_owner(eligible_players, entry, f"{settlement.id}:{entry.key}:player", policy.contribution_probability_cap)
                    plan = self._plan_for_owner(entry, owner=f"user:{selected[0]}", share=Decimal(str(selected[1].normalized_share)), settlement=settlement, battle_uuid=battle_uuid, user_id=selected[0])
                    if plan is not None:
                        plans.append(plan)
            elif entry.scope == "PERSONAL":
                for user_id, row in eligible_players:
                    plan = self._plan_for_owner(entry, owner=str(user_id), share=Decimal(str(row.normalized_share)), settlement=settlement, battle_uuid=battle_uuid, user_id=user_id)
                    if plan is not None:
                        plans.append(plan)
            elif entry.scope == "CLAN":
                for clan_id, row in eligible_clans:
                    plan = self._plan_for_owner(entry, owner=f"clan:{clan_id}", share=Decimal(str(row.normalized_share)), settlement=settlement, battle_uuid=battle_uuid, clan_id=clan_id, force_effect_type="CLAN")
                    if plan is not None:
                        plans.append(plan)
            elif entry.scope in {"COALITION", "ROOM"}:
                if eligible_clans:
                    selected = self._weighted_owner(eligible_clans, entry, f"{settlement.id}:{entry.key}:clan", policy.contribution_probability_cap)
                    plan = self._plan_for_owner(entry, owner=f"clan:{selected[0]}", share=Decimal(str(selected[1].normalized_share)), settlement=settlement, battle_uuid=battle_uuid, clan_id=selected[0], force_effect_type="CLAN" if entry.scope == "COALITION" else None)
                    if plan is not None:
                        plans.append(plan)
        if policy.raw.get("local_profile"):
            for plan in plans:
                plan["payload"].update(local_profile=dict(policy.raw["local_profile"]),
                    local_material=dict(policy.raw["local_material"]), material_sha256=policy.raw["material_sha256"])
        return sorted(plans, key=lambda plan: str(plan["effect_key"]))

    @staticmethod
    def _weighted_owner(candidates: list[tuple[int, Any]], entry: RewardEntry, namespace: str, cap: Decimal) -> tuple[int, Any]:
        weights = [(owner, row, min(max(Decimal("0"), Decimal(str(row.normalized_share))), cap)) for owner, row in candidates]
        total = sum((weight for _, _, weight in weights), Decimal("0"))
        if total <= 0:
            return sorted(candidates, key=lambda item: item[0])[0]
        target = deterministic_unit(namespace) * total
        cursor = Decimal("0")
        for owner, row, weight in weights:
            cursor += weight
            if target < cursor:
                return owner, row
        return weights[-1][0], weights[-1][1]

    @staticmethod
    def _plan_for_owner(entry: RewardEntry, *, owner: str, share: Decimal, settlement: Any, battle_uuid: str, user_id: int | None = None, clan_id: int | None = None, force_effect_type: str | None = None) -> dict[str, Any] | None:
        namespace = f"{settlement.id}:{battle_uuid}:{entry.key}:{owner}"
        chance = entry.chance * (min(share, Decimal("1")) if entry.contribution_scaled else Decimal("1"))
        if not entry.guaranteed and deterministic_unit(namespace + ":chance") >= chance:
            return None
        quantity = deterministic_int(namespace + ":quantity", entry.min_quantity, entry.max_quantity)
        amount = entry.base_amount * (share if entry.contribution_scaled else Decimal("1"))
        if entry.effect_type == "CURRENCY":
            amount = amount.quantize(Decimal("0.01"), ROUND_HALF_UP)
        else:
            amount = Decimal(quantity if entry.base_amount == 0 else entry.base_amount)
        if amount <= 0:
            return None
        effect_type = force_effect_type or entry.effect_type
        payload = dict(entry.payload)
        payload.update({"amount": str(amount), "quantity": quantity, "reward_entry_key": entry.key, "policy_version": entry.payload.get("policy_version", "")})
        if entry.resource_code:
            payload["resource_code"] = entry.resource_code
        if entry.item_template_id is not None:
            payload["item_template_id"] = entry.item_template_id
        owner_digest = _sha({"entry": entry.key, "owner": owner})[:32]
        return {"effect_key": f"raid-effect:{settlement.id}:{owner_digest}", "effect_type": effect_type, "user_id": user_id, "clan_id": clan_id, "payload": payload}


class RaidRewardOutboxService(BaseService):
    """Transactional outbox creation and leased at-least-once delivery."""

    async def ensure_events(self, settlement: RaidRewardSettlement, results: list[dict[str, Any]]) -> list[RaidOutbox]:
        events = [
            (f"raid-settlement-completed:{settlement.id}", "SETTLEMENT_COMPLETED", {"settlement_id": settlement.id, "result": results}),
            (f"raid-rewards-granted:{settlement.id}", "REWARD_NOTIFICATION_AVAILABLE", {"settlement_id": settlement.id, "effect_count": len(results)}),
        ]
        rows: list[RaidOutbox] = []
        for key, event_type, payload in events:
            existing = await self.session.scalar(select(RaidOutbox).where(RaidOutbox.event_key == key))
            if existing is not None:
                rows.append(existing)
                continue
            row = RaidOutbox(id=str(uuid5(NAMESPACE_URL, key)), event_key=key, event_type=event_type, aggregate_type="raid_settlement", aggregate_id=str(settlement.id), payload_snapshot=payload, state=RaidOutboxState.PENDING.value, attempt_count=0)
            self.session.add(row)
            rows.append(row)
        await self.session.flush()
        return rows

    async def claim_pending(self, *, worker_id: str | None = None) -> RaidOutbox | None:
        owner = worker_id or settings.RAID_OUTBOX_WORKER_ID
        now = await _lease_time(self.session)
        query = select(RaidOutbox).where(
            or_(
                RaidOutbox.state == RaidOutboxState.PENDING.value,
                (RaidOutbox.state == RaidOutboxState.IN_FLIGHT.value)
                & (RaidOutbox.lease_expires_at.is_(None) | (RaidOutbox.lease_expires_at <= now)),
            ),
            RaidOutbox.attempt_count < int(settings.RAID_OUTBOX_MAX_ATTEMPTS),
            (RaidOutbox.next_retry_at.is_(None) | (RaidOutbox.next_retry_at <= now)),
        ).order_by(RaidOutbox.created_at, RaidOutbox.event_key).limit(1).with_for_update(of=RaidOutbox, skip_locked=True)
        from app.core.mvp_raid_profile import selected, marker, require_owned
        if selected():
            await require_owned(self.session)
            query = query.join(RaidRewardSettlement, RaidRewardSettlement.id == RaidOutbox.aggregate_id).join(
                RaidRoomLockSnapshot, RaidRoomLockSnapshot.room_id == RaidRewardSettlement.room_id).where(
                    RaidOutbox.aggregate_type == "raid_settlement",
                    cast(RaidRoomLockSnapshot.snapshot_json, JSONB)["local_profile"] == marker())
        row = await self.session.scalar(query.execution_options(populate_existing=True))
        if row is None:
            return None
        row.state = RaidOutboxState.IN_FLIGHT.value
        row.lease_owner = owner
        row.lease_expires_at = await _lease_time(self.session) + timedelta(seconds=float(settings.RAID_OUTBOX_LEASE_SECONDS))
        row.attempt_count = int(row.attempt_count or 0) + 1
        await self.session.commit()
        phase2h_fault_inject("outbox_lease_acquired_drain")
        return row

    async def _locked_delivery(self, row_id, owner, attempt_count):
        row = await self.session.scalar(select(RaidOutbox).where(RaidOutbox.id == row_id)
                                        .with_for_update().execution_options(populate_existing=True))
        if row is None:
            raise RaidSettlementError("RAID_OUTBOX_NOT_FOUND", "Outbox event was not found.", 404)
        if _enum(row.state) == RaidOutboxState.DELIVERED.value:
            return row, None
        now = await _lease_time(self.session)
        expires = row.lease_expires_at
        if expires is not None and expires.tzinfo is None:
            expires = expires.replace(tzinfo=now.tzinfo)
        if (_enum(row.state) != RaidOutboxState.IN_FLIGHT.value or row.lease_owner != owner
                or type(attempt_count) is not int or attempt_count < 1 or row.attempt_count != attempt_count
                or expires is None or expires <= now):
            raise RaidSettlementError("RAID_OUTBOX_LEASE_CONFLICT", "The outbox attempt no longer owns a live lease.", 409, retryable=True)
        return row, now

    async def deliver(self, row_id: str, *, worker_id: str | None = None,
                      attempt_count: int | None = None, callback: Any = None) -> RaidOutbox:
        """Publish outside SQL; accept an acknowledgement only for the exact live claim."""
        from copy import deepcopy
        owner = worker_id or settings.RAID_OUTBOX_WORKER_ID
        if self.session.in_transaction():
            raise RaidSettlementError("RAID_OUTBOX_TRANSACTION_ACTIVE", "Commit the claim before outbox delivery.")
        async with self.session.begin():
            row, checked_at = await self._locked_delivery(row_id, owner, attempt_count)
            if checked_at is None:
                return row
            payload = deepcopy(row.payload_snapshot)

        failure = None
        if callback is not None:
            try:
                await callback(payload)
            except Exception as exc:
                failure = exc

        # A successor may already own the same row, even under the same worker ID.
        # Neither an old success nor a late timeout may change its lease or retry.
        async with self.session.begin():
            row, now = await self._locked_delivery(row_id, owner, attempt_count)
            if now is None:
                return row
            row.lease_owner = None
            row.lease_expires_at = None
            row.next_retry_at = None
            row.dead_letter_reason = None
            if failure is None:
                row.state = RaidOutboxState.DELIVERED.value
                row.delivered_at = now
            else:
                retryable = row.attempt_count < int(settings.RAID_OUTBOX_MAX_ATTEMPTS)
                if retryable:
                    row.state = RaidOutboxState.PENDING.value
                    row.next_retry_at = now + timedelta(seconds=float(settings.RAID_SETTLEMENT_RETRY_BASE_SECONDS))
                else:
                    row.state = RaidOutboxState.DEAD_LETTER.value
                    row.dead_letter_reason = type(failure).__name__[:512]
        if failure is not None:
            raise RaidSettlementError("RAID_OUTBOX_DELIVERY_FAILED", "Outbox delivery failed.", 503, retryable=retryable) from failure
        return row


__all__ = ["RaidSettlementError", "RaidRewardSettlementService", "RaidRewardOutboxService"]
