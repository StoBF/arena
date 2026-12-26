from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends, HTTPException, Query, Body
from jose import jwt, JWTError
from app.auth import oauth2_scheme, get_current_user_info
from app.database.models.user import User
from app.database.session import get_session, AsyncSessionLocal
from app.utils.jwt import decode_access_token
from sqlalchemy.future import select
from sqlalchemy import case, func, or_, update
from sqlalchemy.orm import selectinload
import json
from typing import Dict, List, Optional
from app.database.models.models import ChatMessage, OfflineMessage
from app.schemas.user import UserOut
from app.schemas.chat import ChatMessageOut, PrivateReadRequest
from app.core.redis_pubsub import redis_pubsub, publish_message, subscribe_channel
import asyncio
import logging
from app.services.notification import NotificationService
from app.services.battle_room_service import BattleRoomService
from app.services.chat_display import chat_message_to_out, user_chat_ws_payload

router = APIRouter()
# Registered only with SYSTEM_CHAT_WS_ENABLED: any player can broadcast through it.
system_ws_router = APIRouter()
from app.routers.chat_live import router as live_chat_router
router.include_router(live_chat_router)
from app.routers.chat_contacts import router as contact_router
router.include_router(contact_router)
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

@system_ws_router.websocket("/ws/system")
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
        async def replay_pending():
            async def send(payload):
                await websocket.send_text(json.dumps(payload))
            async with AsyncSessionLocal() as db:
                await NotificationService.send_offline_messages(int(user_id), db, send=send)

        async def save(data):
            # data is raw string containing json with to/text
            try:
                obj = json.loads(data)
            except json.JSONDecodeError:
                await websocket.send_text(json.dumps({"type": "error", "text": "Invalid JSON payload"}))
                return

            if not isinstance(obj, dict):
                await websocket.send_text(json.dumps({"type": "error", "text": "Invalid JSON payload"}))
                return
            tgt = obj.get("to")
            txt = obj.get("text")
            if type(tgt) is not int or tgt <= 0 or tgt == int(user_id):
                await websocket.send_text(json.dumps({"type": "error", "text": "Invalid recipient"}))
                return
            if not isinstance(txt, str) or not txt.strip() or len(txt) > 2000:
                await websocket.send_text(json.dumps({"type": "error", "text": "Message must contain 1 to 2000 characters"}))
                return
            txt = txt.strip()
            async with AsyncSessionLocal() as db:
                from app.services.chat_contacts import ensure_direct
                try:
                    await ensure_direct(db, int(user_id), tgt)
                except ValueError as exc:
                    await websocket.send_text(json.dumps({"type": "error", "text": str(exc)}))
                    return
                sender = await db.get(User, int(user_id))
                msg = ChatMessage(sender_id=int(user_id), text=txt, channel="private", recipient_id=tgt)
                db.add(msg)
                await db.flush()
                pending = OfflineMessage(sender=sender, sender_id=int(user_id), recipient_id=tgt,
                                         text=txt, chat_message_id=msg.id, created_at=msg.created_at)
                db.add(pending)
                await db.commit()
                payload = NotificationService.private_payload(pending)
            # Redis is an acceleration path. The durable inbox survives a failed
            # publish, disconnect, or another session closing its socket.
            try:
                await publish_message("private", payload, user_id=tgt)
            except Exception:
                logger.warning("[CHAT_PUBLISH_DEFERRED] message_id=%s", msg.id, exc_info=True)
            await websocket.send_text(json.dumps({**payload, "to": tgt, "status": "stored"}))

        await websocket_loop(websocket, "private", save, user_id=int(user_id), on_subscribed=replay_pending)
    except Exception as exc:
        logger.exception("[WS_PRIVATE_ERROR] user_id=%s error=%s", user_id, exc)
        await websocket.close(code=1011)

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
    limit: int = Query(50, ge=1, le=200),
    db=Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    query = (
        select(ChatMessage)
        .options(selectinload(ChatMessage.sender))
        .where(ChatMessage.channel == channel)
    )
    if channel == "private":
        viewer_id = int(current_user["user_id"])
        query = query.where(
            (ChatMessage.sender_id == viewer_id)
            | (ChatMessage.recipient_id == viewer_id)
        )
    if user_id:
        query = query.where(ChatMessage.sender_id == user_id)
    query = query.order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc()).limit(limit)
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
    limit: int = Query(50, ge=1, le=200),
    db=Depends(get_session),
    current_user=Depends(get_current_user_info)
):
    # Дозволяємо лише учасникам діалогу або модераторам/адмінам
    allowed = current_user.get("user_id") in (user_id, other_id) or current_user.get("role", "user") in ("admin", "moderator")
    if not allowed:
        raise HTTPException(403, "Forbidden")
    query = (
        select(ChatMessage, OfflineMessage.id)
        .outerjoin(OfflineMessage, (OfflineMessage.chat_message_id == ChatMessage.id)
                   & (OfflineMessage.recipient_id == int(current_user["user_id"])))
        .options(selectinload(ChatMessage.sender))
        .where(
            ChatMessage.channel == "private",
            ((ChatMessage.sender_id == user_id) & (ChatMessage.recipient_id == other_id))
            | ((ChatMessage.sender_id == other_id) & (ChatMessage.recipient_id == user_id)),
        )
        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
        .limit(limit)
    )
    result = await db.execute(query)
    return [chat_message_to_out(message).model_copy(update={"delivery_id": delivery_id})
            for message, delivery_id in result.all()]


