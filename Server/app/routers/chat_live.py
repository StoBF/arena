"""Durable ordinary chat stream, independent of optional Redis acceleration.

The shared table lock makes every read a committed high-water mark, including
legacy writers: an allocated ID in an uncommitted INSERT cannot be skipped.
Locks are held only for the query, never across socket IO or the polling delay.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from jose import jwt, JWTError
from sqlalchemy import select, func, text, or_
from sqlalchemy.orm import selectinload

from app.auth import get_current_user_info
from app.core.config import settings
from app.database.models.models import ChatMessage, OfflineMessage
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services.chat_display import chat_message_to_out
from app.utils.jwt import get_user_id_from_token, decode_access_token

router = APIRouter()
CHANNELS = {"general", "trade", "private"}


def session_claims(ticket, viewer):
    try:
        claims = jwt.decode(ticket, settings.JWT_SECRET_KEY, algorithms=[settings.JWT_ALGORITHM])
        if (claims.get("type") != "chat_session" or int(claims["sub"]) != viewer
                or type(claims.get("floor")) is not int or claims["floor"] < 0):
            raise ValueError("session owner")
        return claims
    except (JWTError, ValueError, KeyError, TypeError):
        raise HTTPException(403, "Chat session is invalid or belongs to another account")


async def committed_read(db):
    # PostgreSQL only. No SQLite approximation of transaction evidence.
    await db.execute(text("SET LOCAL lock_timeout = '2s'"))
    await db.execute(text("LOCK TABLE chat_messages IN SHARE MODE"))


@router.post("/chat/session")
async def open_session(user=Depends(get_current_user_info)):
    async with AsyncSessionLocal() as db:
        await committed_read(db)
        floor = int(await db.scalar(select(func.coalesce(func.max(ChatMessage.id), 0))))
        await db.commit()
    claims = {"sub": str(user["user_id"]), "type": "chat_session", "floor": floor,
              "sid": str(uuid4()), "exp": datetime.now(timezone.utc) + timedelta(days=7)}
    return {"session": jwt.encode(claims, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM),
            "cursor": floor, "session_id": claims["sid"]}


async def read_page(viewer, channel, floor, after):
    if channel not in CHANNELS:
        raise HTTPException(422, "Unsupported ordinary chat channel")
    async with AsyncSessionLocal() as db:
        account = await db.get(User, viewer)
        if account is None or not account.is_active:
            raise HTTPException(403, "Account unavailable")
        await committed_read(db)
        query = (select(ChatMessage, OfflineMessage.id)
                 .outerjoin(OfflineMessage, (OfflineMessage.chat_message_id == ChatMessage.id)
                            & (OfflineMessage.recipient_id == viewer))
                 .options(selectinload(ChatMessage.sender))
                 .where(ChatMessage.channel == channel, ChatMessage.id > max(floor, after),
                        ChatMessage.system_metadata.is_(None)))
        if channel == "private":
            query = query.where(or_(ChatMessage.sender_id == viewer, ChatMessage.recipient_id == viewer))
        rows = (await db.execute(query.order_by(ChatMessage.id).limit(200))).all()
        items = []
        for message, delivery in rows:
            item = chat_message_to_out(message).model_dump(mode="json")
            if channel == "private":
                item.update(type="private", delivery_id=delivery)
            items.append(item)
        await db.commit()
        return {"items": items, "cursor": int(items[-1]["id"]) if items else max(floor, after),
                "has_more": len(items) == 200}


@router.get("/chat/live")
async def live_page(session: str, channel: str, after: int = Query(0, ge=0),
                    user=Depends(get_current_user_info)):
    claims = session_claims(session, int(user["user_id"]))
    return await read_page(int(user["user_id"]), channel, int(claims["floor"]), after)


@router.get("/chat/live-inbox")
async def live_inbox(session: str, user=Depends(get_current_user_info)):
    viewer = int(user["user_id"])
    claims = session_claims(session, viewer)
    async with AsyncSessionLocal() as db:
        grouped = (select(OfflineMessage.sender_id.label("sender_id"), func.count().label("unread_count"),
                          func.max(OfflineMessage.id).label("last_delivery_id"))
                   .where(OfflineMessage.recipient_id == viewer, OfflineMessage.delivered.is_not(True),
                          OfflineMessage.system_metadata.is_(None), OfflineMessage.chat_message_id > claims["floor"])
                   .group_by(OfflineMessage.sender_id).subquery())
        rows = (await db.execute(select(grouped, User.nickname, User.username,
                                        OfflineMessage.text.label("latest_text"))
                                 .join(User, User.id == grouped.c.sender_id)
                                 .join(OfflineMessage, OfflineMessage.id == grouped.c.last_delivery_id)
                                 .order_by(grouped.c.last_delivery_id.desc()).limit(200))).mappings().all()
        return {"items": [dict(row) for row in rows], "unread_count": sum(row["unread_count"] for row in rows)}


async def store_message(viewer, channel, request, *, session_floor=None):
    if not isinstance(request, dict):
        raise ValueError("Invalid message")
    nonce = str(UUID(str(request.get("nonce", ""))))
    body = request.get("text")
    if not isinstance(body, str) or not body.strip() or len(body) > 2000 or "\x00" in body:
        raise ValueError("Message must contain 1 to 2000 characters")
    target = request.get("to") if channel == "private" else None
    if channel == "private" and (type(target) is not int or target <= 0 or target == viewer):
        raise ValueError("Invalid recipient")
    key = f"live:{viewer}:{nonce}"
    async with AsyncSessionLocal() as db:
        # Existing unique event_key is the canonical idempotency authority.
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})
        sender = await db.get(User, viewer)
        if sender is None or not sender.is_active:
            raise ValueError("Account unavailable")
        old = await db.scalar(select(ChatMessage).where(ChatMessage.event_key == key))
        if old is not None:
            if (old.channel, old.recipient_id, old.text) != (channel, target, body.strip()):
                raise ValueError("Message intent conflicts with an already stored message")
            return old.id, nonce
        if target is not None:
            from app.services.chat_contacts import ensure_direct
            await ensure_direct(db, viewer, target, session_floor)
        message = ChatMessage(sender_id=viewer, recipient_id=target, channel=channel,
                              text=body.strip(), event_key=key)
        db.add(message)
        await db.flush()
        if target is not None:
            db.add(OfflineMessage(sender_id=viewer, recipient_id=target,
                                  text=message.text, chat_message_id=message.id))
        await db.commit()
        return message.id, nonce


@router.websocket("/ws/live")
async def live_socket(websocket: WebSocket):
    token = websocket.query_params.get("token", "")
    viewer = get_user_id_from_token(token)
    channel = websocket.query_params.get("channel", "")
    try:
        if not viewer or channel not in CHANNELS:
            raise HTTPException(403)
        claims = session_claims(websocket.query_params.get("session", ""), viewer)
        after = max(int(claims["floor"]), int(websocket.query_params.get("after", 0)))
        async with AsyncSessionLocal() as db:
            await get_current_user_info(token=token, session=db)
    except (HTTPException, ValueError):
        await websocket.close(code=1008)
        return
    await websocket.accept()
    receive = asyncio.create_task(websocket.receive_text())
    try:
        while True:
            # Recheck expiry; a renewed access token reconnects to the same cursor.
            if decode_access_token(token) is None:
                await websocket.close(code=1008)
                return
            page = await read_page(viewer, channel, int(claims["floor"]), after)
            for item in page["items"]:
                await websocket.send_json(item)
            after = page["cursor"]
            await websocket.send_json({"type": "cursor", "cursor": after})
            if page["has_more"]:
                continue
            done, _ = await asyncio.wait({receive}, timeout=0.15)
            if done:
                raw = receive.result()
                request = None
                try:
                    request = json.loads(raw)
                    identifier, nonce = await store_message(viewer, channel, request, session_floor=int(claims["floor"]))
                    await websocket.send_json({"type": "stored", "id": identifier, "nonce": nonce})
                except (ValueError, TypeError, json.JSONDecodeError) as exc:
                    payload = {"type": "error", "text": str(exc)}
                    if isinstance(request, dict) and isinstance(request.get("nonce"), str):
                        payload["nonce"] = request["nonce"][:36]
                    await websocket.send_json(payload)
                receive = asyncio.create_task(websocket.receive_text())
    except WebSocketDisconnect:
        pass
    except RuntimeError as exc:
        # ASGI can observe a peer close between the cursor read and send.
        # Starlette/uvicorn then reject the pending send rather than raising
        # WebSocketDisconnect; don't hide unrelated runtime failures.
        if "after sending 'websocket.close'" not in str(exc):
            raise
    except HTTPException:
        await websocket.close(code=1008)
    finally:
        receive.cancel()
        await asyncio.gather(receive, return_exceptions=True)
