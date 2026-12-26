"""Internal/admin operational endpoints for Combat V2 maintenance."""

from __future__ import annotations

import logging
from functools import partial
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user
from app.database.models.battle_room import BattleRoom, BattleRoomStatus, BattleResult
from app.database.session import get_session
from app.services.combat_v2.reconciliation import (
    CombatV2ReconciliationError,
    CombatV2ReconciliationService,
    CombatV2RoomReconciliationResult,
)


logger = logging.getLogger(__name__)
_require_admin = partial(get_current_user, required_role="admin")

router = APIRouter(prefix="/internal/combat-v2/reconciliation", tags=["internal-combat-v2"])

OperationAction = Literal["inspect", "reconcile"]
OperationOutcome = Literal["repaired", "noop", "not_recoverable", "error"]


class CombatV2ReconciliationOperationOut(BaseModel):
    room_id: int
    action: OperationAction
    dry_run: bool = False
    outcome: OperationOutcome
    recoverable: bool
    reason: str
    battle_uuid: str | None = None
    winner_team: str | None = None
    total_ticks: int | None = None
    total_events: int | None = None
    error_type: str | None = None
    message: str | None = None


@router.get(
    "/rooms/{room_id}",
    response_model=CombatV2ReconciliationOperationOut,
    include_in_schema=False,
)
async def inspect_room_reconciliation(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    _admin=Depends(_require_admin),
) -> CombatV2ReconciliationOperationOut:
    del _admin
    return await _inspect_room(db=db, room_id=room_id, action="inspect", dry_run=False)


@router.post(
    "/rooms/{room_id}/reconcile",
    response_model=CombatV2ReconciliationOperationOut,
    include_in_schema=False,
)
async def reconcile_room_from_completed_combat_v2(
    room_id: int,
    dry_run: bool = Query(default=False),
    db: AsyncSession = Depends(get_session),
    _admin=Depends(_require_admin),
) -> CombatV2ReconciliationOperationOut:
    del _admin
    if dry_run:
        return await _inspect_room(db=db, room_id=room_id, action="reconcile", dry_run=True)

    try:
        result = await CombatV2ReconciliationService(db).reconcile_room_from_completed_combat_v2(room_id)
    except CombatV2ReconciliationError as exc:
        await _rollback_if_needed(db)
        logger.warning(
            "combat_v2.reconciliation_trigger_error room_id=%s action=%s error_type=%s message=%s",
            room_id,
            "reconcile",
            type(exc).__name__,
            str(exc),
        )
        return CombatV2ReconciliationOperationOut(
            room_id=room_id,
            action="reconcile",
            dry_run=False,
            outcome="error",
            recoverable=False,
            reason="reconciliation_error",
            error_type=type(exc).__name__,
            message=str(exc),
        )
    except Exception as exc:
        await _rollback_if_needed(db)
        logger.exception("combat_v2.reconciliation_trigger_unhandled room_id=%s action=%s", room_id, "reconcile")
        return CombatV2ReconciliationOperationOut(
            room_id=room_id,
            action="reconcile",
            dry_run=False,
            outcome="error",
            recoverable=False,
            reason="unexpected_error",
            error_type=type(exc).__name__,
            message=str(exc),
        )

    return _map_service_result(result, action="reconcile", dry_run=False)


