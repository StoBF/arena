from __future__ import annotations

import json
from typing import Dict, List

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import get_current_user_info
from app.database.session import get_session, AsyncSessionLocal
from app.services.battle_room_service import BattleRoomService
from app.database.models.battle_room_lobby import BattleRoomMode
from app.utils.jwt import get_user_id_from_token


router = APIRouter(prefix="/battle/rooms", tags=["Battle Rooms"])

_room_ws_connections: Dict[int, List[WebSocket]] = {}


class CreateRoomIn(BaseModel):
    mode: BattleRoomMode
    hero_ids: List[int] = Field(default_factory=list)
    expected_owner_epochs: dict[int, int] = Field(default_factory=dict)


class JoinRoomIn(BaseModel):
    hero_ids: List[int] = Field(default_factory=list)
    expected_owner_epochs: dict[int, int] = Field(default_factory=dict)


class RoomChatSendIn(BaseModel):
    text: str = Field(..., min_length=1, max_length=500)


async def _broadcast(room_id: int, payload: Dict) -> None:
    conns = _room_ws_connections.get(room_id, [])
    dead: List[WebSocket] = []
    data = json.dumps(payload)
    for ws in conns:
        try:
            await ws.send_text(data)
        except Exception:
            dead.append(ws)
    for ws in dead:
        if ws in conns:
            conns.remove(ws)


@router.get("")
async def list_rooms(
    mode: BattleRoomMode = Query(...),
    limit: int = Query(50, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_session),
    _user=Depends(get_current_user_info),
):
    return await BattleRoomService(db).list_rooms(mode, limit, offset)


@router.post("")
async def create_room(
    body: CreateRoomIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    return await BattleRoomService(db).create_room(user["user_id"], body.mode, body.hero_ids,
                                                   expected_owner_epochs=body.expected_owner_epochs)


@router.post("/{room_id}/join")
async def join_room(
    room_id: int,
    body: JoinRoomIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    return await BattleRoomService(db).join_room(room_id, user["user_id"], body.hero_ids,
                                                 expected_owner_epochs=body.expected_owner_epochs)


@router.get("/{room_id}")
async def get_room(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    _user=Depends(get_current_user_info),
):
    return await BattleRoomService(db).get_room_state(room_id)


@router.post("/{room_id}/leave")
async def leave_room(
    room_id: int,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    return await BattleRoomService(db).leave_room(room_id, user["user_id"])


@router.get("/{room_id}/chat/history")
async def room_chat_history(
    room_id: int,
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    return await BattleRoomService(db).get_chat_history(room_id, user["user_id"], limit, offset)


@router.post("/{room_id}/chat/send")
async def room_chat_send(
    room_id: int,
    body: RoomChatSendIn,
    db: AsyncSession = Depends(get_session),
    user=Depends(get_current_user_info),
):
    msg = await BattleRoomService(db).send_chat_message(room_id, user["user_id"], body.text)
    await _broadcast(room_id, msg)
    return msg


@router.websocket("/ws/{room_id}")
async def room_ws(room_id: int, websocket: WebSocket):
    token = websocket.query_params.get("token", "")
    user_id = get_user_id_from_token(token) if token else None
    if not user_id:
        await websocket.close(code=1008)
        return

    async with AsyncSessionLocal() as db:
        svc = BattleRoomService(db)
        try:
            await svc.assert_participant(room_id, int(user_id))
        except HTTPException:
            await websocket.close(code=1008)
            return

    await websocket.accept()
    _room_ws_connections.setdefault(room_id, []).append(websocket)

    try:
        while True:
            message = await websocket.receive()
            msg_type = message.get("type")
            if msg_type == "websocket.disconnect":
                break
            if msg_type != "websocket.receive":
                continue
            raw = message.get("text")
            if raw is None:
                continue
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(payload, dict):
                continue
            msg_type = str(payload.get("type", "")).strip().lower()
            if msg_type != "room_message":
                continue
            text = str(payload.get("text", "")).strip()
            if not text:
                continue
            async with AsyncSessionLocal() as db:
                msg = await BattleRoomService(db).send_chat_message(room_id, int(user_id), text)
            await _broadcast(room_id, msg)
    except WebSocketDisconnect:
        conns = _room_ws_connections.get(room_id, [])
        if websocket in conns:
            conns.remove(websocket)
