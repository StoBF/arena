"""
live_battle.py — REST + WebSocket API for real-time 5v5 battles.

Endpoints
---------
POST  /live-battles/create       Create battle from two hero lists
POST  /live-battles/{id}/start   Start the simulation
GET   /live-battles/{id}         Status / info
POST  /live-battles/{id}/stop    Force-stop
GET   /live-battles/             List active battles

WS    /ws/live-battles/{id}      Subscribe to snapshots + events
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.session import get_session
from functools import partial
from app.auth import get_current_user, get_current_user_info

_require_admin = partial(get_current_user, "admin")
from app.database.models.live_battle import (
    BattleOutcome, LiveBattleEventLog, LiveBattleHeroResult, LiveBattleSession,
)
from app.services.live_battle import LiveBattleSimulator, battle_registry
from app.services.live_battle.runtime import BattleStatus
from app.services.combat import reject_unverified_battle

log = logging.getLogger(__name__)
router = APIRouter(prefix="/live-battles", tags=["live-battles"])

# ── Pydantic schemas ──────────────────────────────────────────────────────────

class HeroEntrySchema(BaseModel):
    id:           int
    user_id:      int
    name:         str = ""
    primary_role: str = "VANGUARD"
    secondary_role: str | None = None
    stats: Dict[str, Any] = {}
    skills: List[Dict[str, Any]] = []

class CreateBattleRequest(BaseModel):
    heroes_a: List[HeroEntrySchema]
    heroes_b: List[HeroEntrySchema]
    map_id:   str = "arena_skirmish"

# ── REST endpoints ────────────────────────────────────────────────────────────

@router.post("/create")
async def create_battle(
    req: CreateBattleRequest,
    db: AsyncSession = Depends(get_session),
    _admin=Depends(_require_admin),
):
    reject_unverified_battle()


@router.post("/{battle_id}/start")
async def start_battle(
    battle_id: str,
    db: AsyncSession = Depends(get_session),
    _admin=Depends(_require_admin),
):
    reject_unverified_battle()


@router.get("/{battle_id}")
async def get_battle(battle_id: str):
    b = battle_registry.get(battle_id)
    if b is None:
        raise HTTPException(404, "Battle not found")
    return {
        "battle_id":    b.battle_id,
        "status":       b.status.value,
        "tick":         b.current_tick,
        "elapsed":      round(b.elapsed_time, 2),
        "winner":       b.winner_team,
        "team_a_alive": sum(1 for h in b.heroes.values() if h.team_id == "A" and not h.dead),
        "team_b_alive": sum(1 for h in b.heroes.values() if h.team_id == "B" and not h.dead),
        "heroes": [
            {
                "hero_id":  h.hero_id,
                "name":     h.name,
                "team_id":  h.team_id,
                "role":     h.primary_role,
                "hp_pct":   round(h.hp_pct, 2),
                "alive":    h.alive,
                "kills":    h.kills,
            }
            for h in b.heroes.values()
        ],
    }


@router.post("/{battle_id}/stop")
async def stop_battle(
    battle_id: str,
    db: AsyncSession = Depends(get_session),
    _admin=Depends(_require_admin),
):
    reject_unverified_battle()


@router.get("/")
async def list_battles(
    status: str | None = Query(None, description="Filter by status"),
    _current_user=Depends(get_current_user_info),
):
    battles = list(battle_registry.values())
    if status:
        battles = [b for b in battles if b.status.value == status]
    return [
        {"battle_id": b.battle_id, "status": b.status.value,
         "tick": b.current_tick, "winner": b.winner_team}
        for b in battles
    ]

# ── WebSocket subscription ────────────────────────────────────────────────────

@router.websocket("/ws/{battle_id}")
async def ws_subscribe(ws: WebSocket, battle_id: str):
    """
    WebSocket: subscribe to real-time snapshots for a battle.
    The server pushes a JSON frame every tick (100 ms).
    """
    b = battle_registry.get(battle_id)
    if b is None:
        await ws.close(code=4404)
        return

    # Require a valid JWT for subscription.
    # We accept first so we can send an explicit close reason if needed.
    await ws.accept()
    try:
        token_hdr: str = ws.headers.get("authorization", "")
        token: str = token_hdr.split(" ", 1)[1].strip() if token_hdr.lower().startswith("bearer ") else ""
        if not token:
            await ws.close(code=4401)
            return
        # Reuse the same decode path as REST endpoints.
        from app.utils.jwt import decode_access_token
        payload = decode_access_token(token)
        if not payload or "sub" not in payload or "role" not in payload:
            await ws.close(code=4401)
            return
    except Exception:
        await ws.close(code=4401)
        return

    async def send_fn(data: str):
        await ws.send_text(data)

    b.subscribers.append(send_fn)
    log.info("WS client joined battle %s (subscribers: %d)", battle_id, len(b.subscribers))

    # Send initial state
    await ws.send_text(json.dumps({
        "type":      "hello",
        "battle_id": battle_id,
        "status":    b.status.value,
        "tick_rate": b.tick_rate,
        "heroes": [
            {"hero_id": h.hero_id, "name": h.name, "team_id": h.team_id,
             "role": h.primary_role, "pos": h.position.to_dict()}
            for h in b.heroes.values()
        ],
    }))

    try:
        while True:
            # Keep connection alive; incoming messages are ignored (spectator only)
            msg = await ws.receive_text()
            # Could handle client commands here in the future
    except WebSocketDisconnect:
        pass
    finally:
        if send_fn in b.subscribers:
            b.subscribers.remove(send_fn)
        log.info("WS client left battle %s", battle_id)


# ── Persistence helpers ───────────────────────────────────────────────────────

# Local sim registry (simulator objects, keyed by battle_id)
_sim_registry: Dict[str, LiveBattleSimulator] = {}


async def _persist_result(battle, db: AsyncSession) -> None:
    reject_unverified_battle()