async def _inspect_room(
    *,
    db: AsyncSession,
    room_id: int,
    action: OperationAction,
    dry_run: bool,
) -> CombatV2ReconciliationOperationOut:
    room = await db.get(BattleRoom, room_id)
    if room is None:
        return CombatV2ReconciliationOperationOut(
            room_id=room_id,
            action=action,
            dry_run=dry_run,
            outcome="error",
            recoverable=False,
            reason="room_not_found",
            error_type="CombatV2ReconciliationError",
            message=f"Battle room {room_id} is missing.",
        )

    existing_result = await _get_battle_result(db, room_id)
    if room.status == BattleRoomStatus.completed and existing_result is not None:
        return CombatV2ReconciliationOperationOut(
            room_id=room_id,
            action=action,
            dry_run=dry_run,
            outcome="noop",
            recoverable=False,
            reason="already_completed",
        )

    if existing_result is not None:
        return CombatV2ReconciliationOperationOut(
            room_id=room_id,
            action=action,
            dry_run=dry_run,
            outcome="noop",
            recoverable=False,
            reason="battle_result_exists",
        )

    if room.status != BattleRoomStatus.simulating:
        return CombatV2ReconciliationOperationOut(
            room_id=room_id,
            action=action,
            dry_run=dry_run,
            outcome="not_recoverable",
            recoverable=False,
            reason=f"room_not_simulating:{room.status.value}",
        )

    service = CombatV2ReconciliationService(db)
    package = None
    try:
        completed_battle = await service._load_completed_battle(room_id)
        if completed_battle is None:
            return CombatV2ReconciliationOperationOut(
                room_id=room_id,
                action=action,
                dry_run=dry_run,
                outcome="not_recoverable",
                recoverable=False,
                reason="completed_combat_v2_missing",
            )

        package = await service._load_completed_package(room_id=room_id, battle=completed_battle)
        return CombatV2ReconciliationOperationOut(
            room_id=room_id,
            action=action,
            dry_run=dry_run,
            outcome="noop",
            recoverable=True,
            reason="recoverable_from_completed_combat_v2",
            battle_uuid=package.initial_state.battle_uuid,
            winner_team=str(package.simulation_result.winner_team),
            total_ticks=int(package.simulation_result.total_ticks),
            total_events=int(package.simulation_result.total_events),
        )
    except CombatV2ReconciliationError as exc:
        logger.warning(
            "combat_v2.reconciliation_trigger_error room_id=%s action=%s error_type=%s message=%s",
            room_id,
            action,
            type(exc).__name__,
            str(exc),
        )
        return CombatV2ReconciliationOperationOut(
            room_id=room_id,
            action=action,
            dry_run=dry_run,
            outcome="error",
            recoverable=False,
            reason="reconciliation_error",
            battle_uuid=package.initial_state.battle_uuid if package is not None else None,
            error_type=type(exc).__name__,
            message=str(exc),
        )
    except Exception as exc:
        logger.exception("combat_v2.reconciliation_trigger_unhandled room_id=%s action=%s", room_id, action)
        return CombatV2ReconciliationOperationOut(
            room_id=room_id,
            action=action,
            dry_run=dry_run,
            outcome="error",
            recoverable=False,
            reason="unexpected_error",
            battle_uuid=package.initial_state.battle_uuid if package is not None else None,
            error_type=type(exc).__name__,
            message=str(exc),
        )
    finally:
        await service._end_read_phase()


def _map_service_result(
    result: CombatV2RoomReconciliationResult,
    *,
    action: OperationAction,
    dry_run: bool,
) -> CombatV2ReconciliationOperationOut:
    if result.status == "reconciled":
        outcome: OperationOutcome = "repaired"
    elif result.status == "noop":
        outcome = "noop"
    else:
        outcome = "not_recoverable"

    return CombatV2ReconciliationOperationOut(
        room_id=result.room_id,
        action=action,
        dry_run=dry_run,
        outcome=outcome,
        recoverable=False,
        reason=result.reason,
        battle_uuid=result.battle_uuid,
        winner_team=result.winner_team,
        total_ticks=result.total_ticks,
        total_events=result.total_events,
    )


async def _get_battle_result(db: AsyncSession, room_id: int) -> BattleResult | None:
    return (
        await db.execute(select(BattleResult).where(BattleResult.room_id == room_id))
    ).scalars().first()


async def _rollback_if_needed(db: AsyncSession) -> None:
    if db.in_transaction():
        await db.rollback()
