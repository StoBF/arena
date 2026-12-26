"""Read-only Combat V2 replay endpoints for tactical room replay debugging."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user_info
from app.database.models.battle_room import BattleRoom
from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleCheckpoint,
    CombatV2BattleEvent,
    CombatV2ReplayManifest,
)
from app.database.session import get_session
from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import (
    ReplayCheckpoint,
    ReplayCheckpointsResponse,
    ReplayEventsResponse,
)
from app.services.combat_v2.replay_versioning import (
    CompatibilityDecision,
    ReplayCompatibilityCode,
    evaluate_manifest_compatibility,
    evaluate_persisted_compatibility,
)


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
        payload = dict(row.payload_json or {})
        # Match the client gate: gameplay/telemetry payload keys cannot
        # override protocol criticality carried by the event envelope.
        if int(row.importance or 0) < 50:
            logger.warning(
                "combat_v2.replay_api_unknown_noncritical_event battle_uuid=%s event_type=%s",
                battle_uuid,
                row.event_type,
            )
            return {
                "schema_version": int(getattr(row, "event_schema_version", 1) or 1),
                "battle_uuid": battle_uuid,
                "seq": int(row.seq),
                "tick": int(row.tick),
                "time_ms": int(row.time_ms or 0),
                "phase": str(row.phase),
                "event_type": str(row.event_type),
                "actor_combatant_id": row.actor_combatant_id,
                "target_ids": [str(value) for value in list(row.target_ids_json or [])],
                "importance": int(row.importance or 0),
                "payload": payload,
                "presentation_hints": dict(row.presentation_hints_json or {}),
            }
        logger.error(
            "combat_v2.replay_api_invalid_event_type battle_uuid=%s event_type=%s",
            battle_uuid,
            row.event_type,
        )
        raise HTTPException(
            500,
            detail={
                "code": ReplayCompatibilityCode.UNKNOWN_CRITICAL_EVENT.value,
                "message": "Persisted replay event stream contains an unknown critical event.",
            },
        ) from exc

    event = BattleEvent(
        schema_version=int(getattr(row, "event_schema_version", 1) or 1),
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
        schema_version=int(getattr(row, "checkpoint_schema_version", 1) or 1),
        checkpoint_schema_version=int(getattr(row, "checkpoint_schema_version", 1) or 1),
        battle_uuid=battle_uuid,
        tick=int(row.tick),
        seq_after=int(row.seq_after or 0),
        combatant_states=[dict(item) for item in list(row.combatant_states_json or [])],
        arena_state=dict(row.arena_state_json or {}),
        metadata=dict(row.metadata_json or {}),
    )
    return checkpoint.model_dump(mode="json")


def _battle_compatibility(battle: CombatV2Battle) -> CompatibilityDecision:
    """Evaluate persisted columns without inferring missing values as current."""

    return evaluate_manifest_compatibility(
        {
            "replay_schema_version": getattr(battle, "replay_schema_version", None),
            "event_schema_version": getattr(battle, "event_schema_version", None),
            "checkpoint_schema_version": getattr(battle, "checkpoint_schema_version", None),
            "arena_schema_version": getattr(battle, "arena_schema_version", None),
            "engine_version": getattr(battle, "engine_version", None),
        },
        allow_legacy=True,
    )


def _require_compatible_battle(battle: CombatV2Battle) -> CompatibilityDecision:
    decision = _battle_compatibility(battle)
    if not decision.ok:
        raise HTTPException(status_code=409, detail=decision.as_dict())
    return decision


def _traversal_event_marker_query(battle_id):
    """Check markers in the DB without fetching every replay payload."""
    return select(exists().where(
        CombatV2BattleEvent.battle_id == battle_id,
        or_(CombatV2BattleEvent.event_type.like(r"TRAVERSAL\_%", escape="\\"),
            CombatV2BattleEvent.payload_json["traversal_id"].as_string().is_not(None),
            CombatV2BattleEvent.payload_json["terminal_airborne"].as_string().is_not(None))))


async def _require_replay_contract(db, battle):
    if battle.replay_schema_version != 3:
        compatibility = _require_compatible_battle(battle)
        # v1/v2 historically have no capability column. Inspect their persisted
        # payloads too, so deleting the declaration from *both* manifest copies
        # cannot silently turn traversal into a legacy replay.
        stored = (await db.execute(select(CombatV2ReplayManifest).where(
            CombatV2ReplayManifest.battle_id == battle.id))).scalars().first()
        manifest_json = stored.manifest_json if stored is not None else {}
        event_marker = (await db.execute(_traversal_event_marker_query(battle.id))).scalar_one()
        checkpoint_rows = (await db.execute(select(CombatV2BattleCheckpoint.combatant_states_json).where(
            CombatV2BattleCheckpoint.battle_id == battle.id))).scalars().all()
        from app.services.combat_v2.replay_versioning import validate_traversal_declaration
        decision = validate_traversal_declaration(manifest_json,
            events=([{"event_type": "TRAVERSAL_START", "payload": {}}] if event_marker else []),
            checkpoints=({"combatant_states": states} for states in checkpoint_rows))
        if not decision.ok:
            raise HTTPException(status_code=409, detail=decision.as_dict())
        if isinstance(manifest_json, dict) and "arena_traversal_v1" in manifest_json.get("required_capabilities", []):
            from app.services.combat_v2.replay_versioning import validate_traversal_manifest_for_battle
            identity = validate_traversal_manifest_for_battle(manifest_json, battle)
            if not identity.ok:
                raise HTTPException(status_code=409, detail=identity.as_dict())
        return compatibility
    manifest=(await db.execute(select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id==battle.id))).scalars().first()
    decision=evaluate_persisted_compatibility(battle,manifest.manifest_json if manifest is not None else None)
    if not decision.ok:
        raise HTTPException(status_code=409,detail=decision.as_dict())
    if manifest is not None and manifest.manifest_json.get("terminal_recovery") is not None:
        from app.schemas.combat_v2_replay import ReplayManifest
        from app.services.combat_v2.tactical_persistence import rows, event_json, checkpoint_json
        from app.services.combat_v2.tactical_recovery import validate_package
        try:
            parsed = ReplayManifest.model_validate(manifest.manifest_json)
            events, checkpoints = await rows(db, battle.id)
            validate_package(parsed, [event_json(battle.battle_uuid, e) for e in events],
                             [checkpoint_json(battle.battle_uuid, c) for c in checkpoints])
            if battle.summary_json != parsed.summary.model_dump(mode="json") or battle.status != "cancelled" or battle.winner_team is not None:
                raise ValueError("Persisted cancellation summary mismatch")
        except (ValueError, TypeError) as exc:
            raise HTTPException(status_code=409, detail={"code": "INVALID_TERMINAL_RECOVERY", "message": str(exc)}) from exc
    return decision


@router.get(
    "/{battle_uuid}/events",
    summary="Get authoritative Combat V2 replay events",
    response_model=ReplayEventsResponse,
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
    compatibility = await _require_replay_contract(db,battle)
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
        "replay_schema_version": int(battle.replay_schema_version),
        "event_schema_version": int(battle.event_schema_version),
        "engine_version": str(battle.engine_version),
        "events": events,
        "event_count": len(events),
        "compatibility": compatibility.as_dict(),
    }


@router.get(
    "/{battle_uuid}/checkpoints",
    summary="Get deterministic Combat V2 replay checkpoints",
    response_model=ReplayCheckpointsResponse,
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
    compatibility = await _require_replay_contract(db,battle)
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
        "replay_schema_version": int(battle.replay_schema_version),
        "checkpoint_schema_version": int(battle.checkpoint_schema_version),
        "engine_version": str(battle.engine_version),
        "checkpoints": checkpoints,
        "checkpoint_count": len(checkpoints),
        "compatibility": compatibility.as_dict(),
    }
