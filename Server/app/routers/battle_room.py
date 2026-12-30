"""
Battle Room router — tactical pre-battle planning + simulation.

REST (MVP transport):
  POST /battle/room/create                    Create room, become team A
  POST /battle/room/{id}/join                 Join room as team B → planning
  GET  /battle/room/{id}/planning             **Canonical** planning view for all tactical UIs (redacted enemies)
  GET  /battle/room/{id}/heroes/{hid}/order-options   Stance/action/target presets
  GET  /battle/room/{id}/planning/chat/history?team=a Team-only planning chat
  POST /battle/room/{id}/order                Submit / update hero order
  POST /battle/room/{id}/directive            Set team directive
  POST /battle/room/{id}/ready                Mark ready
  POST /battle/room/{id}/unready              Clear ready (planning only)
  GET  /battle/room/{id}                      Legacy enriched room blob (prefer /planning for new clients)
  GET  /battle/room/{id}/result               Battle result + rewards + optional tactical_recap (debrief)
  POST /battle/room/{id}/cancel               Cancel room (host only, unless matchmade)

WebSocket:
  WS /battle/room/ws/{room_id}?token=…
  Client → server:
    {"type":"room_chat","text":"..."}              — all participants (legacy)
    {"type":"team_planning_chat","text":"..."}     — same team only
  Server → client: see ``TacticalPlanningEvent`` in ``app.domain.tactical_planning``.
"""
from __future__ import annotations

import json
import asyncio
import inspect
import logging
from time import perf_counter
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, Query, Request, Header
from app.services.room_consent import accept_arena_vote, arena_authorized, arena_token
from app.services.arena_approach import ArenaApproach, STANCE, apply_approach, require_supported
from pydantic import BaseModel, Field, StrictInt, ValidationError, field_validator
from sqlalchemy import cast, delete, func, or_, select, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload, selectinload
from app.auth import get_current_user_info
from app.core.config import settings
from app.database.session import get_session, AsyncSessionLocal
from app.database.models.battle_room import (
    BattleRoom,
    BattleResult,
    BattleRoomMode,
    BattleRoomStatus,
    HeroOrder,
    HeroStance,
    TeamPlanningChatMessage,
    TacticalRoomChatMessage,
)
from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleCheckpoint,
    CombatV2BattleEvent,
    CombatV2ReplayManifest,
)
from app.database.models.hero import Hero, HeroSkill, HeroStats, HeroTag
from app.database.models.perk import HeroPerk, Perk
from app.database.models.user import User
from app.domain.hero_synergy import build_ally_pair_bonds, build_ally_synergy_entries
from app.domain.tactical_planning import (
    TARGET_RULE_PRESETS,
    TacticalPlanningEvent,
    build_orders_for_viewer,
    build_order_options_payload,
    build_planning_room_payload,
    hero_team,
    normalize_ally_directive,
    planning_seconds_remaining,
    viewer_match_outcome,
    viewer_team,
)
from app.domain.tactical_order_contract import (
    active_plan_version,
    order_content_version,
    order_public_fields,
    require_order_preconditions,
    validate_directive_references,
    validate_order_target,
)
from app.domain.tactical_governance import (
    bump_active_plan_version_and_clear_ready,
    captain_user_id_for_team,
    is_captain,
    merge_directive_payload,
    proposal_dict,
    team_all_members_ready,
    ensure_captains,
)
from app.schemas.combat_v2_replay import ReplayManifest, ReplayManifestResponse
from app.domain.tactical_recap import build_tactical_recap
from app.schemas.authority_outcome import validate_authority_outcome_metadata
from app.domain.temperament import derive_temperament, temperament_hint, temperament_label
from app.services.tactical_battle_simulation import (
    CombatEntity,
    Perk as SimPerk,
    Skill as SimSkill,
    TacticalBattleSimulationEngine,
)
from app.services.combat_v2.authority_mode import (
    CombatV2AuthorityDecision,
    CombatV2AuthorityMode,
    resolve_combat_v2_authority_decision,
)
from app.services.combat_v2.dual_run_compare import (
    CombatV2DualRunCompareResult,
    CombatV2DualRunCompareService,
)
from app.services.combat_v2.persistence_service import (
    CombatV2ConsistencyError,
    CombatV2PersistenceError,
)
from app.services.combat_v2.result_projection import project_completed_battle_result
from app.services.combat_v2.room_bridge import CombatV2RoomBridge
from app.services.combat_v2.replay_versioning import evaluate_manifest_compatibility
from app.services.combat_v2.simulation_persistence import (
    CompletedBattlePersistenceResult,
    CombatV2SimulationPersistenceService,
)
from app.services.hero_pair_trust import (
    apply_trust_after_pvp_battle,
    load_trust_map_for_hero_ids,
)
from app.services.tactical_room_cleanup import cleanup_room_terminal_state
from app.services.battle_execution import planning as execution_planning

logger = logging.getLogger(__name__)
from app.services.hero_operational_state import (
    validate_hero_for_combat_engagement,
    validate_hero_for_room_member_actions,
)
from app.services.hero_activity import require_owner_epoch
from app.services.reward_distributor import RewardDistributor
from app.services.betting_service import BettingService
from app.services.tactical_room_realtime import (
    broadcast_room,
    broadcast_team,
    drop_ws_user,
    emit_room_chat_event,
    emit_planning_session_started,
    emit_planning_sync_for_socket,
    register_ws_client,
    unregister_ws_client,
)

router = APIRouter(prefix="/battle/room", tags=["Battle Room"])

# Lightweight in-memory team planning chat history (per-process) — team-only.
# Note: we also persist planning chat to DB (TeamPlanningChatMessage) for durability.
_team_planning_chat_history: Dict[str, List[Dict[str, Any]]] = {}
MAX_TEAM_PLANNING_CHAT_MESSAGES: int = 200
PLANNING_SECONDS = max(30, int(settings.BATTLE_PLANNING_SECONDS))


async def _locked_mutable_room(db: AsyncSession, room_id: int):
    room = await execution_planning.lock_room(db, room_id)
    if room is not None:
        await execution_planning.require_planning_mutable(db, room)
    return room


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _utcnow_iso_z() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _tactical_log(event: str, **kwargs: Any) -> None:
    """Single-line structured logs for tactical room lifecycle (grep: tactical.)."""
    parts = [f"tactical.{event}"] + [f"{k}={v}" for k, v in sorted(kwargs.items())]
    logger.info(" ".join(parts))


def _log_authority_decision(decision: CombatV2AuthorityDecision, *, stage: str) -> None:
    """Emit the exact decision consumed by a room runtime path."""

    logger.info(
        "combat_v2.authority_decision room_id=%s stage=%s requested_mode=%s effective_mode=%s "
        "environment=%s allowlist_required=%s allowlist_match=%s allowlist_entry_count=%s "
        "fallback_allowed=%s full_authority_required=%s replay_required=%s reason=%s valid=%s source=%s",
        decision.room_id,
        stage,
        decision.requested_mode,
        decision.effective_mode.value,
        decision.environment,
        decision.allowlist_required,
        decision.allowlist_match,
        decision.allowlist_entry_count,
        decision.fallback_allowed,
        decision.full_authority_required,
        decision.replay_required,
        decision.reason_code.value,
        decision.configuration_valid,
        decision.configuration_source,
    )


