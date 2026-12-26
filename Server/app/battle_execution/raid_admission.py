"""Canonical Raid adapter into the same fenced queue used by PvP.

Only simulation/persistence moves here. Raid's bridge still owns its outcome,
reservations and reward settlement. There is no synchronous CPU fallback.
"""
import asyncio
from dataclasses import fields
from uuid import NAMESPACE_URL, uuid5
from sqlalchemy import select, cast
from sqlalchemy.dialects.postgresql import JSONB
from app.core.config import settings
from app.database.models.combat_execution import CombatExecutionBudget, CombatExecutionJob
from app.services.battle_execution.contract import ExecutionPolicy, build_contract, checksum
from app.services.battle_execution.store import ExecutionStore


async def enqueue_raid(session, linkage, initial):
    existing = await session.scalar(select(CombatExecutionJob).where(
        CombatExecutionJob.battle_uuid == initial.battle_uuid).execution_options(populate_existing=True))
    if existing is not None:
        return existing
    budget = await session.get(CombatExecutionBudget, 1)
    if budget and budget.policy_json:
        keys = {field.name for field in fields(ExecutionPolicy)}
        policy = ExecutionPolicy(**{key: value for key, value in budget.policy_json.items() if key in keys})
    else:
        policy = ExecutionPolicy(enabled=True, max_running=settings.BATTLE_EXECUTION_MAX_RUNNING,
            max_heavy=settings.BATTLE_EXECUTION_MAX_HEAVY,
            max_queued=settings.AUTOMATIC_DUEL_MAX_QUEUED,
            lease_seconds=settings.BATTLE_EXECUTION_LEASE_SECONDS, heartbeat_seconds=5,
            prefix_interval_ticks=settings.BATTLE_EXECUTION_PREFIX_INTERVAL_TICKS,
            max_runtime_seconds=settings.BATTLE_EXECUTION_MAX_RUNTIME_SECONDS)
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    from app.database.models.raid_canonical import RaidRoomLockSnapshot
    from app.services.battle_execution.contract import ExecutionError
    sources = await session.scalar(select(RaidRoomLockSnapshot.physical_sources)
                                   .where(RaidRoomLockSnapshot.room_id == linkage.room_id))
    if not sources:
        raise ExecutionError("EXECUTION_RESERVATION_MISMATCH", "Missing frozen Raid sources")
    manifest = CombatV2RoomBridge(session)._build_prepared_manifest(initial)
    payload = await asyncio.to_thread(build_contract, initial, manifest,
        physical_sources=sources,
        enable_decision_trace=bool(settings.COMBAT_V2_DECISION_TRACE))
    return await ExecutionStore(session, policy).create(payload, checksum(payload),
        job_id=str(uuid5(NAMESPACE_URL, "raid-execution:" + linkage.id)))


async def completed_raid_linkage(session):
    from app.database.models.raid_canonical import RaidCombatLinkage
    query = (select(RaidCombatLinkage).join(CombatExecutionJob,
        CombatExecutionJob.battle_uuid == RaidCombatLinkage.combat_battle_uuid).where(
        RaidCombatLinkage.status == "IN_PROGRESS",
        CombatExecutionJob.state.in_(("COMPLETED", "TECHNICAL_CANCELLED")))
        .order_by(CombatExecutionJob.finished_at, RaidCombatLinkage.id).limit(1)
        .with_for_update(of=RaidCombatLinkage, skip_locked=True))
    from app.core import mvp_raid_profile as local_raid
    if local_raid.selected():
        await local_raid.require_owned(session)
        from app.database.models.raid_canonical import RaidRoomLockSnapshot
        query = query.join(RaidRoomLockSnapshot, RaidRoomLockSnapshot.room_id == RaidCombatLinkage.room_id).where(
            cast(RaidRoomLockSnapshot.snapshot_json, JSONB)["local_profile"] == local_raid.marker())
    return await session.scalar(query)
