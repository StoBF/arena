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
  POST /battle/room/{id}/cancel               Cancel room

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

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, Query
from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlalchemy import delete, func, select, update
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
from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
from app.database.models.hero import Hero, HeroSkill, HeroStats, HeroTag
from app.database.models.perk import HeroPerk, Perk
from app.database.models.user import User
from app.domain.hero_synergy import build_ally_pair_bonds, build_ally_synergy_entries
from app.domain.tactical_planning import (
    TacticalPlanningEvent,
    build_order_options_payload,
    build_planning_room_payload,
    hero_team,
    normalize_ally_directive,
    planning_seconds_remaining,
    viewer_match_outcome,
    viewer_team,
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
from app.schemas.combat_v2_replay import ReplayManifest
from app.domain.tactical_recap import build_tactical_recap
from app.domain.temperament import derive_temperament, temperament_hint, temperament_label
from app.services.tactical_battle_simulation import (
    CombatEntity,
    Perk as SimPerk,
    Skill as SimSkill,
    TacticalBattleSimulationEngine,
)
from app.services.combat_v2.authority_mode import (
    CombatV2AuthorityMode,
    resolve_combat_v2_room_mode,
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
from app.services.combat_v2.simulation_persistence import (
    CombatV2SimulationPersistenceService,
)
from app.services.hero_pair_trust import (
    apply_trust_after_pvp_battle,
    load_trust_map_for_hero_ids,
)
from app.services.tactical_room_cleanup import cleanup_room_terminal_state

logger = logging.getLogger(__name__)
from app.services.hero_operational_state import (
    validate_hero_for_combat_engagement,
    validate_hero_for_room_member_actions,
)
from app.services.reward_distributor import RewardDistributor
from app.services.betting_service import BettingService
from app.services.tactical_room_realtime import (
    broadcast_room,
    broadcast_team,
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


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _utcnow_iso_z() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _tactical_log(event: str, **kwargs: Any) -> None:
    """Single-line structured logs for tactical room lifecycle (grep: tactical.)."""
    parts = [f"tactical.{event}"] + [f"{k}={v}" for k, v in sorted(kwargs.items())]
    logger.info(" ".join(parts))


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
    return await distributor.distribute_pvp(**kwargs)


async def _write_full_authority_compatibility_result(
    *,
    room_id: int,
    winner: str,
    battle_log: List[Dict[str, Any]],
    rounds_done: int,
    team_directives: Dict[str, Dict[str, Any]],
    hero_names: Dict[int, str],
    hero_team: Dict[int, str],
    markers: Any,
    planning_governance: Dict[str, Any],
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

            rewards = await _distribute_pvp_rewards(
                RewardDistributor(write_db),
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

            result = BattleResult(
                room_id=room_id,
                winner_team=winner,
                battle_log=battle_log,
                tactical_recap=tactical_recap,
                rewards={str(k): v for k, v in rewards.items()},
            )
            write_db.add(result)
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
        winner_side = "A" if str(winner).lower() == "a" else "B"
        await svc.settle_market(market.id, winner_side)


def _team_chat_key(room_id: int, team: str) -> str:
    """Stable per-room per-team key for in-memory planning chat."""
    team_l = (team or "a").lower()[:1]
    if team_l not in ("a", "b"):
        team_l = "a"
    return f"{int(room_id)}:{team_l}"


def _planning_deadline_passed(room: BattleRoom) -> bool:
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
            if not room or room.status != BattleRoomStatus.planning:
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
        room3 = await db.get(BattleRoom, room_id)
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
    heroes_map: Dict[int, Hero] = {}
    if hids:
        hres = await db.execute(select(Hero).where(Hero.id.in_(hids)))
        heroes_map = {h.id: h for h in hres.scalars().all()}
    team_a_heroes: List[Dict[str, Any]] = []
    for hid in room.team_a_hero_ids or []:
        h = heroes_map.get(int(hid))
        if h:
            team_a_heroes.append(await _hero_preview_for_planning(db, h))
    team_b_heroes: List[Dict[str, Any]] = []
    for hid in room.team_b_hero_ids or []:
        h = heroes_map.get(int(hid))
        if h:
            team_b_heroes.append(await _hero_preview_for_planning(db, h))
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
        return build_planning_room_payload(
            room,
            viewer_id,
            team_a_heroes,
            team_b_heroes,
            orders,
            ally_synergy=synergy,
            ally_pair_bonds=pair_bonds,
        )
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
    }

    if combat_v2_battle is None:
        likely_reason = (
            "The room was simulated by the legacy engine, or Combat V2 authority was disabled "
            "or not enabled for this room."
        )
        if effective_mode == CombatV2AuthorityMode.FULL_AUTHORITY:
            likely_reason = (
                "Combat V2 full_authority is enabled for this room, but no Combat V2 battle row exists. "
                "Check simulation startup, preparation, and persistence logs for this room."
            )
        elif effective_mode == CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK:
            likely_reason = (
                "Combat V2 authority_with_legacy_fallback is enabled, but no Combat V2 battle row exists. "
                "The room may have fallen back to legacy before Combat V2 preparation completed."
            )
        elif effective_mode == CombatV2AuthorityMode.PREPARE_ONLY:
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
                "likely_reason": (
                    "Combat V2 battle data exists, but the replay manifest row is missing. "
                    "Check Combat V2 persistence logs for this room."
                ),
            }
        )
    return base_detail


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

class CreateRoomIn(BaseModel):
    mode: BattleRoomMode = BattleRoomMode.one_v_one
    hero_ids: List[int] = Field(default_factory=list)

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
    hero_ids: List[int] = Field(default_factory=list)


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
    hero_ids: List[int] = Field(default_factory=list)


class HeroOrderIn(BaseModel):
    hero_id:          int
    stance:           HeroStance = HeroStance.attack
    primary_action:   str = "basic_attack"
    primary_target:   Optional[str] = None
    fallback_rule:    Optional[str] = None
    reactive_trigger: Optional[str] = None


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


async def _hero_preview_for_planning(db: AsyncSession, hero: Hero) -> Dict[str, Any]:
    stats_row = await db.execute(select(HeroStats).where(HeroStats.hero_id == hero.id))
    st = stats_row.scalars().first()
    skills_row = await db.execute(
        select(HeroSkill.skill_code).where(HeroSkill.hero_id == hero.id).limit(12)
    )
    skill_codes = [r[0] for r in skills_row.all()]
    stats_out: Dict[str, Any] = {}
    if st:
        stats_out = {
            "health": st.health,
            "stamina": st.stamina,
            "defense": st.defense,
            "speed": st.speed,
            "agility": st.agility,
            "willpower": st.willpower,
            "luck": st.luck,
        }
    pr = hero.primary_role
    if hasattr(pr, "value"):
        pr = pr.value
    tags_row = await db.execute(select(HeroTag.tag_code).where(HeroTag.hero_id == hero.id))
    tag_codes = [str(r[0]) for r in tags_row.all()]
    temp_id = derive_temperament(tag_codes, str(pr) if pr else None)
    return {
        "id": hero.id,
        "name": hero.name,
        "owner_id": hero.owner_id,
        "primary_role": pr,
        "current_hp": hero.current_hp,
        "hero_generation_level": hero.hero_generation_level,
        "stats": stats_out,
        "skill_codes": skill_codes,
        "temperament_id": temp_id,
        "temperament_label": temperament_label(temp_id),
        "temperament_hint": temperament_hint(temp_id),
    }


async def _enriched_room_payload(db: AsyncSession, room: BattleRoom, viewer_id: int) -> Dict[str, Any]:
    payload = _room_dict(room)
    payload["planning_seconds_remaining"] = planning_seconds_remaining(room)
    if viewer_id not in (room.team_a_ids or []) + (room.team_b_ids or []):
        return payload

    hids = list(room.team_a_hero_ids or []) + list(room.team_b_hero_ids or [])
    heroes_map: Dict[int, Hero] = {}
    if hids:
        hres = await db.execute(select(Hero).where(Hero.id.in_(hids)))
        heroes_map = {h.id: h for h in hres.scalars().all()}

    team_a_heroes = []
    for hid in room.team_a_hero_ids or []:
        h = heroes_map.get(int(hid))
        if h:
            team_a_heroes.append(await _hero_preview_for_planning(db, h))
    team_b_heroes = []
    for hid in room.team_b_hero_ids or []:
        h = heroes_map.get(int(hid))
        if h:
            team_b_heroes.append(await _hero_preview_for_planning(db, h))
    payload["team_a_heroes"] = team_a_heroes
    payload["team_b_heroes"] = team_b_heroes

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
    payload["orders"] = orders_out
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
    """Run battle simulation in a dedicated session (safe for asyncio.create_task)."""
    ta_snap: List[int] = []
    tb_snap: List[int] = []
    rounds_done = 0
    combat_v2_mode = resolve_combat_v2_room_mode(room_id)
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

        room_chk = await db.get(BattleRoom, room_id)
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

        upd = await db.execute(
            update(BattleRoom)
            .where(
                BattleRoom.id == room_id,
                BattleRoom.status == BattleRoomStatus.planning,
            )
            .values(started_at=_utcnow_naive(), status=BattleRoomStatus.simulating)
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
        if combat_v2_mode in (
            CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK,
            CombatV2AuthorityMode.FULL_AUTHORITY,
        ):
            authority_failure_reason: str | None = None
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
                if settings.COMBAT_V2_AUTHORITY_FALLBACK_TO_LEGACY:
                    logger.warning(
                        "combat_v2.authority_fallback room_id=%s reason=%s",
                        room_id,
                        authority_failure_reason,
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
                    winner=winner,
                    battle_log=battle_log,
                    rounds_done=rounds_done,
                    team_directives=td,
                    hero_names=hero_names,
                    hero_team=hero_team,
                    markers=markers,
                    planning_governance=planning_governance,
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
            rewards = await dist.distribute_pvp(
                winner_team=winner,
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

            result = BattleResult(
                room_id=room_id,
                winner_team=winner,
                battle_log=battle_log,
                tactical_recap=tactical_recap,
                rewards={str(k): v for k, v in rewards.items()},
            )
            db.add(result)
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
                _log_combat_v2_dual_run_compare_result(compare_result)
            except Exception:
                logger.exception("combat_v2.dual_run_compare_unhandled room_id=%s", room_id)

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
):
    user_id = user["user_id"]
    team_size = _team_size_for_mode(body.mode)
    # Optional initial roster: allow empty create → enter room first, assign heroes inside room.
    heroes: List[Hero] = []
    if body.hero_ids:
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
):
    user_id = user["user_id"]
    room = await db.get(BattleRoom, room_id)
    if not room or room.status != BattleRoomStatus.waiting:
        raise HTTPException(404, "Room not available")
    if user_id in room.team_a_ids:
        raise HTTPException(400, "Already in team A")

    heroes: List[Hero] = []
    if body.hero_ids:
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
            await validate_hero_for_combat_engagement(db, h)

    room.team_b_ids = [user_id]
    room.team_b_hero_ids = list(body.hero_ids)
    room.team_b_captain_user_id = user_id
    entered_planning = _try_enter_planning(room)
    await db.commit()
    await db.refresh(room)

    # Create (idempotent) betting market for this tactical room.
    # For 1v1 (no planning countdown), skip market creation here to avoid a meaningless locks_at.
    if room.status == BattleRoomStatus.planning and room.planning_ends_at is not None:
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


@router.post("/{room_id}/heroes", summary="Set viewer team hero roster (in-room assignment)")
@router.post("/{room_id}/heroes/", include_in_schema=False)
async def set_team_heroes(
    room_id: int,
    body: SetTeamHeroesIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    user_id = int(user["user_id"])
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    entered_planning = False
    if room.status == BattleRoomStatus.waiting:
        entered_planning = _try_enter_planning(room)
    if room.status != BattleRoomStatus.planning:
        raise HTTPException(400, "Room not in planning phase")
    team = viewer_team(room, user_id)
    if team is None:
        raise HTTPException(403, "Not in this room")

    # Validate ownership + engagement eligibility for all provided heroes.
    hero_ids = [int(x) for x in (body.hero_ids or []) if int(x) > 0]
    cap = _room_capacity(room)
    if len(hero_ids) != len(set(hero_ids)):
        raise HTTPException(400, "Duplicate hero in roster")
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
        res = await db.execute(
            select(Hero).where(Hero.id.in_(hero_ids), Hero.owner_id == user_id)
        )
        heroes = list(res.scalars().all())
        if len(heroes) != len(set(hero_ids)):
            raise HTTPException(400, "Invalid hero selection")
        for idx, h in enumerate(heroes):
            try:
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

    await db.commit()
    await db.refresh(room)

    if entered_planning and room.planning_ends_at is not None:
        try:
            svc = BettingService(db)
            await svc.create_market("tactical_room", str(room_id), locks_at=room.planning_ends_at)
        except Exception:
            logger.exception("tactical.betting_market_create_failed room_id=%s", room_id)
        await emit_planning_session_started(room_id)
        schedule_planning_deadline(room_id)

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
    room = await db.get(BattleRoom, room_id)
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
    if order is None:
        order = HeroOrder(room_id=room_id, user_id=user_id, hero_id=body.hero_id)
        db.add(order)

    order.stance           = body.stance
    order.primary_action   = body.primary_action
    order.primary_target   = body.primary_target
    order.fallback_rule    = body.fallback_rule
    order.reactive_trigger = body.reactive_trigger
    await db.commit()
    await db.refresh(room)

    order_dict = {
        "hero_id": body.hero_id,
        "stance": body.stance.value,
        "primary_action": body.primary_action,
        "primary_target": body.primary_target,
        "fallback_rule": body.fallback_rule,
        "reactive_trigger": body.reactive_trigger,
    }
    payload = {
        "event": TacticalPlanningEvent.ORDER_UPDATED,
        "room_id": room_id,
        "order": order_dict,
    }
    payload.update(_timer_fields(room))
    await broadcast_room(room_id, payload)
    return order_dict


@router.post("/{room_id}/directive", summary="Captain: active plan. Teammate: submit proposal.")
async def set_directive(
    room_id: int,
    body: DirectiveIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    user_id = user["user_id"]
    room = await db.get(BattleRoom, room_id)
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
    room = await db.get(BattleRoom, room_id)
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
    room = await db.get(BattleRoom, room_id)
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


@router.post("/{room_id}/ready", summary="Mark yourself ready; triggers sim when all ready")
async def mark_ready(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    user_id = user["user_id"]
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    if room.status != BattleRoomStatus.planning:
        raise HTTPException(400, "Room not in planning phase")

    if user_id in room.team_a_ids and user_id not in room.ready_a:
        cap = _room_capacity(room)
        if len(list(room.team_a_hero_ids or [])) != cap:
            raise HTTPException(400, f"Assign {cap} hero(es) before ready.")
        room.ready_a = room.ready_a + [user_id]
    elif user_id in room.team_b_ids and user_id not in room.ready_b:
        cap = _room_capacity(room)
        if len(list(room.team_b_hero_ids or [])) != cap:
            raise HTTPException(400, f"Assign {cap} hero(es) before ready.")
        room.ready_b = room.ready_b + [user_id]
    else:
        raise HTTPException(403, "Not in this room or already ready")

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

    query = query.limit(limit).offset(offset)
    result = await db.execute(query)
    rooms = list(result.scalars().all())

    return {
        "items": [_room_dict(r) for r in rooms],
        "limit": limit,
        "offset": offset,
    }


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
        .limit(30)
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
        return build_order_options_payload(room, user_id, hero_id, enemy_ids, ally_ids)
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

    q = (
        select(TeamPlanningChatMessage)
        .where(
            TeamPlanningChatMessage.room_id == room_id,
            TeamPlanningChatMessage.team == team_norm,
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
):
    user_id = user["user_id"]
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    if room.status != BattleRoomStatus.planning:
        raise HTTPException(400, "Room not in planning phase")
    if user_id not in (room.team_a_ids or []) + (room.team_b_ids or []):
        raise HTTPException(403, "Not in this room")

    if user_id in (room.ready_a or []):
        room.ready_a = [x for x in room.ready_a if x != user_id]
    elif user_id in (room.ready_b or []):
        room.ready_b = [x for x in room.ready_b if x != user_id]
    else:
        raise HTTPException(400, "You are not marked ready")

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
        effective_mode = resolve_combat_v2_room_mode(room_id)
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

    return {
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


@router.post("/{room_id}/cancel", summary="Cancel a battle room")
async def cancel_room(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    if room.status in (BattleRoomStatus.completed, BattleRoomStatus.simulating):
        raise HTTPException(400, "Cannot cancel a completed/simulating room")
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


@router.post("/{room_id}/leave", summary="Leave a battle room (per-player)")
async def leave_room(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    """
    Per-player leave. Removes the caller from their team, clears their roster + ready flag,
    and releases orders for heroes that are no longer in the room roster.

    IMPORTANT: Must never mutate room.mode. Empty rooms are cancelled.
    """
    user_id = int(user["user_id"])
    room = await db.get(BattleRoom, room_id)
    if not room:
        raise HTTPException(404, "Room not found")
    if room.status == BattleRoomStatus.simulating:
        raise HTTPException(400, "Cannot leave while the battle is simulating")

    if room.status == BattleRoomStatus.completed:
        # Completed rooms retain participants for GET /result; leaving is a client-dismissal only.
        return {"ok": True, "dismissed": True, "room_status": room.status.value}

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
    return {"ok": True}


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
        if room_snap:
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
