"""Opt-in adapter for the existing tactical room, with caller-owned transactions.

Room readiness is not job execution.  A durable binding protects the existing
room reservation even when the API process or its opt-in policy is restarted.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from uuid import UUID, uuid4, uuid5

from fastapi import HTTPException
from sqlalchemy import and_, case, cast, func, inspect, or_, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.battle_room import BattleRoom, BattleRoomMode, BattleRoomStatus
from app.database.models.hero import Hero
from app.services.battle_execution.contract import ExecutionError, ExecutionPolicy, build_contract, checksum, classify

logger = logging.getLogger(__name__)
PERMANENT_ADMISSION_ERRORS = frozenset({"EXECUTION_CONSENT_REQUIRED", "EXECUTION_SNAPSHOT_REJECTED", "INVALID_EXECUTION_INPUT",
    "UNSUPPORTED_EXECUTION_INPUT", "EXECUTION_INPUT_BUDGET", "EXECUTION_IDEMPOTENCY_CONFLICT",
    "MVP_REWARD_POLICY_REJECTED", "EXECUTION_AUTHORITY_DISABLED"})
# The room keeps its heroes and a later sweep submits it. A policy mismatch ends
# when the battle interrupted under the previous limits gives up its lease.
TEMPORARY_ADMISSION_ERRORS = frozenset({"QUEUE_FULL", "EXECUTION_QUEUE_FULL", "EXECUTION_ADMISSION_FULL",
    "EXECUTION_POLICY_MISMATCH"})


def policy_from_request(request, mode=None) -> ExecutionPolicy:
    policy = getattr(getattr(getattr(request, "app", None), "state", None),
                     "battle_execution_policy", None)
    only_duels = getattr(getattr(getattr(request, "app", None), "state", None),
        "battle_execution_automatic_duels_only", False)
    if only_duels and mode != BattleRoomMode.one_v_one:
        return ExecutionPolicy()
    return policy if isinstance(policy, ExecutionPolicy) else ExecutionPolicy()


def wakeup_after_commit(request):
    """Optional local latency hint; invoke only after actual outer COMMIT."""
    dispatcher = getattr(getattr(getattr(request, "app", None), "state", None),
                         "battle_execution_dispatcher", None)
    if dispatcher is not None:
        dispatcher.wakeup("local_commit")


async def schema_available(session: AsyncSession) -> bool:
    """A legacy deployment need not install the opt-in schema to keep working.

    Cache only within this session.  An enabled command separately requires the
    schema; absence never authorizes a job or allows a failed query fallback.
    """
    if not isinstance(session, AsyncSession):
        return False  # Legacy isolated router doubles are not database adapters.
    key = "battle_execution_room_binding_schema"
    if key not in session.info:
        from app.database.models.combat_execution import ExecutionRoomBinding
        # Inspect the session's actual transactional bind. During an upgrade
        # the caller owns a synchronous Alembic connection, not an AsyncEngine.
        session.info[key] = await session.run_sync(
            lambda db: inspect(db.connection()).has_table(ExecutionRoomBinding.__tablename__)
        )
    return session.info[key]


async def binding_for_room(session: AsyncSession, room_id: int):
    if not await schema_available(session):
        return None
    from app.database.models.combat_execution import ExecutionRoomBinding
    return await session.get(ExecutionRoomBinding, int(room_id), populate_existing=True)


async def lock_room(session: AsyncSession, room_id: int):
    """Every planning writer takes the same lock before checking mutable state."""
    return await session.get(BattleRoom, int(room_id), with_for_update=True,
                             populate_existing=True)


def require_participant(room: BattleRoom, user_id: int) -> None:
    if int(user_id) not in list(room.team_a_ids or []) + list(room.team_b_ids or []):
        raise HTTPException(403, "Not in this room")


async def require_planning_mutable(session: AsyncSession, room: BattleRoom) -> None:
    binding = await binding_for_room(session, room.id)
    if binding is not None and binding.job_id is not None:
        raise HTTPException(409, detail={"code": "EXECUTION_PLANNING_FROZEN",
                                         "message": "This battle's plan is frozen."})
    if binding is not None:
        # Only mutating routes call this helper, under the room lock. Failed
        # authorization/validation rolls back this reset with the whole request.
        binding.admission_error_code = None


async def lock_heroes(session: AsyncSession, hero_ids) -> None:
    ids = sorted(set(int(value) for value in hero_ids))
    if ids:
        await session.execute(select(Hero.id).where(Hero.id.in_(ids))
                              .order_by(Hero.id).with_for_update())


async def bind_room(session: AsyncSession, room: BattleRoom, policy: ExecutionPolicy):
    """Called while holding the existing room lock (or before its first commit)."""
    binding = await binding_for_room(session, room.id)
    if binding is not None:
        if binding.policy_checksum != policy.sha256:
            if binding.job_id is not None or not policy.enabled:
                raise HTTPException(409, detail={"code": "EXECUTION_POLICY_MISMATCH"})
            # Nothing is frozen yet: a room opened before a restart with new
            # limits simply continues under the current ones.
            binding.policy_checksum = policy.sha256
            await session.flush()
        return binding
    if not policy.enabled:
        raise HTTPException(503, detail={"code": "EXECUTION_DISABLED"})
    if not await schema_available(session):
        raise HTTPException(503, detail={"code": "EXECUTION_SCHEMA_UNAVAILABLE"})
    from app.database.models.combat_execution import ExecutionRoomBinding
    binding = ExecutionRoomBinding(room_id=int(room.id), epoch=str(uuid4()),
                                   policy_checksum=policy.sha256, job_id=None)
    session.add(binding)
    await session.flush()
    return binding


def utc_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def full_and_ready(room: BattleRoom) -> bool:
    from app.domain.tactical_governance import team_all_members_ready
    capacity = 5 if room.mode == BattleRoomMode.five_v_five else 1
    return (len(room.team_a_hero_ids or []) == capacity
            and len(room.team_b_hero_ids or []) == capacity
            and team_all_members_ready(list(room.team_a_ids or []), list(room.ready_a or []))
            and team_all_members_ready(list(room.team_b_ids or []), list(room.ready_b or [])))


async def room_execution(session: AsyncSession, room: BattleRoom, user_id: int):
    """Read a committed job projection without taking a job lock under a room lock."""
    require_participant(room, user_id)
    binding = await binding_for_room(session, room.id)
    if binding is None or binding.job_id is None:
        return None
    from app.services.battle_execution.store import ExecutionStore
    return await ExecutionStore(session, ExecutionPolicy()).status(binding.job_id, user_id=user_id)


async def room_admission_error(session: AsyncSession, room: BattleRoom, user_id: int):
    require_participant(room, user_id)
    binding = await binding_for_room(session, room.id)
    return binding.admission_error_code if binding is not None else None


async def submit_locked_room(session: AsyncSession, room: BattleRoom, policy: ExecutionPolicy):
    """Freeze the original PvP snapshot once, atomically with its durable job.

    The caller holds the room lock and owns COMMIT.  All gameplay preparation is
    delegated to the existing snapshot builder; execution metadata never changes
    the seed, capabilities, orders, resources, arena, or default tick bound.
    """
    from app.core.config import settings
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
    from app.services.battle_execution.store import ExecutionStore
    binding = await bind_room(session, room, policy)
    if binding.job_id is not None:
        return binding.job_id
    if room.status != BattleRoomStatus.planning or not full_and_ready(room):
        raise ExecutionError("EXECUTION_ROOM_NOT_READY", "The existing room is not fully ready.")
    from app.services.room_consent import arena_authorized
    if not await arena_authorized(session, room):
        raise ExecutionError("EXECUTION_CONSENT_REQUIRED", "Refresh and reconfirm this lineup before starting.")
    if room.mode == BattleRoomMode.one_v_one:
        from app.services.combat_v2.authority_mode import resolve_combat_v2_authority_decision, CombatV2AuthorityMode
        decision = resolve_combat_v2_authority_decision(room_id=room.id)
        if decision.effective_mode != CombatV2AuthorityMode.FULL_AUTHORITY:
            raise ExecutionError("EXECUTION_AUTHORITY_DISABLED",
                "Automatic duels require the existing full-authority policy and room authorization.")
    binding.admission_error_code = None
    hero_ids = list(room.team_a_hero_ids or []) + list(room.team_b_hero_ids or [])
    await lock_heroes(session, hero_ids)
    await session.flush()
    from app.services.combat_v2.snapshot_builder import CombatSnapshotBuildError
    from app.services.combat_v2.perk_modifiers import PerkModifierNumericError
    from pydantic import ValidationError
    from app.services.physical_loadout import capture_sources
    from app.services.item_ownership import ItemOwnershipError
    try:
        sources = await capture_sources(session, hero_ids)
        builder = CombatSnapshotBuilder(session)
        initial = await builder.build_room_battle_snapshot(room.id)
        from app.services.combat_v2.profile_binding import pin, PVP_LEGACY
        await pin(session, sources, builder.profile_heroes, initial.participants,
                  initial.mode, PVP_LEGACY, binding=initial.battle_uuid)
        manifest = CombatV2RoomBridge(session)._build_prepared_manifest(initial)
    except ItemOwnershipError as exc:
        raise ExecutionError("EXECUTION_SNAPSHOT_REJECTED", exc.code) from exc
    except (CombatSnapshotBuildError, PerkModifierNumericError, ValidationError) as exc:
        raise ExecutionError("EXECUTION_SNAPSHOT_REJECTED", str(exc)) from exc
    from app.services.pvp_material_reward import capture_reward_commitment
    reward_commitment = await capture_reward_commitment(session, room, initial)
    learning = None
    if room.mode == BattleRoomMode.one_v_one and settings.ARENA_LEARNED_DODGE_ENABLED:
        from app.services.hero_training import duel_inputs
        learning = await duel_inputs(session, sources)
    from app.services.arena_policy import bind
    payload = await asyncio.to_thread(build_contract, initial, manifest,
                             enable_decision_trace=bool(settings.COMBAT_V2_DECISION_TRACE),
                             arena_policy=bind(initial, initial.mode),
                             duel_learning=learning,
                             reward_commitment=reward_commitment,
                             physical_sources=sources,
                             reservation={"room_id": int(room.id), "epoch": binding.epoch,
                                          "hero_ids": [int(value) for value in hero_ids]})
    job_id = str(uuid5(UUID(binding.epoch), "battle-execution"))
    await ExecutionStore(session, policy).create(
        payload, checksum(payload), job_id=job_id, room_id=room.id,
        room_epoch=binding.epoch, cost_class=classify(payload),
    )
    room.status = BattleRoomStatus.simulating
    room.started_at = utc_naive()
    await session.flush()
    return job_id


async def admit_automatic_duel(db: AsyncSession, room: BattleRoom, policy: ExecutionPolicy) -> bool:
    """Caller owns locks and COMMIT; duels never wait for tactical readiness.

    Internal planning remains compatible with existing workers. A saturated
    durable admission retains commitments for the dispatcher's bounded sweep.
    """
    if room.mode != BattleRoomMode.one_v_one:
        return False
    room.planning_ends_at = None
    room.ready_a = list(room.team_a_ids or []) if room.team_a_hero_ids else []
    room.ready_b = list(room.team_b_ids or []) if room.team_b_hero_ids else []
    if not (len(room.team_a_hero_ids or []) == len(room.team_b_hero_ids or []) == 1):
        return False
    if not room.team_a_ids or not room.team_b_ids:
        return False
    room.status = BattleRoomStatus.planning
    binding = await binding_for_room(db, room.id)
    if policy.enabled or binding is not None:
        await bind_room(db, room, policy)
        try:
            async with db.begin_nested():
                await submit_locked_room(db, room, policy)
        except ExecutionError as exc:
            if exc.code not in TEMPORARY_ADMISSION_ERRORS:
                raise HTTPException(409, detail={"code": exc.code, "message": exc.detail}) from exc
            await db.refresh(room)
            binding = await binding_for_room(db,room.id)
            binding.admission_error_code = "EXECUTION_QUEUE_FULL"
        return False
    return True


async def mark_ready_locked(session: AsyncSession, room: BattleRoom, user_id: int,
                            policy: ExecutionPolicy):
    """Idempotent opt-in readiness. No network emission or commit is hidden here."""
    require_participant(room, user_id)
    binding = await binding_for_room(session, room.id)
    if binding is not None and binding.job_id is not None:
        return await room_execution(session, room, user_id)
    if binding is not None:
        binding.admission_error_code = None  # Explicit Ready may retry admission.
    await bind_room(session, room, policy)
    if room.status != BattleRoomStatus.planning:
        raise HTTPException(400, "Room not in planning phase")
    if not policy.enabled:
        raise HTTPException(503, detail={"code": "EXECUTION_DISABLED"})
    capacity = 5 if room.mode == BattleRoomMode.five_v_five else 1
    side = "a" if user_id in (room.team_a_ids or []) else "b"
    if len(getattr(room, f"team_{side}_hero_ids") or []) != capacity:
        raise HTTPException(400, f"Assign {capacity} hero(es) before ready.")
    if user_id not in (getattr(room, f"ready_{side}") or []):
        raise ExecutionError("EXECUTION_CONSENT_REQUIRED", "No current readiness vote.")
    if full_and_ready(room):
        await submit_locked_room(session, room, policy)
    return await room_execution(session, room, user_id)


async def sweep_due_planning(session: AsyncSession, policy: ExecutionPolicy, *, limit: int = 32):
    """Recover readiness/deadlines from durable rooms; caller commits before WS.

    Existing policy is retained: a deadline with missing readiness cancels the
    planning room, never fabricates a fight. Saturation leaves a ready room ready
    for a later bounded sweep and does not create a defeat or release its heroes.
    """
    if not policy.enabled or not await schema_available(session):
        return []
    from app.database.models.combat_execution import ExecutionRoomBinding
    from app.services.tactical_room_cleanup import cleanup_room_terminal_state
    now = utc_naive()
    expected_roster = case((BattleRoom.mode == BattleRoomMode.five_v_five, 5), else_=1)
    # Eligibility is computed before LIMIT: idle rooms cannot hide due/ready
    # rooms behind the first batch. JSONB containment preserves set readiness;
    # authoritative Python checks still run again under the selected room lock.
    all_ready = and_(
        func.jsonb_array_length(cast(BattleRoom.team_a_ids, JSONB)) > 0,
        func.jsonb_array_length(cast(BattleRoom.team_b_ids, JSONB)) > 0,
        cast(BattleRoom.ready_a, JSONB).op("@>")(cast(BattleRoom.team_a_ids, JSONB)),
        cast(BattleRoom.ready_b, JSONB).op("@>")(cast(BattleRoom.team_b_ids, JSONB)),
        func.jsonb_array_length(cast(BattleRoom.team_a_hero_ids, JSONB)) == expected_roster,
        func.jsonb_array_length(cast(BattleRoom.team_b_hero_ids, JSONB)) == expected_roster,
    )
    unbound_duels = (await session.scalars(select(BattleRoom).outerjoin(
        ExecutionRoomBinding, ExecutionRoomBinding.room_id == BattleRoom.id).where(
        ExecutionRoomBinding.room_id.is_(None), BattleRoom.mode == BattleRoomMode.one_v_one,
        BattleRoom.status.in_([BattleRoomStatus.waiting, BattleRoomStatus.planning]),
        func.jsonb_array_length(cast(BattleRoom.team_a_hero_ids, JSONB)) == 1,
        func.jsonb_array_length(cast(BattleRoom.team_b_hero_ids, JSONB)) == 1,
        func.jsonb_array_length(cast(BattleRoom.team_a_ids, JSONB)) > 0,
        func.jsonb_array_length(cast(BattleRoom.team_b_ids, JSONB)) > 0
    ).order_by(BattleRoom.id).limit(limit).with_for_update(of=BattleRoom, skip_locked=True))).all()
    for room in unbound_duels:
        room.status = BattleRoomStatus.planning
        room.planning_ends_at = None
        room.ready_a, room.ready_b = list(room.team_a_ids), list(room.team_b_ids)
        await bind_room(session, room, policy)
    await session.flush()
    rooms = (await session.execute(
        select(BattleRoom).join(ExecutionRoomBinding, ExecutionRoomBinding.room_id == BattleRoom.id)
        .where(BattleRoom.status == BattleRoomStatus.planning,
               ExecutionRoomBinding.job_id.is_(None),
               or_(ExecutionRoomBinding.admission_error_code.is_(None),
                   ExecutionRoomBinding.admission_error_code.in_(("EXECUTION_AUTHORITY_DISABLED","EXECUTION_QUEUE_FULL"))),
               or_(BattleRoom.planning_ends_at <= now, all_ready))
        .order_by(BattleRoom.id).limit(limit)
        .with_for_update(of=BattleRoom, skip_locked=True)
    )).scalars().all()
    notifications = []
    for room in rooms:
        room_id = room.id  # Savepoint rollback may expire ORM attributes.
        try:
            async with session.begin_nested():
                if full_and_ready(room):
                    await submit_locked_room(session, room, policy)
                elif room.mode != BattleRoomMode.one_v_one and room.planning_ends_at is not None and room.planning_ends_at <= utc_naive():
                    await cleanup_room_terminal_state(session, room,
                        final_status=BattleRoomStatus.cancelled, reason="planning_timeout_not_ready")
                    notifications.append({"event": "room_cancelled", "room_id": room.id})
        except ExecutionError as exc:
            if exc.code in PERMANENT_ADMISSION_ERRORS:
                binding = await binding_for_room(session, room_id)
                if binding is None or binding.job_id is not None:
                    raise
                previous_error = binding.admission_error_code
                binding.admission_error_code = exc.code
                await session.flush()
                if previous_error != exc.code:
                    logger.warning("execution.planning_admission_blocked room_id=%s code=%s", room_id, exc.code)
                    notifications.append({"event": "battle_execution_admission_blocked", "room_id": room_id,
                                          "execution_admission_error": exc.code})
            elif exc.code in TEMPORARY_ADMISSION_ERRORS:
                binding = await binding_for_room(session,room_id)
                binding.admission_error_code = "EXECUTION_QUEUE_FULL"
            else:
                raise
    return notifications


async def publish_execution_status(envelope: dict):
    """Outbox transport callback. Dispatcher invokes only after a DB commit."""
    from .diagnostics import report_terminal_status
    report_terminal_status(envelope)
    from app.services.tactical_room_realtime import broadcast_room
    await broadcast_room(envelope["room_id"], {
        "event": "battle_execution_status", "room_id": envelope["room_id"],
        "execution": envelope,
    })


async def publish_planning_notifications(notifications: list):
    from app.services.tactical_room_realtime import broadcast_room
    for notification in notifications:
        await broadcast_room(notification["room_id"], notification)


async def project_terminal_room(session, job, battle, result=None):
    """Result projection and optional committed DEV material receipt, atomically.

    The existing CombatV2Battle/replay remains authoritative.  This projection
    exists for the existing room result route and must share its final commit.
    A technical cancellation has no combat winner, including before a replay was
    committed. Never call the old reward-bearing room finalizer here.
    """
    from app.database.models.battle_room import BattleResult
    technical = job.state == "TECHNICAL_CANCELLED"
    winner = None if technical else battle.winner_team
    battle_log = []
    recap = None
    if result is not None and not technical:
        from app.schemas.combat_v2_replay import InitialBattleState
        from app.services.combat_v2.result_projection import project_completed_battle_result
        from app.domain.tactical_recap import build_tactical_recap
        projected = project_completed_battle_result(
            initial_state=InitialBattleState.model_validate(job.payload["initial_state"]),
            completed_result=result, hero_names=None, hero_team=None,
            team_directives=None, planning_governance=None,
        )
        battle_log = projected.battle_log
        recap = build_tactical_recap(
            battle_log=battle_log, winner_team=winner, rounds_played=projected.rounds_done,
            team_directive_a=projected.team_directive_a, team_directive_b=projected.team_directive_b,
            hero_names=projected.hero_names, hero_team=projected.hero_team,
            tactical_markers=projected.tactical_markers, planning_governance=projected.planning_governance,
        )
    if technical:
        recap = {"execution_outcome": "technical_cancelled", "error_code": job.last_error,
                 "battle_uuid": job.battle_uuid, "winner_team": None}
    existing = await session.scalar(select(BattleResult).where(BattleResult.room_id == job.room_id))
    values = {"winner_team": winner, "battle_log": battle_log, "tactical_recap": recap}
    if existing is not None:
        if any(getattr(existing, key) != value for key, value in values.items()):
            raise ExecutionError("EXECUTION_ROOM_RESULT_CONFLICT")
        if job.payload.get("reward_commitment") is not None:
            from app.services.pvp_material_reward import validate_saved_receipts
            validate_saved_receipts(job.payload["reward_commitment"], existing.rewards)
        elif job.payload["initial_state"]["mode"] != "five_v_five" and existing.rewards != {}:
            raise ExecutionError("EXECUTION_ROOM_RESULT_CONFLICT")
        return existing
    # Close the complete financial lock set before any award. Participants of
    # one match may be spectators betting on another; locking both groups in
    # sorted account order prevents opposite-order publication deadlocks.
    from app.database.models.fixed_betting import FixedBetOffer, FixedBetTicket
    from app.database.models.user import User
    offers = (await session.scalars(select(FixedBetOffer).where(FixedBetOffer.job_id==job.job_id)
        .order_by(FixedBetOffer.id).with_for_update())).all()
    bettors = set(await session.scalars(select(FixedBetTicket.account_id).where(
        FixedBetTicket.offer_id.in_([offer.id for offer in offers]),FixedBetTicket.state=="RESERVED")))
    initial=job.payload["initial_state"]
    recipients=set(initial.get("team_a_user_ids",[])) | set(initial.get("team_b_user_ids",[])) | bettors
    await session.scalars(select(User).where(User.id.in_(sorted(recipients))).order_by(User.id)
        .with_for_update().execution_options(populate_existing=True))
    if not technical and initial["mode"]=="five_v_five" and job.payload.get("reward_commitment") is None:
        from app.services.reward_distributor import RewardDistributor
        rewards=await RewardDistributor(session).distribute_pvp(winner_team=winner or "draw",
            team_a_ids=initial["team_a_user_ids"],team_b_ids=initial["team_b_user_ids"],
            commit=False, result_key=f"room:{job.room_id}")
        values["rewards"]={str(key):value for key,value in rewards.items()}
        from app.services.hero_pair_trust import apply_trust_in_transaction
        await apply_trust_in_transaction(session,
            [p["hero_id"] for p in initial["participants"] if p["team_id"]=="a"],
            [p["hero_id"] for p in initial["participants"] if p["team_id"]=="b"],projected.rounds_done)
    else:
        from app.services.pvp_material_reward import settle_reward_receipts
        values["rewards"] = await settle_reward_receipts(session, job, battle, result)
    projection = BattleResult(room_id=job.room_id, **values)
    session.add(projection)
    await session.flush()
    room = await session.get(BattleRoom, job.room_id)
    from app.services.notification import NotificationService
    await NotificationService.record_battle_result(session, room, projection, technical=technical)
    return projection