@router.get("/chat/inbox")
async def private_inbox(
    limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0),
    db=Depends(get_session), current_user=Depends(get_current_user_info),
):
    viewer = int(current_user["user_id"])
    grouped = (select(OfflineMessage.sender_id.label("sender_id"),
                      func.count().label("unread_count"),
                      func.max(OfflineMessage.id).label("last_delivery_id"))
               .where(OfflineMessage.recipient_id == viewer, OfflineMessage.delivered.is_not(True), OfflineMessage.system_metadata.is_(None))
               .group_by(OfflineMessage.sender_id).subquery())
    total, unread = (await db.execute(select(func.count(), func.coalesce(func.sum(grouped.c.unread_count), 0)))).one()
    rows = (await db.execute(
        select(grouped, User.nickname, User.username, OfflineMessage.text.label("latest_text"),
               OfflineMessage.created_at)
        .join(User, User.id == grouped.c.sender_id)
        .join(OfflineMessage, OfflineMessage.id == grouped.c.last_delivery_id)
        .order_by(grouped.c.last_delivery_id.desc()).limit(limit).offset(offset)
    )).mappings().all()
    return {"items": [dict(row) for row in rows], "total": total, "unread_count": unread,
            "limit": limit, "offset": offset}


@router.get("/chat/conversations")
async def private_conversations(
    limit: int = Query(50, ge=1, le=100),
    db=Depends(get_session), current_user=Depends(get_current_user_info),
):
    """The viewer's own private conversations, newest first, read or unread."""
    viewer = int(current_user["user_id"])
    peer = case((ChatMessage.sender_id == viewer, ChatMessage.recipient_id), else_=ChatMessage.sender_id)
    newest = (select(peer.label("user_id"), func.max(ChatMessage.id).label("message_id"))
              .where(ChatMessage.channel == "private",
                     or_(ChatMessage.sender_id == viewer, ChatMessage.recipient_id == viewer))
              .group_by(peer).subquery())
    rows = (await db.execute(
        select(newest.c.user_id, User.nickname, ChatMessage.text.label("latest_text"), ChatMessage.created_at)
        .join(User, User.id == newest.c.user_id)
        .join(ChatMessage, ChatMessage.id == newest.c.message_id)
        .order_by(newest.c.message_id.desc()).limit(limit)
    )).mappings().all()
    return {"items": [dict(row) for row in rows]}


@router.post("/chat/private-read")
async def private_read(
    request: PrivateReadRequest, db=Depends(get_session), current_user=Depends(get_current_user_info),
):
    viewer = int(current_user["user_id"])
    result = await db.execute(update(OfflineMessage).where(
        OfflineMessage.recipient_id == viewer, OfflineMessage.sender_id == request.sender_id,
        OfflineMessage.id <= request.through_delivery_id, OfflineMessage.delivered.is_not(True),
    ).values(delivered=True))
    await db.commit()
    try:
        await publish_message("private", {"type": "private_read", "sender_id": request.sender_id,
                                          "through_delivery_id": request.through_delivery_id}, user_id=viewer)
    except Exception:
        logger.warning("[CHAT_READ_SYNC_DEFERRED] user_id=%s", viewer, exc_info=True)
    return {"read_count": result.rowcount}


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


@router.get("/chat/system-history")
async def system_history(limit: int = Query(100, ge=1, le=200), offset: int = Query(0, ge=0),
                         db=Depends(get_session), current_user=Depends(get_current_user_info)):
    viewer = int(current_user["user_id"])
    condition = (OfflineMessage.recipient_id == viewer, OfflineMessage.system_metadata.is_not(None))
    total = await db.scalar(select(func.count()).select_from(OfflineMessage).where(*condition))
    rows = (await db.scalars(select(OfflineMessage).where(*condition).order_by(OfflineMessage.id.desc())
        .limit(limit).offset(offset))).all()
    return {"items": [{"id": row.chat_message_id, "delivery_id": row.id, "sender_id": 0,
        "type": "system", "channel": "system", "nickname": "System", "text": row.text,
        "created_at": row.created_at.isoformat(), "delivered": bool(row.delivered),
        "system_metadata": row.system_metadata} for row in rows], "total": total, "limit": limit, "offset": offset}


@router.post("/chat/system-read")
async def system_read(delivery_id: int = Body(..., embed=True, gt=0),
                      db=Depends(get_session), current_user=Depends(get_current_user_info)):
    from sqlalchemy import update
    changed = await db.execute(update(OfflineMessage).where(OfflineMessage.id == delivery_id,
        OfflineMessage.recipient_id == int(current_user["user_id"]),
        OfflineMessage.system_metadata.is_not(None)).values(delivered=True))
    await db.commit()
    return {"read_count": changed.rowcount}
