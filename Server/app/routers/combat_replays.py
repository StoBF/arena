"""Read-only Combat V2 replay endpoints for tactical room replay debugging."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user_info
from app.database.models.battle_room import BattleRoom
from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleCheckpoint,
    CombatV2BattleEvent,
)
from app.database.session import get_session
from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import ReplayCheckpoint


logger = logging.getLogger(__name__)

router = APIRouter(prefix="/combat-replays", tags=["Combat Replays"])


def _is_room_participant_or_admin(room: BattleRoom, user: dict[str, object]) -> bool:
    if str(user.get("role", "")).lower() == "admin":
        return True
    user_id = int(user.get("user_id", 0) or 0)
    participants = [int(value) for value in list(room.team_a_ids or []) + list(room.team_b_ids or [])]
    return user_id in participants


async def _load_battle_and_authorize(
    db: AsyncSession,
    *,
    battle_uuid: str,
    user: dict[str, object],
) -> CombatV2Battle:
    battle = (
        await db.execute(
            select(CombatV2Battle).where(CombatV2Battle.battle_uuid == battle_uuid)
        )
    ).scalars().first()
    if battle is None:
        raise HTTPException(404, "Combat replay battle not found")

    if str(user.get("role", "")).lower() == "admin":
        return battle

    room_id = int(battle.room_id or 0)
    if room_id <= 0:
        raise HTTPException(403, "Replay access is restricted to room participants")

    room = await db.get(BattleRoom, room_id)
    if room is None:
        raise HTTPException(404, "Battle room not found")
    if not _is_room_participant_or_admin(room, user):
        raise HTTPException(403, "Not allowed to access this replay")
    return battle


def _serialize_event(battle_uuid: str, row: CombatV2BattleEvent) -> dict[str, object]:
    try:
        event_type = CombatV2EventType(str(row.event_type))
    except ValueError as exc:
        logger.exception(
            "combat_v2.replay_api_invalid_event_type battle_uuid=%s event_type=%s",
            battle_uuid,
            row.event_type,
        )
        raise HTTPException(500, "Persisted replay event stream is invalid") from exc

    event = BattleEvent(
        battle_uuid=battle_uuid,
        seq=int(row.seq),
        tick=int(row.tick),
        time_ms=int(row.time_ms or 0),
        phase=str(row.phase),
        event_type=event_type,
        actor_combatant_id=row.actor_combatant_id,
        target_ids=[str(value) for value in list(row.target_ids_json or [])],
        position_x_cm=row.position_x_cm,
        position_z_cm=row.position_z_cm,
        facing_deg=row.facing_deg,
        importance=int(row.importance or 0),
        cinematic_tags=[str(value) for value in list(row.cinematic_tags_json or [])],
        presentation_hints=dict(row.presentation_hints_json or {}),
        payload=dict(row.payload_json or {}),
    )
    return event.model_dump(mode="json")


def _serialize_checkpoint(battle_uuid: str, row: CombatV2BattleCheckpoint) -> dict[str, object]:
    checkpoint = ReplayCheckpoint(
        battle_uuid=battle_uuid,
        tick=int(row.tick),
        seq_after=int(row.seq_after or 0),
        combatant_states=[dict(item) for item in list(row.combatant_states_json or [])],
        arena_state=dict(row.arena_state_json or {}),
        metadata=dict(row.metadata_json or {}),
    )
    return checkpoint.model_dump(mode="json")


@router.get(
    "/{battle_uuid}/events",
    summary="Get authoritative Combat V2 replay events",
)
async def get_replay_events(
    battle_uuid: str,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    battle = await _load_battle_and_authorize(
        db,
        battle_uuid=battle_uuid,
        user=user,
    )
    event_rows = list(
        (
            await db.execute(
                select(CombatV2BattleEvent)
                .where(CombatV2BattleEvent.battle_id == battle.id)
                .order_by(CombatV2BattleEvent.seq)
            )
        ).scalars().all()
    )
    events = [_serialize_event(str(battle.battle_uuid), row) for row in event_rows]
    return {
        "battle_uuid": str(battle.battle_uuid),
        "room_id": int(battle.room_id) if battle.room_id is not None else None,
        "events": events,
        "event_count": len(events),
    }


@router.get(
    "/{battle_uuid}/checkpoints",
    summary="Get deterministic Combat V2 replay checkpoints",
)
async def get_replay_checkpoints(
    battle_uuid: str,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    battle = await _load_battle_and_authorize(
        db,
        battle_uuid=battle_uuid,
        user=user,
    )
    checkpoint_rows = list(
        (
            await db.execute(
                select(CombatV2BattleCheckpoint)
                .where(CombatV2BattleCheckpoint.battle_id == battle.id)
                .order_by(CombatV2BattleCheckpoint.tick, CombatV2BattleCheckpoint.seq_after)
            )
        ).scalars().all()
    )
    checkpoints = [_serialize_checkpoint(str(battle.battle_uuid), row) for row in checkpoint_rows]
    return {
        "battle_uuid": str(battle.battle_uuid),
        "room_id": int(battle.room_id) if battle.room_id is not None else None,
        "checkpoints": checkpoints,
        "checkpoint_count": len(checkpoints),
    }