def _authority_result_metadata(
    decision: CombatV2AuthorityDecision,
    *,
    actual_engine: str,
    replay_state: str,
    battle_uuid: str | None = None,
    fallback_reason: str | None = None,
    comparison: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build persisted room diagnostics without touching simulation identity."""

    metadata = decision.as_dict()
    metadata.update(
        {
            "actual_engine": actual_engine,
            "replay_manifest_state": replay_state,
            "battle_uuid": battle_uuid,
            "fallback_reason": fallback_reason,
            "compatibility_result": "recorded",
            "compatibility_result_count": 1,
        }
    )
    if comparison is not None:
        metadata["comparison"] = comparison
    # Validate at the JSON persistence boundary.  This keeps one canonical
    # recap source while preventing incomplete authority diagnostics from being
    # committed as if they were operationally auditable.
    return validate_authority_outcome_metadata(metadata)


async def _assert_full_authority_persistence_invariant(
    db: AsyncSession,
    *,
    room_id: int,
    battle_uuid: str,
) -> dict[str, Any]:
    """Reject result completion unless the complete V2 replay package exists."""

    battles = list(
        (
            await db.execute(
                select(CombatV2Battle)
                .where(CombatV2Battle.room_id == room_id)
                .order_by(CombatV2Battle.id)
            )
        ).scalars().all()
    )
    if len(battles) != 1 or battles[0].battle_uuid != battle_uuid:
        raise RuntimeError(
            f"full_authority invariant failed: expected one battle for room {room_id}, found {len(battles)}"
        )
    battle = battles[0]
    if battle.status != "completed":
        raise RuntimeError(
            f"full_authority invariant failed: battle {battle_uuid} is {battle.status}, not completed"
        )
    manifest = (
        await db.execute(
            select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id)
        )
    ).scalars().first()
    if manifest is None:
        raise RuntimeError(f"full_authority invariant failed: manifest missing for {battle_uuid}")
    manifest_summary = dict((manifest.manifest_json or {}).get("summary") or {})
    if manifest_summary.get("status") != "completed":
        raise RuntimeError(f"full_authority invariant failed: manifest {battle_uuid} is not completed")
    event_count = int(
        (
            await db.execute(
                select(func.count(CombatV2BattleEvent.id)).where(
                    CombatV2BattleEvent.battle_id == battle.id
                )
            )
        ).scalar_one()
    )
    checkpoint_count = int(
        (
            await db.execute(
                select(func.count(CombatV2BattleCheckpoint.id)).where(
                    CombatV2BattleCheckpoint.battle_id == battle.id
                )
            )
        ).scalar_one()
    )
    expected_event_count = int(manifest_summary.get("total_events", battle.total_events or 0))
    if event_count != expected_event_count or event_count != int(battle.total_events or 0):
        raise RuntimeError(f"full_authority invariant failed: event count mismatch for {battle_uuid}")
    if checkpoint_count < 1:
        raise RuntimeError(f"full_authority invariant failed: checkpoints missing for {battle_uuid}")
    return {
        "battle_count": 1,
        "manifest_count": 1,
        "event_count": event_count,
        "checkpoint_count": checkpoint_count,
        "manifest_state": "completed",
    }


def _log_combat_v2_dual_run_compare_result(result: CombatV2DualRunCompareResult) -> None:
    """Log one structured summary line for the shadow dual-run result."""

    if result.error:
        logger.warning(
            "combat_v2.dual_run_compare room_id=%s battle_uuid=%s compare_match=%s error=%s",
            result.room_id,
            result.battle_uuid,
            result.compare_match,
            result.error,
        )
        return

    mismatch_fields = ",".join(result.mismatch_fields) or "-"
    if result.compare_match and settings.COMBAT_V2_DUAL_RUN_LOG_MISMATCH_ONLY:
        logger.info(
            "combat_v2.dual_run_compare room_id=%s battle_uuid=%s compare_match=%s",
            result.room_id,
            result.battle_uuid,
            result.compare_match,
        )
        return

    log_fn = logger.info if result.compare_match else logger.warning
    log_fn(
        "combat_v2.dual_run_compare room_id=%s battle_uuid=%s compare_match=%s mismatch_fields=%s "
        "legacy_winner_team=%s combat_v2_winner_team=%s total_ticks=%s total_events=%s "
        "legacy_battle_log_length=%s persisted_completed=%s",
        result.room_id,
        result.battle_uuid,
        result.compare_match,
        mismatch_fields,
        result.legacy_winner_team,
        result.combat_v2_winner_team,
        result.combat_v2_total_ticks,
        result.combat_v2_total_events,
        result.legacy_battle_log_length,
        result.persisted_completed,
    )


def _log_combat_v2_full_authority_failure(
    room_id: int,
    *,
    stage: str,
    error: Exception,
    include_traceback: bool = False,
) -> None:
    log_fn = logger.exception if include_traceback else logger.error
    log_fn(
        "combat_v2.full_authority_failure room_id=%s stage=%s error_type=%s message=%s",
        room_id,
        stage,
        type(error).__name__,
        str(error),
    )


async def _log_combat_v2_manifest_row_status(
    db: AsyncSession,
    *,
    room_id: int,
    battle_uuid: str,
    stage: str,
) -> None:
    manifest_row = (
        await db.execute(
            select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_uuid == battle_uuid)
        )
    ).scalars().first()
    logger.info(
        "combat_v2.replay_manifest_row room_id=%s battle_uuid=%s stage=%s written=%s manifest_row_id=%s",
        room_id,
        battle_uuid,
        stage,
        manifest_row is not None,
        getattr(manifest_row, "id", None),
    )


async def _distribute_pvp_rewards(
    distributor: RewardDistributor,
    *,
    room_id: int,
    winner_team: str,
    team_a_ids: List[int],
    team_b_ids: List[int],
    commit: bool,
) -> Dict[int, Dict[str, Any]]:
    kwargs: Dict[str, Any] = {
        "winner_team": winner_team,
        "team_a_ids": team_a_ids,
        "team_b_ids": team_b_ids,
    }
    try:
        signature = inspect.signature(distributor.distribute_pvp)
    except (TypeError, ValueError):
        signature = None
    if signature is not None and "commit" in signature.parameters:
        kwargs["commit"] = commit
    if signature is not None and "result_key" in signature.parameters:
        kwargs["result_key"] = f"room:{room_id}"
    return await distributor.distribute_pvp(**kwargs)


async def _write_full_authority_compatibility_result(
    *,
    room_id: int,
    authority_decision: CombatV2AuthorityDecision,
    battle_uuid: str,
    persistence_invariant_verified: bool,
    winner: str,
    battle_log: List[Dict[str, Any]],
    rounds_done: int,
    team_directives: Dict[str, Dict[str, Any]],
    hero_names: Dict[int, str],
    hero_team: Dict[int, str],
    markers: Any,
    planning_governance: Dict[str, Any],
    final_combat: tuple | None = None,
) -> tuple[bool, Dict[int, Dict[str, Any]]]:
    async with AsyncSessionLocal() as write_db:
        async with write_db.begin():
            locked_room = (
                await write_db.execute(
                    select(BattleRoom)
                    .where(BattleRoom.id == room_id)
                    .with_for_update()
                )
            ).scalars().first()
            if locked_room is None:
                raise RuntimeError(f"Battle room {room_id} is missing during full authority write.")

            existing_result = (
                await write_db.execute(select(BattleResult).where(BattleResult.room_id == room_id))
            ).scalars().first()
            if existing_result is not None:
                logger.info("combat_v2.full_authority_skip_already_completed room_id=%s", room_id)
                return False, {}

            if persistence_invariant_verified:
                invariant = await _assert_full_authority_persistence_invariant(
                    write_db,
                    room_id=room_id,
                    battle_uuid=battle_uuid,
                )
            else:
                # Unit tests may inject a persistence double that deliberately
                # does not create database rows. The real service always
                # returns CompletedBattlePersistenceResult and takes the
                # strict invariant branch above.
                invariant = {
                    "verified": False,
                    "reason": "persistence_test_double",
                }

            rewards = await _distribute_pvp_rewards(
                RewardDistributor(write_db), room_id=room_id,
                winner_team=winner,
                team_a_ids=list(locked_room.team_a_ids or []),
                team_b_ids=list(locked_room.team_b_ids or []),
                commit=False,
            )

            tactical_recap = build_tactical_recap(
                battle_log=battle_log,
                winner_team=winner,
                rounds_played=rounds_done,
                team_directive_a=team_directives["a"],
                team_directive_b=team_directives["b"],
                hero_names=hero_names,
                hero_team=hero_team,
                tactical_markers=markers if isinstance(markers, list) else None,
                planning_governance=planning_governance,
            )
            tactical_recap["authority"] = _authority_result_metadata(
                authority_decision,
                actual_engine="combat_v2",
                replay_state="completed",
                battle_uuid=battle_uuid,
            )
            tactical_recap["authority"]["invariants"] = invariant

            result = BattleResult(
                room_id=room_id,
                winner_team=winner,
                battle_log=battle_log,
                tactical_recap=tactical_recap,
                rewards={str(k): v for k, v in rewards.items()},
            )
            write_db.add(result)
            from app.services.notification import NotificationService
            await NotificationService.record_battle_result(write_db, locked_room, result)
            if final_combat is not None:
                from app.services.hero_hp import record_combat
                await record_combat(write_db, *final_combat)
            await cleanup_room_terminal_state(
                write_db,
                locked_room,
                final_status=BattleRoomStatus.completed,
                reason="simulation_completed",
            )
        return True, rewards


async def _settle_tactical_room_betting_market(
    db: AsyncSession,
    *,
    room_id: int,
    winner: str,
) -> None:
    svc = BettingService(db)
    market = await svc.get_market_by_match("tactical_room", str(room_id))
    if market:
        if str(winner).lower() not in ("a", "b"):
            await svc.cancel_market(market.id)
        else:
            await svc.settle_market(market.id, str(winner).upper())


def _team_chat_key(room_id: int, team: str) -> str:
    """Stable per-room per-team key for in-memory planning chat."""
    team_l = (team or "a").lower()[:1]
    if team_l not in ("a", "b"):
        team_l = "a"
    return f"{int(room_id)}:{team_l}"


def _planning_deadline_passed(room: BattleRoom) -> bool:
    if room.mode == BattleRoomMode.one_v_one:
        return False
    if room.status != BattleRoomStatus.planning:
        return False
    if room.planning_ends_at is None:
        return False
    return _utcnow_naive() >= room.planning_ends_at


def _ensure_planning_edits_allowed(room: BattleRoom) -> None:
    """Block order/directive changes after ``planning_ends_at`` (ready/unready still allowed)."""
    if _planning_deadline_passed(room):
        raise HTTPException(
            status_code=400,
            detail="Planning deadline passed; orders and directives are locked",
        )


def schedule_planning_deadline(room_id: int) -> None:
    """Fire-and-forget timer that auto-starts the battle when planning expires."""
    asyncio.create_task(_planning_deadline_task(room_id))


async def _planning_deadline_task(room_id: int) -> None:
    """
    Wait until ``room.planning_ends_at`` (authoritative), polling in short chunks
    so DB edits to the deadline are picked up. Falls back to ``PLANNING_SECONDS``
    only when ``planning_ends_at`` is unset.
    """
    while True:
        delay: float
        ends_iso = ""
        async with AsyncSessionLocal() as db:
            room = await db.get(BattleRoom, room_id)
            if await execution_planning.binding_for_room(db, room_id) is not None:
                # The durable dispatcher sweeps this deadline, including restart.
                return
            if not room or room.mode == BattleRoomMode.one_v_one or room.status != BattleRoomStatus.planning:
                _tactical_log(
                    "timer_skip",
                    room_id=room_id,
                    reason="not_planning_or_missing",
                )
                return
            if room.planning_ends_at is not None:
                delay = (room.planning_ends_at - _utcnow_naive()).total_seconds()
                ends_iso = room.planning_ends_at.isoformat()
            else:
                delay = float(max(1, PLANNING_SECONDS))
        if delay <= 0:
            break
        chunk = min(max(delay, 0.05), 30.0)
        _tactical_log(
            "timer_wait",
            room_id=room_id,
            sleep_sec=chunk,
            planning_ends_at=ends_iso or "fallback",
        )
        await asyncio.sleep(chunk)

    async with AsyncSessionLocal() as db:
        room2 = await db.get(BattleRoom, room_id)
        if not room2 or room2.status != BattleRoomStatus.planning:
            _tactical_log(
                "timer_skip",
                room_id=room_id,
                reason="not_planning_at_fire",
            )
            return
        if room2.planning_ends_at is not None:
            rem = (room2.planning_ends_at - _utcnow_naive()).total_seconds()
            if rem > 0:
                await asyncio.sleep(rem)
    async with AsyncSessionLocal() as db:
        room3 = await execution_planning.lock_room(db, room_id)
        if await execution_planning.binding_for_room(db, room_id) is not None:
            return
        if not room3 or room3.status != BattleRoomStatus.planning:
            _tactical_log(
                "timer_skip",
                room_id=room_id,
                reason="not_planning_after_wait",
            )
            return

        cap = _room_capacity(room3)
        all_a_ready = team_all_members_ready(list(room3.team_a_ids or []), list(room3.ready_a or []))
        all_b_ready = team_all_members_ready(list(room3.team_b_ids or []), list(room3.ready_b or []))
        full_rosters = (
            len(list(room3.team_a_hero_ids or [])) == cap
            and len(list(room3.team_b_hero_ids or [])) == cap
        )
        can_simulate = bool(room3.team_b_ids) and all_a_ready and all_b_ready and full_rosters

        if not can_simulate:
            await cleanup_room_terminal_state(
                db,
                room3,
                final_status=BattleRoomStatus.cancelled,
                reason="planning_timer_expired_not_ready",
            )
            await db.commit()
            _tactical_log("timer_expired_cancelled", room_id=room_id)
            await broadcast_room(
                room_id,
                {"event": TacticalPlanningEvent.ROOM_CANCELLED, "room_id": room_id},
            )
            return

    _tactical_log("timer_expired", room_id=room_id)
    await _simulate_and_persist(room_id)


async def append_team_planning_chat_message(
    room_id: int, team: str, user_id: int, text: str
) -> Dict[str, Any]:
    """Persist team planning chat and return the WS/REST-shaped event dict."""
    team_l = (team or "a").lower()[:1]
    snippet = text[:500]
    async with AsyncSessionLocal() as db:
        row = TeamPlanningChatMessage(
            room_id=room_id,
            team=team_l,
            user_id=user_id,
            body=snippet,
        )
        db.add(row)
        await db.commit()
        await db.refresh(row)
        created = row.created_at.isoformat() if row.created_at else _utcnow_naive().isoformat()
    evt = {
        "event": TacticalPlanningEvent.TEAM_PLANNING_CHAT,
        "type": "team_planning_chat",
        "room_id": room_id,
        "team": team_l,
        "sender_id": user_id,
        "text": snippet,
        "created_at": created,
    }
    key = _team_chat_key(room_id, team_l)
    buf = _team_planning_chat_history.setdefault(key, [])
    buf.append(evt)
    if len(buf) > MAX_TEAM_PLANNING_CHAT_MESSAGES:
        del buf[0 : len(buf) - MAX_TEAM_PLANNING_CHAT_MESSAGES]
    return evt


async def _planning_view_for_user(db: AsyncSession, room: BattleRoom, viewer_id: int) -> Dict[str, Any]:
    """Load heroes + orders and build the stable planning JSON."""
    hids = list(room.team_a_hero_ids or []) + list(room.team_b_hero_ids or [])
    team_a_heroes, team_b_heroes = await _room_previews(db, room, hids)
    ores = await db.execute(select(HeroOrder).where(HeroOrder.room_id == room.id))
    orders = list(ores.scalars().all())
    trust_map = await load_trust_map_for_hero_ids(db, hids)
    vt = viewer_team(room, viewer_id)
    if vt == "a":
        ally_ids = [int(x) for x in (room.team_a_hero_ids or [])]
    elif vt == "b":
        ally_ids = [int(x) for x in (room.team_b_hero_ids or [])]
    else:
        ally_ids = []
    synergy = build_ally_synergy_entries(ally_ids, trust_map)
    pair_bonds = build_ally_pair_bonds(ally_ids, trust_map)
    try:
        payload = build_planning_room_payload(
            room,
            viewer_id,
            team_a_heroes,
            team_b_heroes,
            orders,
            ally_synergy=synergy,
            ally_pair_bonds=pair_bonds,
        )
        payload["state_version"] = int(getattr(room, "state_version", 1) or 1)
        payload["consent_token"] = await arena_token(db, room, viewer_id)
        execution = await execution_planning.room_execution(db, room, viewer_id)
        if execution is not None:
            payload["execution"] = execution
        admission_error = await execution_planning.room_admission_error(db, room, viewer_id)
        if admission_error is not None:
            payload["execution_admission_error"] = admission_error
        return payload
    except PermissionError:
        raise HTTPException(403, "Not a room participant")


def _timer_fields(room: BattleRoom) -> Dict[str, Any]:
    ends = room.planning_ends_at.isoformat() if room.planning_ends_at else None
    return {
        "planning_ends_at": ends,
        "planning_seconds_remaining": planning_seconds_remaining(room),
    }


def _viewer_can_access_room(room: BattleRoom, user: dict[str, Any]) -> bool:
    if str(user.get("role", "")).lower() == "admin":
        return True
    user_id = int(user.get("user_id", 0) or 0)
    participants = [int(value) for value in list(room.team_a_ids or []) + list(room.team_b_ids or [])]
    return user_id in participants


def _missing_replay_manifest_detail(
    room: BattleRoom,
    *,
    effective_mode: CombatV2AuthorityMode,
    combat_v2_battle: CombatV2Battle | None,
) -> dict[str, Any]:
    room_status = getattr(getattr(room, "status", None), "value", str(getattr(room, "status", "")))
    base_detail: dict[str, Any] = {
        "message": "Combat V2 replay not available for this room.",
        "room_id": int(room.id),
        "room_status": room_status,
        "effective_combat_v2_mode": effective_mode.value,
        "client_code": "REPLAY_NOT_GENERATED",
    }

    if combat_v2_battle is None:
        likely_reason = (
            "The room was simulated by the legacy engine, or Combat V2 authority was disabled "
            "or not enabled for this room."
        )
        if effective_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
            base_detail["client_code"] = "COMBAT_V2_AUTHORITY_FAILED"
            likely_reason = (
                "Combat V2 full_authority is enabled for this room, but no Combat V2 battle row exists. "
                "Check simulation startup, preparation, and persistence logs for this room."
            )
        elif effective_mode == CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK:
            base_detail["client_code"] = "COMBAT_V2_AUTHORITY_FAILED"
            likely_reason = (
                "Combat V2 authority_with_legacy_fallback is enabled, but no Combat V2 battle row exists. "
                "The room may have fallen back to legacy before Combat V2 preparation completed."
            )
        elif effective_mode == CombatV2AuthorityMode.PREPARE_ONLY:
            base_detail["client_code"] = "REPLAY_NOT_GENERATED"
            likely_reason = (
                "Combat V2 prepare_only is enabled. Prepared data may be absent or incomplete, and completed "
                "replay generation is not expected in this mode."
            )
        base_detail.update(
            {
                "reason": "combat_v2_battle_not_found",
                "likely_reason": likely_reason,
            }
        )
        return base_detail

    battle_status = str(combat_v2_battle.status or "")
    base_detail["battle_uuid"] = combat_v2_battle.battle_uuid
    base_detail["combat_v2_battle_status"] = battle_status
    if battle_status == "prepared":
        likely_reason = (
            "Combat V2 prepared this room but did not persist a completed replay. "
            "This is expected in prepare_only mode, or after a fallback to legacy simulation."
        )
        if effective_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
            base_detail["client_code"] = "COMBAT_V2_AUTHORITY_FAILED"
            likely_reason = (
                "Combat V2 full_authority prepared this room but did not persist a completed replay. "
                "Check completed persistence and projection logs for this room."
            )
        base_detail.update(
            {
                "reason": "combat_v2_battle_not_completed",
                "likely_reason": likely_reason,
            }
        )
    else:
        base_detail.update(
            {
                "reason": "combat_v2_manifest_missing",
                "client_code": "REPLAY_MANIFEST_MISSING",
                "likely_reason": (
                    "Combat V2 battle data exists, but the replay manifest row is missing. "
                    "Check Combat V2 persistence logs for this room."
                ),
            }
        )
    return base_detail


DRAFT_LISTING_AGE = timedelta(minutes=30)


def _team_size_for_mode(mode: BattleRoomMode) -> int:
    if mode == BattleRoomMode.five_v_five:
        return 5
    return 1


def _parse_list_rooms_mode_filter(raw: str) -> Optional[BattleRoomMode]:
    """Accept canonical mode strings or legacy 1v1 / 5v5 query aliases."""
    norm = raw.strip().lower()
    if norm in ("one_v_one", "five_v_five"):
        return BattleRoomMode(norm)
    if norm == "1v1":
        return BattleRoomMode.one_v_one
    if norm == "5v5":
        return BattleRoomMode.five_v_five
    return None


def _room_capacity(room: BattleRoom) -> int:
    # Authoritative: room.mode. Never infer from current roster.
    return _team_size_for_mode(room.mode)


def _try_enter_planning(room: BattleRoom) -> bool:
    """
    Promote room lifecycle to planning when both player sides are present.
    Returns True when a transition happened in this call.
    """
    if room.mode == BattleRoomMode.one_v_one:
        return False
    if room.status != BattleRoomStatus.waiting:
        return False
    team_a = list(room.team_a_ids or [])
    team_b = list(room.team_b_ids or [])
    if len(team_a) + len(team_b) < 2:
        return False
    room.status = BattleRoomStatus.planning
    room.planning_ends_at = _utcnow_naive() + timedelta(seconds=max(30, PLANNING_SECONDS))
    _tactical_log(
        "room_entered_planning",
        room_id=room.id,
        team_a_count=len(team_a),
        team_b_count=len(team_b),
        planning_ends_at=room.planning_ends_at.isoformat() if room.planning_ends_at else "",
    )
    return True


# ── Schemas ───────────────────────────────────────────────────────────────────

async def _admit_automatic_duel(db: AsyncSession, room: BattleRoom, request=None) -> bool:
    return await execution_planning.admit_automatic_duel(
        db, room, execution_planning.policy_from_request(request, room.mode))


class CreateRoomIn(BaseModel):
    mode: BattleRoomMode = BattleRoomMode.one_v_one
    arena_approach: ArenaApproach | None = None
    hero_ids: List[int] = Field(default_factory=list)
    expected_owner_epochs: dict[int, int] = Field(default_factory=dict)

    @field_validator("mode", mode="before")
    @classmethod
    def _coerce_legacy_create_mode(cls, v: Any) -> Any:
        if v is None or isinstance(v, BattleRoomMode):
            return v
        if isinstance(v, str):
            s = v.strip().lower()
            if s == "1v1":
                return BattleRoomMode.one_v_one
            if s == "5v5":
                return BattleRoomMode.five_v_five
        return v


class JoinRoomIn(BaseModel):
    arena_approach: ArenaApproach | None = None
    hero_ids: List[int] = Field(default_factory=list)
    expected_owner_epochs: dict[int, int] = Field(default_factory=dict)


class LeaveRoomIn(BaseModel):
    seat_version: StrictInt | None = Field(default=None, gt=0)
    """The ``seat_version`` of the visit being ended. Omitted by older clients."""


class RoomChatMessageIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=500)

    @field_validator("text")
    @classmethod
    def _strip_and_validate_text(cls, value: str) -> str:
        clean = value.strip()
        if not clean:
            raise ValueError("Message cannot be empty")
        return clean


class SetTeamHeroesIn(BaseModel):
    arena_approach: ArenaApproach | None = None
    hero_ids: List[int] = Field(default_factory=list)
    expected_owner_epochs: dict[int, int] = Field(default_factory=dict)


class HeroOrderIn(BaseModel):
    hero_id:          int
    stance:           HeroStance = HeroStance.attack
    primary_action:   str = Field(default="basic_attack", max_length=64)
    primary_target:   Optional[str] = Field(default=None, max_length=128)
    fallback_rule:    Optional[str] = Field(default=None, max_length=256)
    reactive_trigger: Optional[str] = Field(default=None, max_length=256)
    expected_order_version: Optional[str] = Field(default=None, pattern=r"^(none|[0-9a-f]{64})$")
    expected_plan_version: Optional[StrictInt] = Field(default=None, gt=0)


class DirectiveIn(BaseModel):
    """Team battle plan. Captain applies active plan; teammates submit proposals (see governance docs)."""

    opening_mode:    Optional[str] = None
    priority_target: Optional[str] = None
    """Enemy hero id to focus (string or number in JSON)."""
    protected_ally:  Optional[str] = None
    """Ally hero id to protect."""
    control_target:  Optional[str] = None
    """Enemy hero id for control / lockdown."""
    phase_trigger:   Optional[str] = None
    """Phase-shift rule id, e.g. when_enemy_tank_broken_focus_support."""
    # Visual board: markers + optional arrows [{from_hero_id, to_hero_id}, ...]
    board_markers:   Optional[Dict[str, Any]] = None


# ── Helpers ───────────────────────────────────────────────────────────────────

def _room_dict(room: BattleRoom) -> dict:
    ends = room.planning_ends_at.isoformat() if room.planning_ends_at else None
    cap = _room_capacity(room)
    return {
        "id":                 room.id,
        "state_version":      int(getattr(room, "state_version", 1) or 1),
        "commitment_state":   ("draft" if not (room.team_a_hero_ids or room.team_b_hero_ids) else "queued" if room.mode == BattleRoomMode.one_v_one and room.status == BattleRoomStatus.planning else room.status.value),
        "mode":               room.mode.value,
        "team_size":          cap,
        "max_heroes_per_side": cap,
        "status":             room.status.value,
        "team_a_ids":         room.team_a_ids,
        "team_b_ids":         room.team_b_ids,
        "team_a_hero_ids":    list(room.team_a_hero_ids or []),
        "team_b_hero_ids":    list(room.team_b_hero_ids or []),
        "team_a_directives":  room.team_a_directives,
        "team_b_directives":  room.team_b_directives,
        "ready_a":            room.ready_a,
        "ready_b":            room.ready_b,
        "created_at":         room.created_at.isoformat(),
        "planning_ends_at":   ends,
    }


async def _planning_previews(db: AsyncSession, hids: list[int]) -> dict[int, dict]:
    """Hydrate a planning snapshot in four bounded reads, including a ten-hero match."""
    from app.database.models.models import Equipment, Item

    if not hids:
        return {}
    from app.services import hero_hp
    rows = (await db.execute(select(
        Hero.id, Hero.name, Hero.owner_id, Hero.primary_role, Hero.current_hp, Hero.hero_generation_level,
        HeroStats.health, HeroStats.stamina, HeroStats.defense, HeroStats.speed, HeroStats.agility,
        HeroStats.willpower, HeroStats.luck, HeroStats.vision, *hero_hp.columns(),
    ).select_from(Hero).outerjoin(HeroStats, HeroStats.hero_id == Hero.id).where(Hero.id.in_(hids)))).all()
    tags = {row.id: [] for row in rows}
    for hid, code in await db.execute(select(HeroTag.hero_id, HeroTag.tag_code).where(HeroTag.hero_id.in_(hids))):
        if hid in tags:
            tags[hid].append(str(code))
    previews = {}
    for row in rows:
        role = getattr(row.primary_role, "value", row.primary_role)
        temperament = derive_temperament(tags[row.id], str(role) if role else None)
        stats = {name: getattr(row, name) for name in (
            "health", "stamina", "defense", "speed", "agility", "willpower", "luck"
        )} if row.health is not None else {}
        previews[row.id] = dict(id=row.id, name=row.name, owner_id=row.owner_id, primary_role=role,
            current_hp=row.current_hp, hero_generation_level=row.hero_generation_level, stats=stats,
            skill_codes=[], skills=[], equipment=[], temperament_id=temperament,
            temperament_label=temperament_label(temperament), temperament_hint=temperament_hint(temperament))
        recovery = hero_hp.row_view(row._mapping)
        if recovery is not None:
            previews[row.id].update(current_hp=recovery["current_hp"], hp_recovery=recovery)
    skills = await db.execute(select(HeroSkill.hero_id, HeroSkill.skill_code)
        .where(HeroSkill.hero_id.in_(hids)).order_by(HeroSkill.hero_id, HeroSkill.slot_index))
    for hid, code in skills:
        if hid in previews and len(previews[hid]["skill_codes"]) < 12:
            previews[hid]["skill_codes"].append(code)
            previews[hid]["skills"].append({"name": code})
    gear = await db.execute(select(Equipment.hero_id, Equipment.slot, Item.name).join(Item, Item.id == Equipment.item_id)
        .where(Equipment.hero_id.in_(hids)).order_by(Equipment.hero_id, Equipment.slot))
    for hid, slot, name in gear:
        if hid in previews:
            previews[hid]["equipment"].append({"name": name, "slot": slot})
    return previews


async def _hero_preview_for_planning(db: AsyncSession, hero: Hero) -> Dict[str, Any]:
    """Raid callers already locked this exact hero through an active reservation."""
    return (await _planning_previews(db, [hero.id]))[hero.id]


async def _room_previews(db: AsyncSession, room: BattleRoom, hids: list[int]):
    previews = await _planning_previews(db, hids)
    return tuple([previews[int(h)] for h in side or [] if int(h) in previews]
                 for side in (room.team_a_hero_ids, room.team_b_hero_ids))


async def _enriched_room_payload(db: AsyncSession, room: BattleRoom, viewer_id: int) -> Dict[str, Any]:
    payload = _room_dict(room)
    payload["planning_seconds_remaining"] = planning_seconds_remaining(room) if room.mode != BattleRoomMode.one_v_one else None
    spectator = viewer_id not in (room.team_a_ids or []) + (room.team_b_ids or [])

    hids = list(room.team_a_hero_ids or []) + list(room.team_b_hero_ids or [])
    team_a_heroes, team_b_heroes = await _room_previews(db, room, hids)
    payload["team_a_heroes"] = team_a_heroes
    payload["team_b_heroes"] = team_b_heroes

    if spectator:
        # Public identities/committed seats only. Private plans remain participant-only.
        payload.pop("team_a_directives",None)
        payload.pop("team_b_directives",None)
        for side in ("team_a_heroes", "team_b_heroes"):
            payload[side] = [{key: hero[key] for key in ("id", "name", "owner_id", "primary_role", "stats", "equipment", "skills") if key in hero}
                             for hero in payload[side]]
        binding = await execution_planning.binding_for_room(db, room.id)
        if binding is not None and binding.job_id:
            from app.services.battle_execution.store import ExecutionStore
            from app.services.battle_execution.contract import ExecutionPolicy
            from app.database.models.combat_execution import CombatExecutionJob
            job = await db.get(CombatExecutionJob, binding.job_id)
            if job is not None:
                payload["execution"] = await ExecutionStore(db, ExecutionPolicy())._status(job)
        payload["spectator"] = True
        return payload

    ores = await db.execute(select(HeroOrder).where(HeroOrder.room_id == room.id))
    orders_out = []
    for o in ores.scalars().all():
        orders_out.append({
            "hero_id": o.hero_id,
            "user_id": o.user_id,
            "stance": o.stance.value,
            "primary_action": o.primary_action,
            "primary_target": o.primary_target,
            "fallback_rule": o.fallback_rule,
            "reactive_trigger": o.reactive_trigger,
        })
    own_team = viewer_team(room, viewer_id)
    payload["orders"] = build_orders_for_viewer(room, own_team, orders_out)
    payload["arena_approaches"] = {
        str(row["hero_id"]): approach for row in orders_out if row["user_id"] == viewer_id
        for approach, stance in STANCE.items() if row["stance"] == stance.value
    }
    payload.pop("team_b_directives" if own_team == "a" else "team_a_directives", None)
    payload["consent_token"] = await arena_token(db, room, viewer_id)
    payload["seat_version"] = active_plan_version(room, own_team)
    execution = await execution_planning.room_execution(db, room, viewer_id)
    if execution is not None:
        payload["execution"] = execution
    admission_error = await execution_planning.room_admission_error(db, room, viewer_id)
    if admission_error is not None:
        payload["execution_admission_error"] = admission_error
    return payload


def _display_name_for_user(user: Optional[User], fallback_user_id: int) -> str:
    if user is None:
        return f"User #{fallback_user_id}"
    nickname = str(getattr(user, "nickname", "") or "").strip()
    if nickname:
        return nickname
    username = str(getattr(user, "username", "") or "").strip()
    if username:
        return username
    return f"User #{fallback_user_id}"


def _room_chat_payload(row: TacticalRoomChatMessage) -> Dict[str, Any]:
    created = row.created_at.isoformat() if row.created_at else _utcnow_naive().isoformat()
    return {
        "event": TacticalPlanningEvent.ROOM_CHAT,
        "type": "room_chat",
        "id": int(row.id),
        "message_id": int(row.id),
        "room_id": int(row.room_id),
        "sender_id": int(row.sender_user_id),
        "sender_user_id": int(row.sender_user_id),
        "sender_name": str(row.sender_name or ""),
        "channel_scope": str(row.channel_scope or "room"),
        "text": str(row.body or ""),
        "created_at": created,
    }


def _ensure_room_chat_access(room: BattleRoom, user: dict[str, Any], *, write: bool) -> None:
    if not _viewer_can_access_room(room, user):
        raise HTTPException(403, "Not in this room")
    if write and room.status in (BattleRoomStatus.completed, BattleRoomStatus.cancelled):
        raise HTTPException(400, "Room chat is closed for this room")


async def persist_room_chat_message(
    db: AsyncSession,
    *,
    room_id: int,
    user: dict[str, Any],
    text: str,
) -> Dict[str, Any]:
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    _ensure_room_chat_access(room, user, write=True)

    clean = text.strip()
    if not clean:
        raise HTTPException(400, "Message cannot be empty")
    clean = clean[:500]

    user_id = int(user.get("user_id", 0) or 0)
    user_row = await db.get(User, user_id)
    row = TacticalRoomChatMessage(
        room_id=room_id,
        sender_user_id=user_id,
        sender_name=_display_name_for_user(user_row, user_id),
        channel_scope="room",
        body=clean,
        created_at=_utcnow_naive(),
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    payload = _room_chat_payload(row)
    _tactical_log("room_chat_persisted", room_id=room_id, message_id=row.id, user_id=user_id)
    return payload


async def _load_combat_hero(db: AsyncSession, hero: Hero,
                             order: Optional[HeroOrder], team: str,
                             slot_index: int) -> CombatEntity:
    stats_row = await db.execute(
        select(HeroStats).where(HeroStats.hero_id == hero.id)
    )
    stats = stats_row.scalars().first()

    max_hp = float(hero.max_hp_override or (stats.health if stats else 0) or hero.current_hp or 100)
    hp = float(min(hero.current_hp or max_hp, max_hp))
    from app.services import hero_hp
    if hero_hp.enabled():
        hp = float(hero_hp.starting_points(hero, int(max_hp)))
    attack = float(stats.stamina if stats else 10)
    defense = float(stats.defense if stats else 5)
    speed = float(stats.speed if stats else 10)

    skills_q = await db.execute(
        select(HeroSkill)
        .options(joinedload(HeroSkill.catalog_entry), selectinload(HeroSkill.effects))
        .where(HeroSkill.hero_id == hero.id)
    )
    skill_rows = list(skills_q.scalars().all())
    sim_skills: List[SimSkill] = []
    for row in skill_rows:
        effect_types = {str((e.effect_type or "")).strip().lower() for e in (row.effects or [])}
        if "heal" in effect_types:
            skill_type = "heal"
            priority = 100
        elif "buff" in effect_types:
            skill_type = "buff"
            priority = 60
        else:
            skill_type = "damage"
            priority = 80

        effect_power = 0.0
        for e in (row.effects or []):
            try:
                effect_power = max(effect_power, float(e.effect_value or 0.0))
            except Exception:
                continue

        catalog = row.catalog_entry
        cooldown = float(row.cooldown_value or (catalog.cooldown_base if catalog else 0.0) or 0.0)
        power = float(row.power_value or effect_power or (catalog.power_base if catalog else 0.0) or 0.0)
        target_type = "single"
        if catalog and getattr(catalog, "target_type", None) is not None:
            raw_target = catalog.target_type
            target_type = str(raw_target.value if hasattr(raw_target, "value") else raw_target).lower()

        sim_skills.append(
            SimSkill(
                id=int(row.id),
                type=skill_type,
                power=max(0.0, power),
                cooldown=max(0.0, cooldown),
                target_type=target_type,
                priority=priority,
            )
        )

    perks_q = await db.execute(
        select(HeroPerk, Perk)
        .join(Perk, Perk.id == HeroPerk.perk_id)
        .where(HeroPerk.hero_id == hero.id, HeroPerk.is_active == True)
    )
    sim_perks: List[SimPerk] = []
    for hp_link, perk_row in perks_q.all():
        mods = perk_row.modifiers if isinstance(perk_row.modifiers, dict) else {}
        payload = hp_link.payload_json
        if payload:
            try:
                payload_obj = json.loads(payload)
                if isinstance(payload_obj, dict):
                    merged = dict(mods)
                    merged.update(payload_obj)
                    mods = merged
            except Exception:
                pass
        level = max(1, int(hp_link.level or 1))
        if level > 1:
            scaled = {}
            for k, v in mods.items():
                if isinstance(v, (int, float)):
                    scaled[k] = float(v) * float(level)
                else:
                    scaled[k] = v
            mods = scaled
        sim_perks.append(SimPerk(id=int(perk_row.id), passive_modifiers=mods))

    x = -6.0 if team == "a" else 6.0
    z = float(slot_index) * 1.8
    if team == "b":
        z = -z

    return CombatEntity(
        hero_id=hero.id,
        hp=hp,
        max_hp=max_hp,
        attack=attack,
        defense=defense,
        speed=speed,
        skills=sim_skills,
        perks=sim_perks,
        cooldowns={},
        alive=hp > 0,
        team=team,
        user_id=hero.owner_id,
        name=hero.name,
        x=x,
        z=z,
        next_action_t=0.0,
    )


async def _simulate_and_persist(room_id: int) -> None:
    """Run tactical simulation and release a failed, unbound room honestly."""
    try:
        await _simulate_and_persist_inner(room_id)
    except Exception:
        # The inner session may have rolled back after the room's simulating
        # transition was committed. Use a fresh transaction and preserve the
        # original exception; never cancel a completed or durable-owned room.
        try:
            cancelled = False
            async with AsyncSessionLocal() as db:
                room = await execution_planning.lock_room(db, room_id)
                if (room is not None and room.status == BattleRoomStatus.simulating
                        and await execution_planning.binding_for_room(db, room_id) is None):
                    await cleanup_room_terminal_state(db, room,
                        final_status=BattleRoomStatus.cancelled, reason="simulation_error")
                    await db.commit()
                    cancelled = True
            if cancelled:
                await broadcast_room(room_id, {"event": TacticalPlanningEvent.ROOM_CANCELLED, "room_id": room_id})
        except Exception:
            logger.exception("tactical.simulation_failure_cleanup_failed room_id=%s", room_id)
        raise


async def _simulate_and_persist_inner(room_id: int) -> None:
    """Run battle simulation in a dedicated session (safe for asyncio.create_task)."""
    ta_snap: List[int] = []
    tb_snap: List[int] = []
    rounds_done = 0
    authority_decision = resolve_combat_v2_authority_decision(room_id)
    _log_authority_decision(authority_decision, stage="simulation_start")
    combat_v2_mode = authority_decision.effective_mode
    full_authority_started_at = perf_counter() if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY else None
    logger.info("combat_v2.mode room_id=%s mode=%s", room_id, combat_v2_mode.value)
    async with AsyncSessionLocal() as db:
        if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
            existing_result = (
                await db.execute(select(BattleResult).where(BattleResult.room_id == room_id))
            ).scalars().first()
            if existing_result is not None:
                logger.info("combat_v2.full_authority_skip_already_completed room_id=%s", room_id)
                return

        room_chk = await execution_planning.lock_room(db, room_id)
        if await execution_planning.binding_for_room(db, room_id) is not None:
            # A delayed legacy task cannot take ownership of a durable room.
            return
        if (
            combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY
            and room_chk
            and room_chk.status in (BattleRoomStatus.completed, BattleRoomStatus.cancelled)
        ):
            return
        if (
            not room_chk
            or not room_chk.team_b_ids
            or not (room_chk.team_a_hero_ids or [])
            or not (room_chk.team_b_hero_ids or [])
        ):
            return
        if room_chk.status != BattleRoomStatus.planning:
            return
        cap = _room_capacity(room_chk)
        if len(list(room_chk.team_a_hero_ids or [])) != cap or len(list(room_chk.team_b_hero_ids or [])) != cap:
            return
        # A queued background task is not authority: a withdrawal or a roster
        # change could have committed after the task was scheduled.
        if not await arena_authorized(db, room_chk):
            return

        upd = await db.execute(
            update(BattleRoom)
            .where(
                BattleRoom.id == room_id,
                BattleRoom.status == BattleRoomStatus.planning,
            )
            .values(started_at=_utcnow_naive(), status=BattleRoomStatus.simulating, state_version=BattleRoom.state_version + 1)
        )
        if upd.rowcount == 0:
            await db.rollback()
            return
        await db.commit()

        # Deterministic betting lock: room leaves "planning" → betting closes.
        try:
            svc = BettingService(db)
            market = await svc.get_market_by_match("tactical_room", str(room_id))
            if market and market.status.value == "open":
                await svc.lock_market(market.id)
        except Exception:
            # Betting must never break battle simulation.
            logger.exception("tactical.betting_lock_failed room_id=%s", room_id)

        room = await db.get(BattleRoom, room_id)
        if not room:
            return

        prepared_manifest = None
        if combat_v2_mode in (
            CombatV2AuthorityMode.PREPARE_ONLY,
            CombatV2AuthorityMode.DUAL_RUN_COMPARE,
            CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK,
            CombatV2AuthorityMode.FULL_AUTHORITY,
        ):
            if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
                try:
                    prepared_manifest = await CombatV2RoomBridge(db).prepare_room_battle(room_id)
                except Exception as exc:
                    _log_combat_v2_full_authority_failure(
                        room_id,
                        stage="prepare",
                        error=exc,
                        include_traceback=True,
                    )
                    raise
                if getattr(prepared_manifest, "initial_state", None) is None:
                    error = RuntimeError("Combat V2 prepared manifest missing initial_state.")
                    _log_combat_v2_full_authority_failure(
                        room_id,
                        stage="prepare",
                        error=error,
                    )
                    raise error
                logger.info(
                    "combat_v2.prepared room_id=%s battle_uuid=%s",
                    room_id,
                    prepared_manifest.battle_uuid,
                )
                await _log_combat_v2_manifest_row_status(
                    db,
                    room_id=room_id,
                    battle_uuid=prepared_manifest.battle_uuid,
                    stage="prepared",
                )
            else:
                try:
                    async with db.begin_nested():
                        prepared_manifest = await CombatV2RoomBridge(db).prepare_room_battle(room_id)
                    logger.info(
                        "combat_v2.prepared room_id=%s battle_uuid=%s",
                        room_id,
                        prepared_manifest.battle_uuid,
                    )
                    await _log_combat_v2_manifest_row_status(
                        db,
                        room_id=room_id,
                        battle_uuid=prepared_manifest.battle_uuid,
                        stage="prepared",
                    )
                except Exception:
                    logger.exception("combat_v2.prepare_failed room_id=%s", room_id)
        else:
            logger.info(
                "combat_v2.prepare_skipped room_id=%s mode=%s reason=mode_not_enabled",
                room_id,
                combat_v2_mode.value,
            )

        if prepared_manifest is not None:
            # Do not keep roster and item locks across WS or simulation.
            # Private profiles and the prepared manifest commit together.
            await db.commit()
        await broadcast_room(
            room_id,
            {
                "event": TacticalPlanningEvent.SIMULATION_STARTED,
                "room_id": room_id,
                "status": BattleRoomStatus.simulating.value,
            },
        )

        team_a_h = [int(x) for x in (room.team_a_hero_ids or [])]
        team_b_h = [int(x) for x in (room.team_b_hero_ids or [])]

        orders_res = await db.execute(
            select(HeroOrder).where(HeroOrder.room_id == room_id)
        )
        orders: Dict[int, HeroOrder] = {o.hero_id: o for o in orders_res.scalars().all()}

        async def load_team(ids: List[int], team: str) -> List[CombatEntity]:
            heroes_res = await db.execute(select(Hero).where(Hero.id.in_(ids)))
            heroes = {h.id: h for h in heroes_res.scalars().all()}
            out: List[CombatEntity] = []
            for idx, hid in enumerate(ids):
                h = heroes.get(int(hid))
                if h is None:
                    continue
                out.append(await _load_combat_hero(db, h, orders.get(h.id), team, idx))
            return out

        team_a = await load_team(team_a_h, "a")
        team_b = await load_team(team_b_h, "b")

        td = {
            "a": normalize_ally_directive(dict(room.team_a_directives or {})),
            "b": normalize_ally_directive(dict(room.team_b_directives or {})),
        }
        ta_snap = list(room.team_a_hero_ids or [])
        tb_snap = list(room.team_b_hero_ids or [])
        hero_names = {h.hero_id: h.name for h in team_a + team_b}
        hero_team = {h.hero_id: "a" for h in team_a}
        hero_team.update({h.hero_id: "b" for h in team_b})
        ensure_captains(room)
        planning_governance = {
            "team_a_captain_user_id": room.team_a_captain_user_id,
            "team_b_captain_user_id": room.team_b_captain_user_id,
            "team_a_plan_version": int(room.team_a_plan_version or 1),
            "team_b_plan_version": int(room.team_b_plan_version or 1),
        }
        battle_log: list[dict[str, Any]]
        completed_battle_result = None
        authoritative_projection = None
        authority_failure_reason: str | None = None
        authority_comparison: dict[str, Any] | None = None
        if combat_v2_mode in (
            CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK,
            CombatV2AuthorityMode.FULL_AUTHORITY,
        ):
            initial_state = getattr(prepared_manifest, "initial_state", None)
            if initial_state is None:
                if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
                    error = RuntimeError("Combat V2 prepared manifest missing initial_state.")
                    _log_combat_v2_full_authority_failure(
                        room_id,
                        stage="prepare",
                        error=error,
                    )
                    raise error
                authority_failure_reason = "prepared_manifest_missing"
                logger.error(
                    "combat_v2.authority_failed room_id=%s reason=%s",
                    room_id,
                    authority_failure_reason,
                )
            else:
                try:
                    logger.info(
                        "combat_v2.completed_persistence_start room_id=%s mode=%s battle_uuid=%s",
                        room_id,
                        combat_v2_mode.value,
                        initial_state.battle_uuid,
                    )
                    completed_battle_result = await CombatV2SimulationPersistenceService(db).run_and_persist(
                        initial_state
                    )
                    completed_manifest_for_log = getattr(completed_battle_result, "completed_manifest", None)
                    battle_uuid_for_log = str(
                        getattr(completed_manifest_for_log, "battle_uuid", initial_state.battle_uuid)
                    )
                    replay_manifest_for_log = getattr(completed_battle_result, "replay_manifest", None)
                    events_for_log = list(getattr(completed_battle_result, "events", []) or [])
                    simulation_result_for_log = getattr(completed_battle_result, "simulation_result", None)
                    logger.info(
                        "combat_v2.completed_persistence_success room_id=%s mode=%s battle_uuid=%s "
                        "manifest_row_id=%s total_events=%s total_ticks=%s",
                        room_id,
                        combat_v2_mode.value,
                        battle_uuid_for_log,
                        getattr(replay_manifest_for_log, "id", None),
                        len(events_for_log),
                        getattr(simulation_result_for_log, "total_ticks", 0),
                    )
                    await _log_combat_v2_manifest_row_status(
                        db,
                        room_id=room_id,
                        battle_uuid=battle_uuid_for_log,
                        stage="completed",
                    )
                except CombatV2ConsistencyError as exc:
                    if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
                        _log_combat_v2_full_authority_failure(
                            room_id,
                            stage="prepare",
                            error=exc,
                            include_traceback=True,
                        )
                        raise
                    authority_failure_reason = "prepared_manifest_invalid"
                    logger.exception(
                        "combat_v2.authority_failed room_id=%s reason=%s",
                        room_id,
                        authority_failure_reason,
                    )
                except CombatV2PersistenceError as exc:
                    if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
                        _log_combat_v2_full_authority_failure(
                            room_id,
                            stage="persist",
                            error=exc,
                            include_traceback=True,
                        )
                        raise
                    authority_failure_reason = "combat_v2_persistence_failed"
                    logger.exception(
                        "combat_v2.authority_failed room_id=%s reason=%s",
                        room_id,
                        authority_failure_reason,
                    )
                except Exception as exc:
                    if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
                        _log_combat_v2_full_authority_failure(
                            room_id,
                            stage="run",
                            error=exc,
                            include_traceback=True,
                        )
                        raise
                    authority_failure_reason = "combat_v2_run_failed"
                    logger.exception(
                        "combat_v2.authority_failed room_id=%s reason=%s",
                        room_id,
                        authority_failure_reason,
                    )
                else:
                    try:
                        authoritative_projection = project_completed_battle_result(
                            initial_state=initial_state,
                            completed_result=completed_battle_result,
                            hero_names=hero_names,
                            hero_team=hero_team,
                            team_directives=td,
                            planning_governance=planning_governance,
                        )
                    except Exception as exc:
                        if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
                            _log_combat_v2_full_authority_failure(
                                room_id,
                                stage="projection",
                                error=exc,
                                include_traceback=True,
                            )
                            raise
                        authority_failure_reason = "projection_failed"
                        logger.exception(
                            "combat_v2.authority_failed room_id=%s reason=%s",
                            room_id,
                            authority_failure_reason,
                        )

            if authority_failure_reason is not None:
                if authority_decision.fallback_allowed:
                    logger.warning(
                        "combat_v2.authority_fallback room_id=%s reason=%s requested_mode=%s effective_mode=%s "
                        "actual_engine=legacy replay_state=not_completed",
                        room_id,
                        authority_failure_reason,
                        authority_decision.requested_mode,
                        authority_decision.effective_mode.value,
                    )
                else:
                    raise RuntimeError(
                        f"Combat V2 authority failed before room completion: {authority_failure_reason}"
                    )
        elif combat_v2_mode == CombatV2AuthorityMode.PREPARE_ONLY:
            battle_uuid = getattr(prepared_manifest, "battle_uuid", "")
            logger.info(
                "combat_v2.completed_persistence_skipped room_id=%s mode=%s battle_uuid=%s reason=prepare_only",
                room_id,
                combat_v2_mode.value,
                battle_uuid,
            )

        if authoritative_projection is not None:
            winner = authoritative_projection.winner_team
            rounds_done = int(authoritative_projection.rounds_done or 0)
            battle_log = list(authoritative_projection.battle_log)
            markers = list(authoritative_projection.tactical_markers)
            hero_names = dict(authoritative_projection.hero_names)
            hero_team = dict(authoritative_projection.hero_team)
            td = {
                "a": dict(authoritative_projection.team_directive_a),
                "b": dict(authoritative_projection.team_directive_b),
            }
            planning_governance = dict(authoritative_projection.planning_governance)
            logger.info(
                "combat_v2.authority_applied room_id=%s battle_uuid=%s winner_team=%s",
                room_id,
                authoritative_projection.battle_uuid,
                winner,
            )
        elif combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
            error = RuntimeError("Combat V2 full authority projection result is missing.")
            _log_combat_v2_full_authority_failure(
                room_id,
                stage="projection",
                error=error,
            )
            raise error
        else:
            sim_result = TacticalBattleSimulationEngine(
                team_a,
                team_b,
                room_id=room_id,
            ).run()
            winner = sim_result["winner_team"]
            rounds_done = int(sim_result.get("rounds") or 0)
            battle_log = list(sim_result["log"])
            markers = sim_result.get("tactical_markers")

        if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
            try:
                if db.in_transaction():
                    await db.commit()
            except Exception as exc:
                await db.rollback()
                _log_combat_v2_full_authority_failure(
                    room_id,
                    stage="persist",
                    error=exc,
                    include_traceback=True,
                )
                raise
            try:
                wrote_result, rewards = await _write_full_authority_compatibility_result(
                    room_id=room_id,
                    authority_decision=authority_decision,
                    battle_uuid=authoritative_projection.battle_uuid,
                    persistence_invariant_verified=isinstance(
                        completed_battle_result,
                        CompletedBattlePersistenceResult,
                    ),
                    winner=winner,
                    battle_log=battle_log,
                    rounds_done=rounds_done,
                    team_directives=td,
                    hero_names=hero_names,
                    hero_team=hero_team,
                    markers=markers,
                    planning_governance=planning_governance,
                    final_combat=(initial_state, getattr(completed_battle_result, "events", None)),
                )
                if not wrote_result:
                    return
            except Exception as exc:
                await db.rollback()
                _log_combat_v2_full_authority_failure(
                    room_id,
                    stage="write",
                    error=exc,
                    include_traceback=True,
                )
                raise
        else:
            dist = RewardDistributor(db)
            rewards = await _distribute_pvp_rewards(
                dist, room_id=room_id, commit=False, winner_team=winner,
                team_a_ids=list(room.team_a_ids or []),
                team_b_ids=list(room.team_b_ids or []),
            )

            tactical_recap = build_tactical_recap(
                battle_log=battle_log,
                winner_team=winner,
                rounds_played=rounds_done,
                team_directive_a=td["a"],
                team_directive_b=td["b"],
                hero_names=hero_names,
                hero_team=hero_team,
                tactical_markers=markers if isinstance(markers, list) else None,
                planning_governance=planning_governance,
            )
            replay_state = "not_generated"
            if combat_v2_mode == CombatV2AuthorityMode.PREPARE_ONLY:
                replay_state = "prepared" if prepared_manifest is not None else "not_generated"
            elif combat_v2_mode == CombatV2AuthorityMode.DUAL_RUN_COMPARE:
                replay_state = "pending_comparison"
            elif combat_v2_mode == CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK:
                replay_state = "not_completed_fallback" if authority_failure_reason else "not_generated"
            tactical_recap["authority"] = _authority_result_metadata(
                authority_decision,
                actual_engine="legacy",
                replay_state=replay_state,
                battle_uuid=getattr(prepared_manifest, "battle_uuid", None),
                fallback_reason=authority_failure_reason,
            )

            result = BattleResult(
                room_id=room_id,
                winner_team=winner,
                battle_log=battle_log,
                tactical_recap=tactical_recap,
                rewards={str(k): v for k, v in rewards.items()},
            )
            db.add(result)
            from app.services.notification import NotificationService
            await NotificationService.record_battle_result(db, room, result)
            from app.services import hero_hp
            if authoritative_projection is not None:
                await hero_hp.record_combat(db, initial_state, getattr(completed_battle_result, "events", None))
            else:
                await hero_hp.record(db, {int(e.hero_id): (int(e.hp), int(e.max_hp)) for e in team_a + team_b})
            await cleanup_room_terminal_state(
                db,
                room,
                final_status=BattleRoomStatus.completed,
                reason="simulation_completed",
            )
            await db.commit()

        if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
            simulation_result = completed_battle_result.simulation_result
            duration_ms = int((perf_counter() - float(full_authority_started_at or perf_counter())) * 1000)
            logger.info(
                "combat_v2.full_authority_success room_id=%s battle_uuid=%s winner_team=%s "
                "total_ticks=%s total_events=%s duration_ms=%s",
                room_id,
                authoritative_projection.battle_uuid,
                winner,
                simulation_result.total_ticks,
                simulation_result.total_events,
                duration_ms,
            )

        if combat_v2_mode == CombatV2AuthorityMode.DUAL_RUN_COMPARE:
            try:
                compare_result = await CombatV2DualRunCompareService(db).run_for_room(
                    room_id=room_id,
                    legacy_winner_team=winner,
                    legacy_battle_log_length=len(list(battle_log or [])),
                )
                authority_comparison = {
                    "attempted": compare_result.attempted,
                    "compare_match": compare_result.compare_match,
                    "mismatch_fields": list(compare_result.mismatch_fields),
                    "persisted_completed": compare_result.persisted_completed,
                    "error": compare_result.error,
                }
                _log_combat_v2_dual_run_compare_result(compare_result)
            except Exception:
                logger.exception("combat_v2.dual_run_compare_unhandled room_id=%s", room_id)
                authority_comparison = {
                    "attempted": True,
                    "compare_match": None,
                    "mismatch_fields": [],
                    "persisted_completed": False,
                    "error": "dual_run_compare_unhandled",
                }
            if 'result' in locals() and isinstance(getattr(result, "tactical_recap", None), dict):
                result.tactical_recap["authority"]["comparison"] = authority_comparison
                result.tactical_recap["authority"]["replay_manifest_state"] = (
                    "completed" if authority_comparison.get("persisted_completed") else "prepared"
                )
                await db.commit()

        # Settle betting market (if any) against authoritative winner team.
        try:
            if combat_v2_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
                async with AsyncSessionLocal() as betting_db:
                    await _settle_tactical_room_betting_market(
                        betting_db,
                        room_id=room_id,
                        winner=winner,
                    )
            else:
                await _settle_tactical_room_betting_market(
                    db,
                    room_id=room_id,
                    winner=winner,
                )
        except Exception:
            logger.exception("tactical.betting_settle_failed room_id=%s", room_id)

        await apply_trust_after_pvp_battle(
            ta_snap,
            tb_snap,
            rounds_done,
            room_id=room_id,
        )

        _tactical_log("simulation_finish", room_id=room_id, winner_team=winner)
        await broadcast_room(
            room_id,
            {
                "event": TacticalPlanningEvent.BATTLE_COMPLETE,
                "winner_team": winner,
                "room_status": BattleRoomStatus.completed.value,
                "rewards": {str(k): v for k, v in rewards.items()},
            },
        )


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.post("/create", summary="Create a battle room (team A)")
@router.post("/create/", include_in_schema=False)
async def create_room(
    body: CreateRoomIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
    request: Request = None,
):
    user_id = user["user_id"]
    team_size = _team_size_for_mode(body.mode)
    policy = execution_planning.policy_from_request(request, body.mode)
    require_supported(body.arena_approach, policy.enabled)
    # Optional initial roster: allow empty create → enter room first, assign heroes inside room.
    heroes: List[Hero] = []
    if body.hero_ids:
        await execution_planning.lock_heroes(db, body.hero_ids)
        if len(body.hero_ids) > team_size:
            raise HTTPException(400, f"{body.mode.value} room allows up to {team_size} heroes per side")
        res = await db.execute(
            select(Hero).where(
                Hero.id.in_(body.hero_ids),
                Hero.owner_id == user_id,
            )
        )
        heroes = list(res.scalars().all())
        if len(heroes) != len(body.hero_ids):
            raise HTTPException(400, "Invalid hero selection")
        for h in heroes:
            require_owner_epoch(h, body.expected_owner_epochs.get(h.id))
            await validate_hero_for_combat_engagement(db, h)

    room = BattleRoom(
        creator_id=user_id,
        mode=body.mode,
        team_a_ids=[user_id],
        team_b_ids=[],
        team_a_hero_ids=list(body.hero_ids),
        team_b_hero_ids=[],
        team_a_directives={},
        team_b_directives={},
        team_a_captain_user_id=user_id,
        team_b_captain_user_id=None,
        team_a_plan_version=1,
        team_b_plan_version=1,
        team_a_directive_proposal=None,
        team_b_directive_proposal=None,
        ready_a=[],
        ready_b=[],
    )
    db.add(room)
    if policy.enabled:
        await db.flush()
        await execution_planning.bind_room(db, room, policy)
        await apply_approach(db, room.id, user_id, body.hero_ids, body.arena_approach)
    await db.commit()
    await db.refresh(room)
    _tactical_log("room_created", room_id=room.id, creator_id=user_id, status=room.status.value)
    return await _enriched_room_payload(db, room, user_id)


@router.post("/{room_id}/join", summary="Join a room as team B")
@router.post("/{room_id}/join/", include_in_schema=False)
async def join_room(
    room_id: int,
    body: JoinRoomIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
    request: Request = None,
):
    user_id = user["user_id"]
    room = await execution_planning.lock_room(db, room_id)
    if not room:
        raise HTTPException(404, "Room not available")
    if user_id in (room.team_b_ids or []):
        if room.status == BattleRoomStatus.cancelled or list(room.team_b_hero_ids or []) != body.hero_ids:
            raise HTTPException(409, detail={"code": "ARENA_JOIN_CONFLICT"})
        return await _confirmed_duplicate(db, room, user_id, body)
    if room.status != BattleRoomStatus.waiting:
        raise HTTPException(404, "Room not available")
    await execution_planning.require_planning_mutable(db, room)
    require_supported(body.arena_approach, execution_planning.policy_from_request(request, room.mode).enabled)
    if user_id in room.team_a_ids:
        raise HTTPException(400, "Already in team A")
    if room.team_b_ids:
        raise HTTPException(409, "Another player already joined this room")

    heroes: List[Hero] = []
    if body.hero_ids:
        await execution_planning.lock_heroes(db, body.hero_ids)
        cap = _room_capacity(room)
        if len(body.hero_ids) > cap:
            raise HTTPException(400, f"{room.mode.value} room allows up to {cap} heroes per side")
        res = await db.execute(
            select(Hero).where(
                Hero.id.in_(body.hero_ids),
                Hero.owner_id == user_id,
            )
        )
        heroes = list(res.scalars().all())
        if len(heroes) != len(body.hero_ids):
            raise HTTPException(400, "Invalid hero selection")
        for h in heroes:
            require_owner_epoch(h, body.expected_owner_epochs.get(h.id))
            await validate_hero_for_combat_engagement(db, h)

    room.team_b_ids = [user_id]
    room.team_b_hero_ids = list(body.hero_ids)
    room.team_b_captain_user_id = user_id
    entered_planning = _try_enter_planning(room)
    await apply_approach(db, room.id, user_id, body.hero_ids, body.arena_approach)
    await db.flush()
    automatic_legacy_start = await _admit_automatic_duel(db, room, request)
    await db.commit()
    execution_planning.wakeup_after_commit(request)
    if automatic_legacy_start:
        asyncio.create_task(_simulate_and_persist(room_id))
    await db.refresh(room)

    # Create (idempotent) betting market for this tactical room.
    # For 1v1 (no planning countdown), skip market creation here to avoid a meaningless locks_at.
    if (room.status == BattleRoomStatus.planning and room.planning_ends_at is not None
            and await execution_planning.binding_for_room(db, room_id) is None):
        try:
            svc = BettingService(db)
            await svc.create_market("tactical_room", str(room_id), locks_at=room.planning_ends_at)
        except Exception:
            logger.exception("tactical.betting_market_create_failed room_id=%s", room_id)
    _tactical_log("planning_room_joined", room_id=room_id, user_id=user_id, status=room.status.value)
    await broadcast_room(
        room_id,
        {"event": TacticalPlanningEvent.PLAYER_JOINED, "room_id": room_id, "user_id": user_id},
    )
    if entered_planning and room.status == BattleRoomStatus.planning:
        await emit_planning_session_started(room_id)
        schedule_planning_deadline(room_id)
    return await _enriched_room_payload(db, room, user_id)


async def _confirmed_duplicate(db, room, user_id, body):
    """Replay the same commitment without reopening readiness or writing orders."""
    for hero_id in body.hero_ids:
        hero = await db.get(Hero, hero_id, populate_existing=True)
        if hero is None or hero.owner_id != user_id:
            raise HTTPException(409, detail={"code": "ARENA_JOIN_CONFLICT"})
        require_owner_epoch(hero, body.expected_owner_epochs.get(hero_id))
    payload = await _enriched_room_payload(db, room, user_id)
    if body.arena_approach and any(
        payload["arena_approaches"].get(str(h), "pressure") != body.arena_approach for h in body.hero_ids
    ):
        raise HTTPException(409, detail={"code": "ARENA_ORDER_FROZEN"})
    return payload


@router.post("/{room_id}/heroes", summary="Set viewer team hero roster (in-room assignment)")
@router.post("/{room_id}/heroes/", include_in_schema=False)
async def set_team_heroes(
    room_id: int,
    body: SetTeamHeroesIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
    request: Request = None,
):
    user_id = int(user["user_id"])
    room = await execution_planning.lock_room(db, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    team = viewer_team(room, user_id)
    if team is None:
        raise HTTPException(403, "Not in this room")
    existing_ids = list(getattr(room, f"team_{team}_hero_ids") or [])
    if room.mode == BattleRoomMode.one_v_one and existing_ids:
        if existing_ids == list(body.hero_ids):
            return await _confirmed_duplicate(db, room, user_id, body)
        raise HTTPException(409, "Hero already committed. Explicitly withdraw before changing it.")
    await execution_planning.require_planning_mutable(db, room)
    require_supported(body.arena_approach, execution_planning.policy_from_request(request, room.mode).enabled)
    entered_planning = False
    if room.status == BattleRoomStatus.waiting:
        entered_planning = _try_enter_planning(room)
    if room.status != BattleRoomStatus.planning and not (room.mode == BattleRoomMode.one_v_one and room.status == BattleRoomStatus.waiting):
        raise HTTPException(400, "Room not in planning phase")
    team = viewer_team(room, user_id)
    if team is None:
        raise HTTPException(403, "Not in this room")

    # Validate ownership + engagement eligibility for all provided heroes.
    hero_ids = list(body.hero_ids)
    if any(h <= 0 for h in hero_ids):
        raise HTTPException(400, "Invalid hero selection")
    cap = _room_capacity(room)
    if len(hero_ids) != len(set(hero_ids)):
        raise HTTPException(400, "Duplicate hero in roster")
    if room.mode == BattleRoomMode.one_v_one and len(hero_ids) != 1:
        raise HTTPException(400, "Commit exactly one hero")
    if len(hero_ids) > cap:
        raise HTTPException(400, f"{room.mode.value} room allows up to {cap} heroes per side")
    _tactical_log(
        "set_team_heroes_request",
        user_id=user_id,
        room_id=room_id,
        team=team,
        incoming_hero_ids=list(hero_ids),
        roster_team_a=list(room.team_a_hero_ids or []),
        roster_team_b=list(room.team_b_hero_ids or []),
    )
    if hero_ids:
        await execution_planning.lock_heroes(db, hero_ids)
        res = await db.execute(
            select(Hero).where(Hero.id.in_(hero_ids), Hero.owner_id == user_id)
        )
        heroes = list(res.scalars().all())
        if len(heroes) != len(set(hero_ids)):
            raise HTTPException(400, "Invalid hero selection")
        for idx, h in enumerate(heroes):
            try:
                require_owner_epoch(h, body.expected_owner_epochs.get(h.id))
                await validate_hero_for_combat_engagement(
                    db, h, allow_tactical_room_id=room_id
                )
                await validate_hero_for_room_member_actions(db, h, room_id)
            except HTTPException as exc:
                _tactical_log(
                    "set_team_heroes_reject",
                    user_id=user_id,
                    room_id=room_id,
                    team=team,
                    hero_id=int(h.id),
                    slot_index=idx,
                    detail=repr(exc.detail),
                )
                raise

    if room.mode == BattleRoomMode.five_v_five:
        _ensure_planning_edits_allowed(room)
    order_changed = await apply_approach(db, room.id, user_id, hero_ids, body.arena_approach, replace=True)
    if room.mode == BattleRoomMode.five_v_five and existing_ids == hero_ids and not entered_planning:
        if not order_changed:
            return await _enriched_room_payload(db, room, user_id)
        bump_active_plan_version_and_clear_ready(room, team)
    # A different lineup invalidates every consent (including A→B→A).
    if room.mode == BattleRoomMode.five_v_five and existing_ids != hero_ids:
        for side in ("a", "b"):
            bump_active_plan_version_and_clear_ready(room, side)
    # Apply to viewer team.
    if team == "a":
        room.team_a_hero_ids = hero_ids
        room.ready_a = []
    elif team == "b":
        room.team_b_hero_ids = hero_ids
        room.ready_b = []

    # Remove any orders for heroes no longer in roster (prevents stale order errors).
    roster = {int(x) for x in (room.team_a_hero_ids or []) + (room.team_b_hero_ids or [])}
    if roster:
        await db.execute(
            delete(HeroOrder).where(
                HeroOrder.room_id == room_id,
                ~HeroOrder.hero_id.in_(roster),
            )
        )
    else:
        await db.execute(delete(HeroOrder).where(HeroOrder.room_id == room_id))

    await db.flush()
    automatic_legacy_start = await _admit_automatic_duel(db, room, request)
    await db.commit()
    execution_planning.wakeup_after_commit(request)
    if automatic_legacy_start:
        asyncio.create_task(_simulate_and_persist(room_id))
    await db.refresh(room)

    if entered_planning and room.planning_ends_at is not None:
        if await execution_planning.binding_for_room(db, room_id) is None:
            try:
                svc = BettingService(db)
                await svc.create_market("tactical_room", str(room_id), locks_at=room.planning_ends_at)
            except Exception:
                logger.exception("tactical.betting_market_create_failed room_id=%s", room_id)
            schedule_planning_deadline(room_id)
        await emit_planning_session_started(room_id)

    applied = (
        list(room.team_a_hero_ids or [])
        if team == "a"
        else list(room.team_b_hero_ids or [])
    )
    _tactical_log(
        "set_team_heroes_ok",
        user_id=user_id,
        room_id=room_id,
        team=team,
        applied_hero_ids=applied,
        slot_count=len(applied),
    )
    await broadcast_room(room_id, {"event": TacticalPlanningEvent.ROSTER_UPDATED, "room_id": room_id})
    return await _enriched_room_payload(db, room, user_id)


@router.post("/{room_id}/order", summary="Submit or update a hero order")
async def submit_order(
    room_id: int,
    body: HeroOrderIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    user_id = user["user_id"]
    room = await _locked_mutable_room(db, room_id)
    if room and room.mode == BattleRoomMode.one_v_one:
        raise HTTPException(409, "1v1 starts automatically after hero commitment")
    if not room or room.status != BattleRoomStatus.planning:
        raise HTTPException(400, "Room not in planning phase")
    if user_id not in room.team_a_ids + room.team_b_ids:
        raise HTTPException(403, "Not in this room")

    _ensure_planning_edits_allowed(room)

    roster = {int(x) for x in (room.team_a_hero_ids or []) + (room.team_b_hero_ids or [])}
    if body.hero_id not in roster:
        raise HTTPException(400, "Hero is not part of this room roster")

    # Verify hero ownership
    hero = await db.get(Hero, body.hero_id)
    if not hero or hero.owner_id != user_id:
        raise HTTPException(403, "Hero not yours")
    await validate_hero_for_room_member_actions(db, hero, room_id)

    # Upsert order
    res = await db.execute(
        select(HeroOrder).where(
            HeroOrder.room_id == room_id, HeroOrder.hero_id == body.hero_id
        )
    )
    order = res.scalars().first()
    team = viewer_team(room, int(user_id))
    require_order_preconditions(room, team, order, body.expected_order_version, body.expected_plan_version)
    validate_order_target(body.primary_target, roster, {row["id"] for row in TARGET_RULE_PRESETS})
    if order is None:
        order = HeroOrder(room_id=room_id, user_id=user_id, hero_id=body.hero_id)
        db.add(order)

    order.stance           = body.stance
    order.primary_action   = body.primary_action
    order.primary_target   = body.primary_target
    order.fallback_rule    = body.fallback_rule
    order.reactive_trigger = body.reactive_trigger
    if room.mode == BattleRoomMode.five_v_five:
        # Consent tokens include the plan revision, not state_version. An
        # already-sent Ready must not accept a newly edited hero order.
        bump_active_plan_version_and_clear_ready(room, team)
    await db.commit()
    await db.refresh(room)

    order_dict = order_public_fields(order)
    order_dict["plan_version"] = active_plan_version(room, team)
    payload = {
        "event": TacticalPlanningEvent.ORDER_UPDATED,
        "room_id": room_id,
        "order": order_dict,
    }
    payload.update(_timer_fields(room))
    await broadcast_team(room_id, team, payload)
    await broadcast_team(room_id, "b" if team == "a" else "a", {
        **payload, "order": {"hero_id": body.hero_id, "stance": order_dict["stance"]}})
    return order_dict


@router.post("/{room_id}/directive", summary="Captain: active plan. Teammate: submit proposal.")
async def set_directive(
    room_id: int,
    body: DirectiveIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    user_id = user["user_id"]
    room = await _locked_mutable_room(db, room_id)
    if room and room.mode == BattleRoomMode.one_v_one:
        raise HTTPException(409, "1v1 starts automatically after hero commitment")
    if not room or room.status != BattleRoomStatus.planning:
        raise HTTPException(400, "Room not in planning phase")

    if user_id in (room.team_a_ids or []):
        prev = dict(room.team_a_directives or {})
        team_code = "a"
    elif user_id in (room.team_b_ids or []):
        prev = dict(room.team_b_directives or {})
        team_code = "b"
    else:
        raise HTTPException(403, "Not in this room")

    _ensure_planning_edits_allowed(room)
    ensure_captains(room)

    directive_in = body.model_dump(exclude_none=True)
    validate_directive_references(directive_in, room, team_code)
    merged = merge_directive_payload(prev, directive_in, user_id)

    if is_captain(room, user_id, team_code):
        if team_code == "a":
            room.team_a_directives = merged
            room.team_a_directive_proposal = None
        else:
            room.team_b_directives = merged
            room.team_b_directive_proposal = None
        new_v, _prev_v = bump_active_plan_version_and_clear_ready(room, team_code)
        _tactical_log(
            "directive_updated",
            room_id=room_id,
            team=team_code,
            user_id=user_id,
            role="captain",
            plan_version=new_v,
            keys=",".join(sorted(merged.keys())),
        )
        await db.commit()
        await db.refresh(room)
        d_payload: Dict[str, Any] = {
            "event": TacticalPlanningEvent.DIRECTIVE_UPDATED,
            "room_id": room_id,
            "team": team_code,
            "directive": merged,
            "plan_version": new_v,
            "ready_cleared": True,
            "ready_a": list(room.ready_a or []),
            "ready_b": list(room.ready_b or []),
        }
        d_payload.update(_timer_fields(room))
        await broadcast_room(room_id, d_payload)
        await broadcast_room(
            room_id,
            {
                "event": TacticalPlanningEvent.PLAN_VERSION_CHANGED,
                "room_id": room_id,
                "team": team_code,
                "plan_version": new_v,
                "ready_cleared": True,
            },
        )
        await broadcast_room(
            room_id,
            {
                "event": TacticalPlanningEvent.READY_STALE,
                "room_id": room_id,
                "team": team_code,
                "reason": "plan_version_changed",
                "ready_a": list(room.ready_a or []),
                "ready_b": list(room.ready_b or []),
            },
        )
        return {"ok": True, "active": True, "plan_version": new_v}

    prop = proposal_dict(merged, user_id)
    if team_code == "a":
        room.team_a_directive_proposal = prop
    else:
        room.team_b_directive_proposal = prop
    _tactical_log(
        "directive_proposed",
        room_id=room_id,
        team=team_code,
        user_id=user_id,
        keys=",".join(sorted(merged.keys())),
    )
    await db.commit()
    await db.refresh(room)
    p_msg = {
        "event": TacticalPlanningEvent.DIRECTIVE_PROPOSED,
        "room_id": room_id,
        "team": team_code,
        "proposer_id": user_id,
        "proposal": prop,
    }
    p_msg.update(_timer_fields(room))
    await broadcast_team(room_id, team_code, p_msg)
    return {"ok": True, "proposal_submitted": True}


@router.post("/{room_id}/directive/proposal/accept", summary="Captain: apply pending proposal as active plan")
async def accept_directive_proposal(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    user_id = user["user_id"]
    room = await _locked_mutable_room(db, room_id)
    if room and room.mode == BattleRoomMode.one_v_one:
        raise HTTPException(409, "1v1 starts automatically after hero commitment")
    if not room or room.status != BattleRoomStatus.planning:
        raise HTTPException(400, "Room not in planning phase")
    if user_id in (room.team_a_ids or []):
        team_code = "a"
        prop_raw = room.team_a_directive_proposal
    elif user_id in (room.team_b_ids or []):
        team_code = "b"
        prop_raw = room.team_b_directive_proposal
    else:
        raise HTTPException(403, "Not in this room")
    if not is_captain(room, user_id, team_code):
        raise HTTPException(403, "Only the team captain can accept proposals")
    _ensure_planning_edits_allowed(room)
    ensure_captains(room)
    if not isinstance(prop_raw, dict) or not isinstance(prop_raw.get("directive"), dict):
        raise HTTPException(400, "No pending proposal to accept")
    active = normalize_ally_directive(dict(prop_raw["directive"]))
    meta = dict(active.get("meta") or {})
    meta["accepted_by_captain_user_id"] = user_id
    meta["accepted_at"] = _utcnow_iso_z()
    active["meta"] = meta
    if team_code == "a":
        room.team_a_directives = active
        room.team_a_directive_proposal = None
    else:
        room.team_b_directives = active
        room.team_b_directive_proposal = None
    new_v, _ = bump_active_plan_version_and_clear_ready(room, team_code)
    await db.commit()
    await db.refresh(room)
    msg = {
        "event": TacticalPlanningEvent.DIRECTIVE_PROPOSAL_ACCEPTED,
        "room_id": room_id,
        "team": team_code,
        "directive": active,
        "plan_version": new_v,
        "ready_a": list(room.ready_a or []),
        "ready_b": list(room.ready_b or []),
    }
    msg.update(_timer_fields(room))
    await broadcast_room(room_id, msg)
    await broadcast_room(
        room_id,
        {
            "event": TacticalPlanningEvent.PLAN_VERSION_CHANGED,
            "room_id": room_id,
            "team": team_code,
            "plan_version": new_v,
            "ready_cleared": True,
        },
    )
    await broadcast_room(
        room_id,
        {
            "event": TacticalPlanningEvent.READY_STALE,
            "room_id": room_id,
            "team": team_code,
            "reason": "plan_version_changed",
            "ready_a": list(room.ready_a or []),
            "ready_b": list(room.ready_b or []),
        },
    )
    return {"ok": True, "plan_version": new_v}


@router.post("/{room_id}/directive/proposal/reject", summary="Captain: discard pending proposal")
async def reject_directive_proposal(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    user_id = user["user_id"]
    room = await _locked_mutable_room(db, room_id)
    if room and room.mode == BattleRoomMode.one_v_one:
        raise HTTPException(409, "1v1 starts automatically after hero commitment")
    if not room or room.status != BattleRoomStatus.planning:
        raise HTTPException(400, "Room not in planning phase")
    if user_id in (room.team_a_ids or []):
        team_code = "a"
    elif user_id in (room.team_b_ids or []):
        team_code = "b"
    else:
        raise HTTPException(403, "Not in this room")
    if not is_captain(room, user_id, team_code):
        raise HTTPException(403, "Only the team captain can reject proposals")
    _ensure_planning_edits_allowed(room)
    ensure_captains(room)
    if team_code == "a":
        room.team_a_directive_proposal = None
    else:
        room.team_b_directive_proposal = None
    await db.commit()
    await db.refresh(room)
    msg = {
        "event": TacticalPlanningEvent.DIRECTIVE_PROPOSAL_REJECTED,
        "room_id": room_id,
        "team": team_code,
    }
    msg.update(_timer_fields(room))
    await broadcast_team(room_id, team_code, msg)
    return {"ok": True}


class ConsentIn(BaseModel):
    consent_token: str | None = Field(default=None, max_length=64)


@router.post("/{room_id}/ready", summary="Mark yourself ready; triggers sim when all ready")
async def mark_ready(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
    request: Request = None,
    body: ConsentIn | None = None,
    intent: str | None = Header(default=None, alias="Idempotency-Key"),
):
    user_id = user["user_id"]
    room = await execution_planning.lock_room(db, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    if room.mode == BattleRoomMode.one_v_one:
        raise HTTPException(409, "1v1 starts automatically after hero commitment")
    if not await accept_arena_vote(db, room, user_id, True, body.consent_token if body else None, intent):
        response = {"ok": True, "ready_a": room.ready_a, "ready_b": room.ready_b}
        current = await execution_planning.room_execution(db, room, user_id)
        if current is not None:
            response["execution"] = current
        return response
    policy = execution_planning.policy_from_request(request, room.mode)
    binding = await execution_planning.binding_for_room(db, room_id)
    if policy.enabled or binding is not None:
        try:
            execution = await execution_planning.mark_ready_locked(db, room, user_id, policy)
            await db.commit()
            execution_planning.wakeup_after_commit(request)
        except execution_planning.ExecutionError as exc:
            await db.rollback()
            status_code = 429 if exc.code in {"QUEUE_FULL", "EXECUTION_QUEUE_FULL", "EXECUTION_ADMISSION_FULL"} else 409
            raise HTTPException(status_code, detail={"code": exc.code, "message": exc.detail}) from exc
        await db.refresh(room)
        event = {"event": TacticalPlanningEvent.PLAYER_READY, "room_id": room_id,
                 "user_id": user_id, "ready_a": room.ready_a, "ready_b": room.ready_b}
        event.update(_timer_fields(room))
        await broadcast_room(room_id, event)
        response = {"ok": True, "ready_a": room.ready_a, "ready_b": room.ready_b}
        if execution is not None:
            response["execution"] = execution
            await execution_planning.publish_execution_status(execution)
        return response
    await db.commit()
    await db.refresh(room)
    _tactical_log(
        "player_ready",
        room_id=room_id,
        user_id=user_id,
        ready_a=len(list(room.ready_a or [])),
        ready_b=len(list(room.ready_b or [])),
    )
    all_a_ready = team_all_members_ready(
        list(room.team_a_ids or []), list(room.ready_a or [])
    )
    all_b_ready = team_all_members_ready(
        list(room.team_b_ids or []), list(room.ready_b or [])
    )
    pr = {
        "event": TacticalPlanningEvent.PLAYER_READY,
        "room_id": room_id,
        "user_id": user_id,
        "ready_a": room.ready_a,
        "ready_b": room.ready_b,
    }
    pr.update(_timer_fields(room))
    await broadcast_room(room_id, pr)

    # Auto-simulate when all members of both teams are ready
    if all_a_ready and all_b_ready and room.team_b_ids:
        cap = _room_capacity(room)
        if len(list(room.team_a_hero_ids or [])) != cap or len(list(room.team_b_hero_ids or [])) != cap:
            # Ready state is allowed per-user, but simulation requires full rosters by mode.
            return {"ok": True, "ready_a": room.ready_a, "ready_b": room.ready_b}
        _tactical_log(
            "battle_started",
            room_id=room_id,
            status_before=room.status.value,
            trigger="both_players_ready",
        )
        asyncio.create_task(_simulate_and_persist(room_id))

    return {"ok": True, "ready_a": room.ready_a, "ready_b": room.ready_b}


@router.get("/", summary="List active battle rooms")
async def list_rooms(
    status: Optional[str] = None,
    mode: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_session),
    _user=Depends(get_current_user_info),
):
    """
    Returns waiting/planning/simulating rooms for lobby usage.
    """
    limit = max(1, min(limit, 100))
    offset = max(0, offset)

    query = select(BattleRoom).order_by(BattleRoom.created_at.desc())
    if mode:
        parsed_mode = _parse_list_rooms_mode_filter(mode)
        if parsed_mode is not None:
            query = query.where(BattleRoom.mode == parsed_mode)
    if status:
        normalized = status.strip().lower()
        allowed = {"waiting", "planning", "simulating", "completed", "cancelled"}
        if normalized in allowed:
            query = query.where(BattleRoom.status == BattleRoomStatus(normalized))
    else:
        query = query.where(BattleRoom.status.in_([
            BattleRoomStatus.waiting,
            BattleRoomStatus.planning,
            BattleRoomStatus.simulating,
        ]))

    # Either player may commit first, so a guest must be able to find a room
    # whose creator is still choosing. Old drafts are abandoned: keep them out.
    query = query.where(or_(BattleRoom.mode != BattleRoomMode.one_v_one,
        func.jsonb_array_length(cast(BattleRoom.team_a_hero_ids, JSONB)) > 0,
        BattleRoom.created_at > _utcnow_naive() - DRAFT_LISTING_AGE))
    query = query.limit(limit).offset(offset)
    result = await db.execute(query)
    rooms = list(result.scalars().all())

    return {
        "items": [_room_dict(r) for r in rooms],
        "limit": limit,
        "offset": offset,
    }


@router.get("/participations", summary="All active participations for this account")
async def active_participations(db: AsyncSession = Depends(get_session), user=Depends(get_current_user_info)):
    user_id = int(user["user_id"])
    rooms = (await db.scalars(select(BattleRoom).where(BattleRoom.status.in_([
        BattleRoomStatus.waiting, BattleRoomStatus.planning, BattleRoomStatus.simulating,
    ])).order_by(BattleRoom.id.desc()))).all()
    return {"items": [await _enriched_room_payload(db, room, user_id) for room in rooms
        if user_id in list(room.team_a_ids or []) + list(room.team_b_ids or [])]}


@router.get("/latest-for-me", summary="Latest completed Arena replay for the signed-in participant")
async def latest_completed_room(db: AsyncSession = Depends(get_session), user=Depends(get_current_user_info)):
    user_id = int(user["user_id"])
    query = select(BattleRoom).join(BattleResult, BattleResult.room_id == BattleRoom.id).where(
        BattleRoom.status == BattleRoomStatus.completed)
    if db.get_bind().dialect.name == "postgresql":
        query = query.where(or_(cast(BattleRoom.team_a_ids, JSONB).contains([user_id]),
                                cast(BattleRoom.team_b_ids, JSONB).contains([user_id]))).limit(1)
    rows = await db.scalars(query.order_by(BattleResult.created_at.desc(), BattleRoom.id.desc()))
    for room in rows:
        if viewer_team(room, user_id) is not None:
            return await _enriched_room_payload(db, room, user_id)
    raise HTTPException(404, "No completed battle room")


@router.get("/pending-for-me", summary="Latest active tactical room for current user")
async def get_pending_room_for_user(
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    user_id = user["user_id"]
    res = await db.execute(
        select(BattleRoom)
        .where(
            BattleRoom.status.in_([
                BattleRoomStatus.waiting,
                BattleRoomStatus.planning,
                BattleRoomStatus.simulating,
            ])
        )
        .order_by(BattleRoom.id.desc())
    )
    for room in res.scalars().all():
        if user_id in (room.team_a_ids or []) + (room.team_b_ids or []):
            return await _enriched_room_payload(db, room, user_id)
    raise HTTPException(404, "No active battle room")


@router.get(
    "/{room_id}",
    summary="Legacy enriched room state",
    description="Returns team lists, hero previews, orders. New tactical/planning screens should use GET /{room_id}/planning instead.",
)
async def get_room(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    return await _enriched_room_payload(db, room, user["user_id"])


@router.get("/{room_id}/execution", summary="Committed execution status for room participants")
async def get_room_execution(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    room = await db.get(BattleRoom, room_id)
    if room is None:
        raise HTTPException(404, "Room not found")
    execution = await execution_planning.room_execution(db, room, user["user_id"])
    if execution is None:
        raise HTTPException(404, detail={"code": "EXECUTION_NOT_SUBMITTED"})
    return execution


@router.post("/{room_id}/cancel-execution", summary="Participant abandons an unclaimed frozen match; refund all tickets")
async def cancel_queued_execution(room_id: int, db: AsyncSession = Depends(get_session), user=Depends(get_current_user_info)):
    from app.services.battle_execution.store import ExecutionStore
    from app.services.battle_execution.contract import ExecutionPolicy, ExecutionError
    binding = await execution_planning.binding_for_room(db, room_id)
    if binding is None or binding.job_id is None:
        raise HTTPException(404, detail={"code":"EXECUTION_NOT_SUBMITTED"})
    try:
        store = ExecutionStore(db, ExecutionPolicy())
        job = await store.cancel_pending(binding.job_id, user_id=user["user_id"])
        await db.commit()
        return await store._status(job)
    except ExecutionError as exc:
        await db.rollback()
        raise HTTPException(403 if exc.code == "EXECUTION_FORBIDDEN" else 409, detail={"code":exc.code})


@router.get(
    "/{room_id}/planning",
    summary="Planning room view (stable schema, redacted enemies)",
)
async def get_planning_room(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    """
    Participant-only. Opponent heroes omit stats/skills/owner; enemy orders are stance-only.

    Example::

        {"schema_version": 1, "viewer_team": "a", "allied_heroes": [...], "enemy_heroes": [...], ...}
    """
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    return await _planning_view_for_user(db, room, user["user_id"])


@router.get(
    "/{room_id}/heroes/{hero_id}/order-options",
    summary="Preset stances, actions, and target hints for planning UI",
)
async def get_hero_order_options(
    room_id: int,
    hero_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    """
    Hero must be on the viewer's team and owned by the viewer.
    Returns enemy/ally hero id lists for pickers (no hidden stats).
    """
    user_id = user["user_id"]
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    if user_id not in (room.team_a_ids or []) + (room.team_b_ids or []):
        raise HTTPException(403, "Not in this room")
    if room.status != BattleRoomStatus.planning:
        raise HTTPException(400, "Room not in planning phase")

    hero = await db.get(Hero, hero_id)
    if not hero or hero.owner_id != user_id:
        raise HTTPException(403, "Hero not yours")
    await validate_hero_for_room_member_actions(db, hero, room_id)

    vt = viewer_team(room, user_id)
    if vt is None:
        raise HTTPException(403, "Not a room participant")
    if hero_team(room, hero_id) != vt:
        raise HTTPException(403, "Hero not on your team")

    if vt == "a":
        enemy_ids = [int(x) for x in (room.team_b_hero_ids or [])]
        ally_ids = [int(x) for x in (room.team_a_hero_ids or [])]
    else:
        enemy_ids = [int(x) for x in (room.team_a_hero_ids or [])]
        ally_ids = [int(x) for x in (room.team_b_hero_ids or [])]

    try:
        payload = build_order_options_payload(room, user_id, hero_id, enemy_ids, ally_ids)
        order = (await db.execute(select(HeroOrder).where(
            HeroOrder.room_id == room_id, HeroOrder.hero_id == hero_id))).scalars().first()
        payload.update(order_version=order_content_version(order),
                       plan_version=active_plan_version(room, vt),
                       current_order=order_public_fields(order) if order is not None else None)
        return payload
    except PermissionError as e:
        raise HTTPException(403, str(e)) from e
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@router.get(
    "/{room_id}/planning/chat/history",
    summary="Team-only planning chat transcript",
)
async def get_team_planning_chat_history(
    room_id: int,
    team: str = Query(..., description="Team channel: a or b"),
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    """
    Permission: caller must be on the same team as ``team``.
    """
    team_norm = team.strip().lower()
    if team_norm not in ("a", "b"):
        raise HTTPException(400, "team must be 'a' or 'b'")

    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    user_id = user["user_id"]
    vt = viewer_team(room, user_id)
    if vt is None:
        raise HTTPException(403, "Not in this room")
    if vt != team_norm:
        raise HTTPException(403, "Cannot read another team's planning chat")

    limit = max(1, min(limit, 200))
    offset = max(0, offset)

    # The seat may have had an earlier guest: their private plans are not shared.
    members = [int(x) for x in getattr(room, f"team_{team_norm}_ids") or []]
    q = (
        select(TeamPlanningChatMessage)
        .where(
            TeamPlanningChatMessage.room_id == room_id,
            TeamPlanningChatMessage.team == team_norm,
            TeamPlanningChatMessage.user_id.in_(members),
        )
        .order_by(TeamPlanningChatMessage.created_at.asc(), TeamPlanningChatMessage.id.asc())
        .offset(offset)
        .limit(limit)
    )
    rows = (await db.execute(q)).scalars().all()
    total = (
        await db.execute(
            select(func.count(TeamPlanningChatMessage.id)).where(
                TeamPlanningChatMessage.room_id == room_id,
                TeamPlanningChatMessage.team == team_norm,
                TeamPlanningChatMessage.user_id.in_(members),
            )
        )
    ).scalar_one()

    sliced = [
        {
            "event": TacticalPlanningEvent.TEAM_PLANNING_CHAT,
            "type": "team_planning_chat",
            "room_id": room_id,
            "team": team_norm,
            "sender_id": int(r.user_id),
            "text": str(r.body or ""),
            "created_at": (r.created_at.isoformat() if r.created_at else _utcnow_naive().isoformat()),
        }
        for r in rows
    ]
    return {
        "team": team_norm,
        "items": sliced,
        "limit": limit,
        "offset": offset,
        "total": int(total or 0),
    }


@router.post("/{room_id}/unready", summary="Clear own ready flag during planning")
async def mark_unready(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
    body: ConsentIn | None = None,
    intent: str | None = Header(default=None, alias="Idempotency-Key"),
):
    user_id = user["user_id"]
    room = await execution_planning.lock_room(db, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    if not await accept_arena_vote(db, room, user_id, False, body.consent_token if body else None, intent):
        return {"ok": True, "ready_a": room.ready_a, "ready_b": room.ready_b}
    await execution_planning.require_planning_mutable(db, room)
    await db.commit()
    await db.refresh(room)
    _tactical_log("player_unready", room_id=room_id, user_id=user_id)
    payload = {
        "event": TacticalPlanningEvent.PLAYER_UNREADY,
        "room_id": room_id,
        "user_id": user_id,
        "ready_a": room.ready_a,
        "ready_b": room.ready_b,
    }
    payload.update(_timer_fields(room))
    await broadcast_room(room_id, payload)
    return {"ok": True, "ready_a": room.ready_a, "ready_b": room.ready_b}


@router.get("/{room_id}/chat/history", summary="Get room chat history")
async def get_room_chat_history(
    room_id: int,
    limit: int = 50,
    offset: int = 0,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    _ensure_room_chat_access(room, user, write=False)

    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    query = (
        select(TacticalRoomChatMessage)
        .where(
            TacticalRoomChatMessage.room_id == room_id,
            TacticalRoomChatMessage.channel_scope == "room",
        )
        .order_by(TacticalRoomChatMessage.created_at.asc(), TacticalRoomChatMessage.id.asc())
        .offset(offset)
        .limit(limit)
    )
    rows = (await db.execute(query)).scalars().all()
    total = (
        await db.execute(
            select(func.count(TacticalRoomChatMessage.id)).where(
                TacticalRoomChatMessage.room_id == room_id,
                TacticalRoomChatMessage.channel_scope == "room",
            )
        )
    ).scalar_one()
    items = [_room_chat_payload(row) for row in rows]
    _tactical_log("room_chat_history", room_id=room_id, user_id=user["user_id"], count=len(items))
    return {
        "items": items,
        "limit": limit,
        "offset": offset,
        "total": int(total or 0),
    }


@router.post("/{room_id}/chat/send", summary="Send room chat message")
@router.post("/{room_id}/chat/message", summary="Send room chat message")
async def post_room_chat_message(
    room_id: int,
    body: RoomChatMessageIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    payload = await persist_room_chat_message(
        db,
        room_id=room_id,
        user=user,
        text=body.text,
    )
    await emit_room_chat_event(room_id, payload)
    return payload


@router.get(
    "/{room_id}/replay-manifest",
    summary="Get Combat V2 replay manifest for a completed room",
    response_model=ReplayManifestResponse,
)
async def get_room_replay_manifest(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    if not _viewer_can_access_room(room, user):
        raise HTTPException(403, "Not allowed to access this room replay")

    manifest_row = (
        await db.execute(
            select(CombatV2ReplayManifest)
            .where(CombatV2ReplayManifest.room_id == room_id)
            .order_by(CombatV2ReplayManifest.id.desc())
        )
    ).scalars().first()
    if manifest_row is None:
        combat_v2_battle = (
            await db.execute(
                select(CombatV2Battle)
                .where(CombatV2Battle.room_id == room_id)
                .order_by(CombatV2Battle.id.desc())
            )
        ).scalars().first()
        authority_decision = resolve_combat_v2_authority_decision(room_id)
        _log_authority_decision(authority_decision, stage="replay_lookup")
        effective_mode = authority_decision.effective_mode
        detail = _missing_replay_manifest_detail(
            room,
            effective_mode=effective_mode,
            combat_v2_battle=combat_v2_battle,
        )
        log_method = logger.error if effective_mode == CombatV2AuthorityMode.FULL_AUTHORITY else logger.info
        log_method(
            "combat_v2.room_replay_manifest_missing room_id=%s reason=%s mode=%s room_status=%s "
            "battle_uuid=%s combat_v2_battle_status=%s",
            room_id,
            detail.get("reason"),
            effective_mode.value,
            detail.get("room_status"),
            detail.get("battle_uuid", ""),
            detail.get("combat_v2_battle_status", ""),
        )
        raise HTTPException(status_code=404, detail=detail)

    from app.services.combat_v2.replay_versioning import evaluate_persisted_compatibility
    compatibility = evaluate_persisted_compatibility(manifest_row, manifest_row.manifest_json)
    if not compatibility.ok:
        logger.warning(
            "combat_v2.room_replay_manifest_incompatible room_id=%s battle_uuid=%s code=%s",
            room_id,
            manifest_row.battle_uuid,
            compatibility.code.value,
        )
        raise HTTPException(status_code=409, detail=compatibility.as_dict())

    try:
        manifest = ReplayManifest.model_validate(manifest_row.manifest_json)
    except ValidationError as exc:
        logger.exception(
            "combat_v2.room_replay_manifest_invalid room_id=%s battle_uuid=%s",
            room_id,
            manifest_row.battle_uuid,
        )
        raise HTTPException(500, "Persisted replay manifest is invalid") from exc

    return {
        "room_id": room_id,
        "battle_uuid": manifest.battle_uuid,
        "manifest": manifest.model_dump(mode="json"),
        "compatibility": compatibility.as_dict(),
    }


@router.get("/{room_id}/result", summary="Get battle result + per-player rewards + tactical debrief")
async def get_result(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    user_id = user["user_id"]
    participants = list(room.team_a_ids or []) + list(room.team_b_ids or [])
    if user_id not in participants:
        raise HTTPException(403, "Not in this room")

    res = await db.execute(
        select(BattleResult).where(BattleResult.room_id == room_id)
    )
    result = res.scalars().first()
    if not result:
        raise HTTPException(404, "Battle result not ready yet")

    vt: Optional[str] = None
    if user_id in (room.team_a_ids or []):
        vt = "a"
    elif user_id in (room.team_b_ids or []):
        vt = "b"

    execution = await execution_planning.room_execution(db, room, user_id)
    response = {
        "room_id":        room_id,
        "room_status":    room.status.value,
        "winner_team":    result.winner_team,
        "battle_log":     result.battle_log,
        "rewards":        result.rewards,
        "finished_at":    result.created_at.isoformat(),
        "viewer_team":    vt,
        "viewer_outcome": viewer_match_outcome(vt, result.winner_team),
        "tactical_recap": result.tactical_recap,
        "team_a_user_ids": list(room.team_a_ids or []),
        "team_b_user_ids": list(room.team_b_ids or []),
    }
    if execution is not None:
        response["execution"] = execution
        if execution["state"] == "TECHNICAL_CANCELLED":
            response["viewer_outcome"] = "technical_cancelled"
        elif execution["state"] == "COMPLETED" and settings.ARENA_LEARNED_DODGE_ENABLED:
            from sqlalchemy import text as sql_text
            xp = (await db.execute(sql_text("""
                SELECT hero_id, battle_xp AS earned, (evidence->>'total')::bigint AS total
                FROM hero_progress_events WHERE kind='duel' AND owner_id=:actor
                AND evidence->>'room_id'=:room
            """), {"actor":user_id,"room":str(room_id)})).mappings().one_or_none()
            if xp is not None:
                response["combat_xp"]=dict(xp)
    return response


@router.post("/{room_id}/cancel", summary="Cancel a battle room")
async def cancel_room(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    room = await _locked_mutable_room(db, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    execution_planning.require_participant(room, user["user_id"])
    if room.status in (BattleRoomStatus.completed, BattleRoomStatus.simulating):
        raise HTTPException(400, "Cannot cancel a completed/simulating room")
    if user["user_id"] not in (room.team_a_ids or []) and not _is_matchmade(room):
        raise HTTPException(403, detail={"code": "ROOM_HOST_ONLY",
                                         "message": "Only the host can cancel this room; a guest can leave it"})
    await cleanup_room_terminal_state(
        db,
        room,
        final_status=BattleRoomStatus.cancelled,
        reason="manual_cancel",
    )
    await db.commit()
    await broadcast_room(
        room_id,
        {"event": TacticalPlanningEvent.ROOM_CANCELLED, "room_id": room_id},
    )
    return {"ok": True}


def _is_matchmade(room: BattleRoom) -> bool:
    """Matchmaking opens a duel for one exact pair and assigns no captains; /create always does."""
    return room.mode == BattleRoomMode.one_v_one and room.team_a_captain_user_id is None


def _without_heroes(directive: Optional[Dict[str, Any]], gone: set[str]) -> Dict[str, Any]:
    """Drop references to departed heroes from a team plan; keep everything else."""
    plan = {k: v for k, v in (directive or {}).items()
            if k not in ("priority_target", "control_target") or str(v) not in gone}
    markers = plan.get("board_markers")
    if isinstance(markers, dict):
        markers = {k: v for k, v in markers.items() if not k.endswith("_hero_id") or str(v) not in gone}
        if isinstance(markers.get("arrows"), list):
            markers["arrows"] = [arrow for arrow in markers["arrows"] if not isinstance(arrow, dict)
                                 or not {str(arrow.get("from_hero_id")), str(arrow.get("to_hero_id"))} & gone]
        plan["board_markers"] = markers
    return plan


async def _reopen_after_guest(db: AsyncSession, room: BattleRoom) -> None:
    """Free the guest seat under the room lock. The hero claims follow the roster by trigger."""
    gone = {str(int(x)) for x in room.team_b_hero_ids or []}
    room.team_b_ids = []
    room.team_b_hero_ids = []
    room.team_b_captain_user_id = None
    room.team_b_directives = {}
    room.team_b_directive_proposal = None
    room.team_a_directives = _without_heroes(room.team_a_directives, gone)
    # Consent was given against this opponent. New plan versions also make every
    # delayed Ready, and a delayed leave of this visit, stale for good.
    for side in ("a", "b"):
        bump_active_plan_version_and_clear_ready(room, side)
    room.planning_ends_at = None
    room.status = BattleRoomStatus.waiting
    if gone:
        await db.execute(delete(HeroOrder).where(
            HeroOrder.room_id == room.id, HeroOrder.hero_id.in_([int(x) for x in gone])))
        await db.execute(update(HeroOrder).where(
            HeroOrder.room_id == room.id, HeroOrder.primary_target.in_(sorted(gone))).values(primary_target=None))


@router.post("/{room_id}/leave", summary="Leave a battle room (per-player)")
async def leave_room(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
    body: LeaveRoomIn | None = None,
):
    """
    Per-player leave, before the battle starts.

    A guest of a manually created room frees only their own seat: the room, its number
    and the host's heroes stay, and it is listed again. The host's leave, and any leave
    from a matchmaking pair, cancels the room. IMPORTANT: Must never mutate room.mode.
    """
    user_id = int(user["user_id"])
    room = await execution_planning.lock_room(db, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    execution_planning.require_participant(room, user_id)
    binding = await execution_planning.binding_for_room(db, room_id)
    if binding is not None and binding.job_id is not None and room.status in (
            BattleRoomStatus.completed, BattleRoomStatus.cancelled):
        return {"ok": True, "dismissed": True, "room_status": room.status.value}
    await execution_planning.require_planning_mutable(db, room)
    if room.status == BattleRoomStatus.simulating:
        raise HTTPException(400, "Cannot leave while the battle is simulating")

    if room.status == BattleRoomStatus.completed:
        # Completed rooms retain participants for GET /result; leaving is a client-dismissal only.
        return {"ok": True, "dismissed": True, "room_status": room.status.value}

    if user_id in (room.team_b_ids or []) and not _is_matchmade(room):
        seat = body.seat_version if body else None
        if seat is not None and seat != active_plan_version(room, "b"):
            raise HTTPException(409, detail={"code": "ROOM_LEAVE_STALE",
                                             "message": "This request belongs to an earlier visit or plan."})
        await _reopen_after_guest(db, room)
        await db.commit()
        _tactical_log("guest_left", room_id=room_id, user_id=user_id)
        await drop_ws_user(room_id, user_id)
        await broadcast_room(room_id, {"event": TacticalPlanningEvent.PLAYER_LEFT, "room_id": room_id, "user_id": user_id})
        return {"ok": True, "room_status": BattleRoomStatus.waiting.value}

    left = False
    if user_id in (room.team_a_ids or []):
        room.team_a_ids = [int(x) for x in (room.team_a_ids or []) if int(x) != user_id]
        room.team_a_hero_ids = []
        room.ready_a = [int(x) for x in (room.ready_a or []) if int(x) != user_id]
        left = True
    if user_id in (room.team_b_ids or []):
        room.team_b_ids = [int(x) for x in (room.team_b_ids or []) if int(x) != user_id]
        room.team_b_hero_ids = []
        room.ready_b = [int(x) for x in (room.ready_b or []) if int(x) != user_id]
        left = True
    if not left:
        raise HTTPException(404, "User is not in this room")

    # Leaving a tactical room ends the room lifecycle for this match context.
    await cleanup_room_terminal_state(
        db,
        room,
        final_status=BattleRoomStatus.cancelled,
        reason="player_left",
    )

    # Cleanup orders for any hero ids no longer in the roster.
    roster = {int(x) for x in (room.team_a_hero_ids or []) + (room.team_b_hero_ids or [])}
    if roster:
        await db.execute(
            delete(HeroOrder).where(
                HeroOrder.room_id == room_id,
                ~HeroOrder.hero_id.in_(roster),
            )
        )
    else:
        await db.execute(delete(HeroOrder).where(HeroOrder.room_id == room_id))

    await db.commit()
    await db.refresh(room)
    await broadcast_room(room_id, {"event": TacticalPlanningEvent.ROOM_CANCELLED, "room_id": room_id})
    return {"ok": True, "room_status": room.status.value}


# ── WebSocket ─────────────────────────────────────────────────────────────────

@router.websocket("/ws/{room_id}")
async def battle_room_ws(room_id: int, websocket: WebSocket):
    token = websocket.query_params.get("token")
    user_id: Optional[int] = None
    if token:
        try:
            from app.utils.jwt import get_user_id_from_token
            user_id = get_user_id_from_token(token)
        except Exception:
            user_id = None
    if not user_id:
        await websocket.close(code=1008)
        return

    team_letter: Optional[str] = None
    async with AsyncSessionLocal() as db:
        room = await db.get(BattleRoom, room_id)
        if not room:
            await websocket.close(code=1008)
            return
        if user_id not in (room.team_a_ids or []) + (room.team_b_ids or []):
            await websocket.close(code=1008)
            return
        team_letter = viewer_team(room, int(user_id))
        if not team_letter:
            await websocket.close(code=1008)
            return

    await websocket.accept()
    register_ws_client(room_id, websocket, int(user_id), team_letter)

    async with AsyncSessionLocal() as db_snap:
        room_snap = await db_snap.get(BattleRoom, room_id)
        if room_snap is None or viewer_team(room_snap, int(user_id)) != team_letter:
            # The player left while this socket was opening.
            unregister_ws_client(room_id, websocket)
            await websocket.close(code=1000)
            return
        planning_snap = await _planning_view_for_user(db_snap, room_snap, int(user_id))
        await emit_planning_sync_for_socket(room_id, websocket, planning_snap)

    try:
        while True:
            message = await websocket.receive()
            msg_type = message.get("type")
            if msg_type == "websocket.disconnect":
                break
            if msg_type != "websocket.receive":
                continue
            data = message.get("text")
            if data is None:
                continue
            try:
                msg = json.loads(data)
            except json.JSONDecodeError:
                continue

            if not isinstance(msg, dict):
                continue

            type_l = str(msg.get("type", "")).lower()
            if type_l == "room_chat":
                text = str(msg.get("text", "")).strip()
                if not text:
                    continue
                async with AsyncSessionLocal() as chat_db:
                    event = await persist_room_chat_message(
                        chat_db,
                        room_id=room_id,
                        user={"user_id": int(user_id), "role": "user"},
                        text=text[:500],
                    )
                await emit_room_chat_event(room_id, event)
                continue

            if type_l == "team_planning_chat":
                text = str(msg.get("text", "")).strip()
                if not text:
                    continue
                evt = await append_team_planning_chat_message(
                    room_id, team_letter, int(user_id), text[:500]
                )
                await broadcast_team(room_id, team_letter, evt)
                continue

            # Unknown client frames are ignored (do not relay — prevents spoofed server events).
    except WebSocketDisconnect:
        pass
    finally:
        unregister_ws_client(room_id, websocket)
