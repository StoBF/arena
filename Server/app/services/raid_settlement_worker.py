"""Separately supervised contribution/reward settlement worker boundary."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import cast, select, text
from sqlalchemy.dialects.postgresql import JSONB

from app.core.config import raid_configuration_issues, settings
from app.database.models.raid_canonical import (
    RaidCanonicalRoom, RaidCombatLinkage, RaidLifecycleLease,
    RaidLifecycleLeaseStatus, RaidRewardSettlement, RaidRoomLockSnapshot,
)
from app.services.raid_reward_settlement import (
    RaidRewardSettlementService, RaidSettlementError, _lease_time,
    _locked_settlement_lease, _owns_settlement_attempt,
)
from app.services.raid_phase2h_faults import inject as phase2h_fault_inject


@dataclass(frozen=True)
class SettlementClaim:
    id: str
    attempt_count: int


class RaidSettlementWorkerService:
    def __init__(self, session: Any, *, worker_id: str | None = None):
        self.session = session
        self.worker_id = worker_id or settings.RAID_SETTLEMENT_WORKER_ID

    def _require_enabled(self) -> None:
        if not settings.RAID_SETTLEMENT_WORKER_ENABLED:
            raise RaidSettlementError("RAID_SETTLEMENT_WORKER_DISABLED", "Settlement worker is disabled.", 503)
        issues = raid_configuration_issues()
        if issues:
            raise RaidSettlementError("RAID_CONFIGURATION_INVALID", "; ".join(issues), 503)

    async def claim_pending(self) -> SettlementClaim | None:
        self._require_enabled()
        now = await _lease_time(self.session)
        active = select(RaidLifecycleLease.id).where(
            RaidLifecycleLease.lease_key == "raid-settlement:" + RaidCombatLinkage.id,
            RaidLifecycleLease.status == RaidLifecycleLeaseStatus.CLAIMED.value,
            RaidLifecycleLease.lease_expires_at > now,
        ).exists()
        query = (
            select(RaidCombatLinkage)
            .join(RaidCanonicalRoom, RaidCanonicalRoom.id == RaidCombatLinkage.room_id)
            .outerjoin(RaidRewardSettlement, RaidRewardSettlement.room_id == RaidCanonicalRoom.id)
            .where(
                RaidCombatLinkage.status == "COMPLETED",
                RaidCombatLinkage.outcome == "RAIDERS_VICTORY",
                RaidCanonicalRoom.state == "COMPLETED",
                RaidRewardSettlement.id.is_(None),
                ~active,
            )
            .order_by(RaidCombatLinkage.completed_at, RaidCombatLinkage.id)
            .limit(1)
            # PostgreSQL rejects FOR UPDATE on the nullable side of the
            # outer-joined settlement table.  Lock only the linkage row that
            # this worker claims; the settlement absence predicate remains
            # part of the same snapshot and the lease below is authoritative.
            .with_for_update(of=RaidCombatLinkage, skip_locked=True)
        )
        from app.core.mvp_raid_profile import selected, marker, require_owned
        if selected():
            await require_owned(self.session)
            query = query.join(RaidRoomLockSnapshot, RaidRoomLockSnapshot.room_id == RaidCanonicalRoom.id).where(
                cast(RaidRoomLockSnapshot.snapshot_json, JSONB)["local_profile"] == marker())
        async with self.session.begin_nested() as claim:
            linkage = await self.session.scalar(query.execution_options(populate_existing=True))
            if linkage is None:
                return None
            lease = await _locked_settlement_lease(self.session, linkage.id)
            # The discovery query can have taken its snapshot before the
            # preceding worker committed. Re-read under the linkage lock.
            settled = await self.session.scalar(select(RaidRewardSettlement.id).where(
                RaidRewardSettlement.room_id == linkage.room_id))
            now = await _lease_time(self.session)
            if settled is not None or (lease is not None and lease.status == RaidLifecycleLeaseStatus.CLAIMED.value
                                       and lease.lease_expires_at > now):
                await claim.rollback()
                return None
            if lease is None:
                key = f"raid-settlement:{linkage.id}"
                lease = RaidLifecycleLease(id=str(uuid5(NAMESPACE_URL, key)), lease_key=key,
                                            subject_type="settlement", subject_id=str(linkage.id), attempt_count=0)
                self.session.add(lease)
            lease.owner_id = self.worker_id
            lease.status = RaidLifecycleLeaseStatus.CLAIMED.value
            lease.lease_expires_at = now + timedelta(seconds=float(settings.RAID_SETTLEMENT_WORKER_LEASE_SECONDS))
            lease.heartbeat_at = now
            lease.released_at = None
            lease.attempt_count = int(lease.attempt_count or 0) + 1
            acquired = SettlementClaim(str(linkage.id), lease.attempt_count)
        await self.session.commit()
        phase2h_fault_inject("settlement_lease_acquired_drain")
        return acquired

    async def run_once(self) -> RaidRewardSettlement | None:
        claim = await self.claim_pending()
        if claim is None:
            return None
        try:
            # Successful settlement releases the lease in the effects transaction.
            return await RaidRewardSettlementService(self.session, worker_id=self.worker_id).settle(
                claim.id, actor={"role": "worker"}, lease_attempt=claim.attempt_count)
        except Exception:
            # Never commit partial reward work while marking a failed claim.
            await self.session.rollback()
            await self.release_lease(claim.id, attempt_count=claim.attempt_count, failed=True)
            raise

    async def heartbeat(self, linkage_id: str, *, attempt_count: int) -> bool:
        return await self._update_claim(linkage_id, attempt_count, release=False)

    async def release_lease(self, linkage_id: str, *, attempt_count: int, failed: bool = False) -> bool:
        return await self._update_claim(linkage_id, attempt_count, release=True, failed=failed)

    async def _update_claim(self, linkage_id, attempt_count, *, release, failed=False):
        async with self.session.begin_nested() as change:
            lease = await _locked_settlement_lease(self.session, linkage_id)
            now = await _lease_time(self.session)
            if not _owns_settlement_attempt(lease, self.worker_id, attempt_count, now):
                await change.rollback()
                return False
            if release:
                lease.status = RaidLifecycleLeaseStatus.FAILED.value if failed else RaidLifecycleLeaseStatus.RELEASED.value
                lease.released_at = lease.lease_expires_at = now
            else:
                lease.heartbeat_at = now
                lease.lease_expires_at = now + timedelta(seconds=float(settings.RAID_SETTLEMENT_WORKER_LEASE_SECONDS))
        await self.session.commit()
        return True

    async def readiness(self) -> dict[str, Any]:
        issues = raid_configuration_issues()
        enabled = bool(settings.RAID_SETTLEMENT_WORKER_ENABLED)
        revision = None
        if enabled:
            try:
                revision = (await self.session.execute(text("SELECT version_num FROM alembic_version"))).scalar_one_or_none()
                if str(revision) not in {"0034_canonical_raid_contribution_reward", "0048_hero_market_commands", "0049_mvp_raid_single_boss", "0050_raid_sponsorship_context", "0053_recipe_widget_policy", "0054_bounded_arena_scheduling", "0055_fixed_coin_betting", "0056_sponsor_board_bindings", "0057_chat_contacts", "0061_stage1_finality", "0062_dodge_lesson", "0063_hero_hp_recovery"}:
                    issues = [*issues, "alembic revision is not a verified Raid settlement revision"]
            except Exception:
                issues = [*issues, "alembic revision is unavailable"]
        return {"ready": not issues and (not enabled or bool(settings.RAID_SETTLEMENT_ENABLED)), "issues": issues, "revision": revision, "worker_id": self.worker_id, "worker_role": "settlement"}


RaidSettlementWorker = RaidSettlementWorkerService


__all__ = ["RaidSettlementWorkerService", "RaidSettlementWorker"]
