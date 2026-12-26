"""
In-process WebSocket registry + broadcasts for tactical battle rooms (``/battle/room/ws/...``).

Keeps ``app.routers.battle_room`` thinner and lets other modules (e.g. queue matchmaking)
emit planning events without circular imports to the router.
"""
from __future__ import annotations

import json
import logging
import asyncio
from typing import Any, Dict, List

from fastapi import WebSocket

from app.core.redis_pubsub import REDIS_URL, redis_pubsub
from app.database.models.battle_room import BattleRoom, BattleRoomStatus
from app.database.session import AsyncSessionLocal
from app.domain.tactical_planning import TacticalPlanningEvent, planning_seconds_remaining

log = logging.getLogger(__name__)

# room_id -> [{ "ws": WebSocket, "user_id": int, "team": "a"|"b" }]
_room_ws_clients: Dict[int, List[Dict[str, Any]]] = {}
_room_chat_pubsub_tasks: Dict[int, asyncio.Task] = {}
_logged_no_redis_room_chat_warning = False


def _room_chat_channel(room_id: int) -> str:
    return f"tactical_room_chat:{int(room_id)}"


def register_ws_client(room_id: int, websocket: WebSocket, user_id: int, team: str) -> None:
    conns = _room_ws_clients.setdefault(room_id, [])
    conns[:] = [entry for entry in conns if entry.get("ws") is not websocket]
    conns.append(
        {"ws": websocket, "user_id": int(user_id), "team": team}
    )
    log.info(
        "tactical_room_ws.registered room_id=%s user_id=%s team=%s connections=%s",
        room_id,
        user_id,
        team,
        len(conns),
    )
    if REDIS_URL and room_id not in _room_chat_pubsub_tasks:
        _room_chat_pubsub_tasks[room_id] = asyncio.create_task(_room_chat_pubsub_loop(room_id))


def unregister_ws_client(room_id: int, websocket: WebSocket) -> None:
    conns = _room_ws_clients.get(room_id, [])
    for i, entry in enumerate(list(conns)):
        if entry.get("ws") is websocket:
            conns.pop(i)
            break
    if not conns:
        _room_ws_clients.pop(room_id, None)
        task = _room_chat_pubsub_tasks.pop(room_id, None)
        if task is not None:
            task.cancel()
    log.info(
        "tactical_room_ws.unregistered room_id=%s connections=%s",
        room_id,
        len(conns),
    )


async def drop_ws_user(room_id: int, user_id: int) -> None:
    """Forget and close a departed player's sockets, so they hear no later guest."""
    conns = _room_ws_clients.get(int(room_id), [])
    gone = [entry for entry in conns if entry["user_id"] == int(user_id)]
    conns[:] = [entry for entry in conns if entry not in gone]
    for entry in gone:
        try:
            await entry["ws"].close(code=1000)
        except Exception as error:
            log.debug("departed socket close failed: %s", error)


def room_ws_registry_summary(room_id: int) -> dict[str, Any]:
    """Return a token-free registry summary for lifecycle diagnostics."""

    conns = list(_room_ws_clients.get(int(room_id), []))
    return {
        "room_id": int(room_id),
        "connection_count": len(conns),
        "user_ids": sorted(int(entry["user_id"]) for entry in conns),
        "teams": sorted(str(entry["team"]) for entry in conns),
        "room_registry_present": int(room_id) in _room_ws_clients,
        "pubsub_task_present": int(room_id) in _room_chat_pubsub_tasks,
    }


async def broadcast_room(room_id: int, msg: dict) -> None:
    """All authenticated participants in the room."""
    data = json.dumps(msg)
    conns = list(_room_ws_clients.get(room_id, []))
    dead: List[Dict[str, Any]] = []
    for entry in conns:
        ws: WebSocket = entry["ws"]
        try:
            await ws.send_text(data)
        except Exception:
            dead.append(entry)
    for d in dead:
        c = _room_ws_clients.get(room_id, [])
        if d in c:
            c.remove(d)


