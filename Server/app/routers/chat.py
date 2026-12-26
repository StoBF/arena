from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends, HTTPException, Query, Body
from jose import jwt, JWTError
from app.auth import oauth2_scheme, get_current_user_info
from app.database.models.user import User
from app.database.session import get_session, AsyncSessionLocal
from app.utils.jwt import decode_access_token
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
import json
from typing import Dict, List, Optional
from app.database.models.models import ChatMessage, OfflineMessage
from app.schemas.user import UserOut
from app.schemas.chat import ChatMessageOut
from app.core.redis_pubsub import redis_pubsub, publish_message, subscribe_channel
import asyncio
import logging
from app.services.notification import NotificationService
from app.services.battle_room_service import BattleRoomService
from app.services.chat_display import chat_message_to_out, user_chat_ws_payload

router = APIRouter()
logger = logging.getLogger(__name__)
_room_chat_connections: Dict[int, List[WebSocket]] = {}

# WebSocket authentication uses JWT access tokens; helper provided by utils/jwt
from app.utils.jwt import get_user_id_from_token  # replaces previous local impl
from app.routers._ws import websocket_loop

@router.websocket("/ws/general")
async def ws_general(websocket: WebSocket):
    token = websocket.query_params.get("token")
    user_id = get_user_id_from_token(token) if token else None
    if not user_id:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    try:
        async def save(data):
            async with AsyncSessionLocal() as db:
                msg = ChatMessage(sender_id=user_id, text=data, channel="general")
                db.add(msg)
                await db.commit()
        await websocket_loop(websocket, "general", save, user_id=int(user_id))
    except Exception as exc:
        logger.exception("[WS_GENERAL_ERROR] user_id=%s error=%s", user_id, exc)
        await websocket.close(code=1011)

@router.websocket("/ws/trade")
async def ws_trade(websocket: WebSocket):
    token = websocket.query_params.get("token")
    user_id = get_user_id_from_token(token) if token else None
    if not user_id:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    try:
        async def save(data):
            async with AsyncSessionLocal() as db:
                msg = ChatMessage(sender_id=user_id, text=data, channel="trade")
                db.add(msg)
                await db.commit()
        await websocket_loop(websocket, "trade", save, user_id=int(user_id))
    except Exception as exc:
        logger.exception("[WS_TRADE_ERROR] user_id=%s error=%s", user_id, exc)
        await websocket.close(code=1011)

@router.websocket("/ws/system")
async def ws_system(websocket: WebSocket):
    token = websocket.query_params.get("token")
    user_id = get_user_id_from_token(token) if token else None
    if not user_id:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    try:
        async def save(data):
            # System messages are server-originated; clients rarely send here
            pass
        await websocket_loop(websocket, "system", save, user_id=int(user_id))
    except Exception as exc:
        logger.exception("[WS_SYSTEM_ERROR] user_id=%s error=%s", user_id, exc)
        await websocket.close(code=1011)

@router.websocket("/ws/private")
async def ws_private(websocket: WebSocket):
    token = websocket.query_params.get("token")
    user_id = get_user_id_from_token(token) if token else None
    if not user_id:
        await websocket.close(code=1008)
        return
    await websocket.accept()
    try:
        # Додаємо користувача до онлайн-сету
        if hasattr(redis_pubsub, "sadd"):
            await redis_pubsub.sadd("online_users", user_id)
        # Доставляємо офлайн-повідомлення при підключенні
        async with AsyncSessionLocal() as db:
            await NotificationService.send_offline_messages(user_id, db)

        async def save(data):
            # data is raw string containing json with to/text
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                await websocket.send_text(json.dumps({"type": "error", "text": "Invalid JSON payload"}))
                return

            tgt = obj.get("to")
            txt = obj.get("text")
            if tgt:
                async with AsyncSessionLocal() as db:
                    msg = ChatMessage(sender_id=user_id, text=txt, channel="private", recipient_id=tgt)
                    db.add(msg)
                    await db.commit()
                is_online = False
                if hasattr(redis_pubsub, "sismember"):
                    is_online = await redis_pubsub.sismember("online_users", tgt)
                if is_online:
                    extra = await user_chat_ws_payload(int(user_id))
                    priv_payload = {"type": "private", "text": txt, "from": int(user_id)}
                    priv_payload.update(extra)
                    await publish_message("private", priv_payload, user_id=tgt)
                else:
                    async with AsyncSessionLocal() as db:
                        offline = OfflineMessage(sender_id=user_id, recipient_id=tgt, text=txt)
                        db.add(offline)
                        await db.commit()
                await websocket.send_text(json.dumps({"type": "private", "to": tgt, "text": txt}))
            else:
                await websocket.send_text(json.dumps({"type": "system", "text": f"User {tgt} is offline."}))

        await websocket_loop(websocket, "private", save, user_id=int(user_id))
    except Exception as exc:
        logger.exception("[WS_PRIVATE_ERROR] user_id=%s error=%s", user_id, exc)
        await websocket.close(code=1011)
    finally:
        if hasattr(redis_pubsub, "srem"):
            await redis_pubsub.srem("online_users", user_id)