async def emit_room_chat_event(room_id: int, msg: dict) -> None:
    """
    Broadcast a persisted room chat event.

    With Redis configured, publish to a per-room channel so every worker with local
    room sockets can forward it. Without Redis, fall back to in-process delivery and
    log the remaining multi-worker limitation once.
    """
    global _logged_no_redis_room_chat_warning
    if REDIS_URL:
        try:
            await redis_pubsub.publish(_room_chat_channel(room_id), json.dumps(msg))
            # Also deliver locally to avoid a publish/subscribe startup race on the current worker.
            # Clients de-duplicate by persisted message id.
            await broadcast_room(room_id, msg)
            return
        except Exception:
            log.exception("tactical_room_chat.redis_publish_failed room_id=%s", room_id)

    if not _logged_no_redis_room_chat_warning:
        log.warning(
            "tactical_room_chat.multi_worker_limited reason=REDIS_URL_not_configured "
            "delivery=in_process_only"
        )
        _logged_no_redis_room_chat_warning = True
    await broadcast_room(room_id, msg)


async def _room_chat_pubsub_loop(room_id: int) -> None:
    pubsub = redis_pubsub.pubsub()
    channel = _room_chat_channel(room_id)
    try:
        await pubsub.subscribe(channel)
        async for message in pubsub.listen():
            if message.get("type") != "message":
                continue
            data = message.get("data")
            try:
                payload = json.loads(data)
            except (TypeError, json.JSONDecodeError):
                log.warning("tactical_room_chat.redis_payload_invalid room_id=%s", room_id)
                continue
            if isinstance(payload, dict):
                await broadcast_room(room_id, payload)
    except asyncio.CancelledError:
        raise
    except Exception:
        log.exception("tactical_room_chat.redis_subscribe_failed room_id=%s", room_id)
    finally:
        try:
            await pubsub.unsubscribe(channel)
            await pubsub.close()
        except Exception:
            pass


async def broadcast_team(room_id: int, team: str, msg: dict) -> None:
    """Only sockets registered for team ``a`` or ``b``."""
    data = json.dumps(msg)
    conns = list(_room_ws_clients.get(room_id, []))
    dead: List[Dict[str, Any]] = []
    for entry in conns:
        if entry.get("team") != team:
            continue
        ws: WebSocket = entry["ws"]
        try:
            await ws.send_text(data)
        except Exception:
            dead.append(entry)
    for d in dead:
        c = _room_ws_clients.get(room_id, [])
        if d in c:
            c.remove(d)


async def emit_planning_session_started(room_id: int) -> None:
    """
    After a room enters planning with both teams (queue match or manual join).
    Safe to call from a background task after the HTTP transaction commits.
    """
    async with AsyncSessionLocal() as db:
        room = await db.get(BattleRoom, room_id)
        if not room:
            return
        if room.status != BattleRoomStatus.planning:
            return
        ends = room.planning_ends_at.isoformat() if room.planning_ends_at else None
        sec = planning_seconds_remaining(room)
    await broadcast_room(
        room_id,
        {
            "event": TacticalPlanningEvent.PLANNING_STARTED,
            "room_id": room_id,
            "status": BattleRoomStatus.planning.value,
            "planning_ends_at": ends,
            "planning_seconds_remaining": sec,
        },
    )


async def emit_planning_sync_for_socket(
    room_id: int,
    websocket: WebSocket,
    payload: dict,
) -> None:
    """Single-client snapshot (usually right after WS accept)."""
    try:
        await websocket.send_text(
            json.dumps(
                {
                    "event": TacticalPlanningEvent.PLANNING_SYNC,
                    "room_id": room_id,
                    "data": payload,
                }
            )
        )
    except Exception as e:
        log.debug("planning_sync send failed: %s", e)