# Для системних повідомлень з інших частин коду:
def send_system_message(user_id: int, text: str):
    asyncio.create_task(publish_message("private", {"type": "system", "text": text}, user_id=user_id))

@router.get(
    "/chat/history",
    response_model=List[ChatMessageOut],
    summary="Get chat message history",
    description="Returns a list of chat messages for the specified channel (general, trade, or private). Optionally filter by user_id."
)
async def chat_history(
    channel: str = Query(..., pattern="^(general|trade|private)$"),
    user_id: Optional[int] = None,
    limit: int = 50,
    db=Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    query = (
        select(ChatMessage)
        .options(selectinload(ChatMessage.sender))
        .where(ChatMessage.channel == channel)
    )
    if user_id:
        query = query.where(ChatMessage.sender_id == user_id)
    query = query.order_by(ChatMessage.created_at.desc()).limit(limit)
    result = await db.execute(query)
    messages = result.scalars().all()
    return [chat_message_to_out(m) for m in messages]

@router.delete(
    "/chat/message/{message_id}",
    response_model=ChatMessageOut,
    summary="Delete a chat message",
    description="Deletes a chat message by its ID. Only moderators or admins can delete messages."
)
async def delete_message(message_id: int, db=Depends(get_session), current_user=Depends(get_current_user_info)):
    # Перевірка ролі
    if current_user.get("role", "user") not in ("admin", "moderator"):
        raise HTTPException(403, "Only moderators or admins can delete messages")
    msg = await db.get(ChatMessage, message_id)
    if not msg:
        raise HTTPException(404, "Message not found")
    await db.delete(msg)
    await db.commit()
    return ChatMessageOut.from_orm(msg)

@router.post(
    "/chat/system-message",
    summary="Send a system message",
    description="Sends a system message to a specific user. Only admins can send system messages."
)
async def send_system_message_rest(
    to_user_id: int = Body(...),
    text: str = Body(...),
    current_user=Depends(get_current_user_info)
):
    if current_user.get("role", "user") != "admin":
        raise HTTPException(403, "Only admins can send system messages")
    send_system_message(to_user_id, text)
    return {"status": "sent"}

@router.get(
    "/chat/private-history",
    response_model=List[ChatMessageOut],
    summary="Get private chat history",
    description="Returns the private chat history between two users. Only participants, moderators, or admins can view the conversation."
)
async def private_history(
    user_id: int = Query(...),
    other_id: int = Query(...),
    limit: int = 50,
    db=Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    # Дозволяємо лише учасникам діалогу або модераторам/адмінам
    allowed = current_user.get("user_id") in (user_id, other_id) or current_user.get("role", "user") in ("admin", "moderator")
    if not allowed:
        raise HTTPException(403, "Forbidden")
    query = (
        select(ChatMessage)
        .options(selectinload(ChatMessage.sender))
        .where(
            ChatMessage.channel == "private",
            ((ChatMessage.sender_id == user_id) & (ChatMessage.recipient_id == other_id))
            | ((ChatMessage.sender_id == other_id) & (ChatMessage.recipient_id == user_id)),
        )
        .order_by(ChatMessage.created_at.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    messages = result.scalars().all()
    return [chat_message_to_out(m) for m in messages] 


async def _broadcast_room_chat(room_id: int, payload: dict) -> None:
    sockets = list(_room_chat_connections.get(room_id, []))
    dead: List[WebSocket] = []
    text = json.dumps(payload)
    for ws in sockets:
        try:
            await ws.send_text(text)
        except Exception:
            dead.append(ws)
    for ws in dead:
        if ws in _room_chat_connections.get(room_id, []):
            _room_chat_connections[room_id].remove(ws)


@router.websocket("/ws/room/{room_id}")
async def ws_room_chat(room_id: int, websocket: WebSocket):
    token = websocket.query_params.get("token")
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
    _room_chat_connections.setdefault(room_id, []).append(websocket)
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
                parsed = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(parsed, dict):
                continue
            if str(parsed.get("type", "")).strip().lower() != "room_message":
                continue
            msg_text = str(parsed.get("text", "")).strip()
            if not msg_text:
                continue

            async with AsyncSessionLocal() as db:
                msg = await BattleRoomService(db).send_chat_message(room_id, int(user_id), msg_text)
            payload = {
                "type": "room_message",
                "room_id": room_id,
                "sender_id": msg["sender_id"],
                "text": msg["text"],
                "created_at": msg["created_at"],
            }
            await _broadcast_room_chat(room_id, payload)
    except WebSocketDisconnect:
        sockets = _room_chat_connections.get(room_id, [])
        if websocket in sockets:
            sockets.remove(websocket)