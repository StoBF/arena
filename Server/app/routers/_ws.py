"""Utility functions for WebSocket handlers.

This module encapsulates the common subscribe/publish loop used by chat
endpoints.  Handlers pass a Redis channel name and a callback to persist
incoming messages; the helper deals with task lifecycle and cancellation.
"""
import asyncio
import json
import logging
from typing import Optional

from fastapi import WebSocket, WebSocketDisconnect
from app.core.redis_pubsub import publish_message, subscribe_channel
from app.services.chat_display import user_chat_ws_payload


logger = logging.getLogger(__name__)


async def websocket_loop(
    websocket: WebSocket,
    channel: str,
    save_callback,
    *,
    user_id: int = 0,
    on_subscribed=None,
):
    """Generic websocket loop.

    * ``channel`` is the Redis pub/sub channel to which this socket is
      subscribed.
    * ``save_callback`` is a coroutine that accepts a single argument (the raw
      text received) and persists it (usually inserting a ChatMessage row).
    * ``user_id`` is the authenticated sender; included in each broadcast
      payload so clients can render author information.

    The loop handles binary frames transparently: if the client sends a binary
    frame (e.g. Godot WebSocketPeer default write mode) the bytes are decoded
    to UTF-8 and treated as text.  Text frames are used directly.
    """
    send_task = None
    try:
        # Private inbox is per-user; general/trade/system use shared Redis keys.
        _listen_user_id: Optional[int] = int(user_id) if channel == "private" and user_id else None

        async def sender():
            options = {"on_subscribed": on_subscribed} if on_subscribed is not None else {}
            try:
                async for msg in subscribe_channel(channel, _listen_user_id, **options):
                    # msg may be a dict (normal case) or a raw string (legacy)
                    if isinstance(msg, dict):
                        await websocket.send_text(json.dumps(msg))
                    else:
                        await websocket.send_text(json.dumps({"text": str(msg), "channel": channel}))
            except Exception:
                logger.exception("[WS_SUBSCRIPTION_ERROR] channel=%s user_id=%s", channel, user_id)
                try:
                    await websocket.close(code=1011)
                except RuntimeError:
                    pass

        send_task = asyncio.create_task(sender())

        while True:
            message = await websocket.receive()
            msg_type = message.get("type")
            if msg_type == "websocket.disconnect":
                break
            if msg_type != "websocket.receive":
                continue

            # Accept both text frames and binary frames (Godot sends binary by default).
            data = message.get("text")
            if data is None:
                raw_bytes = message.get("bytes")
                if raw_bytes:
                    data = raw_bytes.decode("utf-8", errors="replace")
            if not data:
                continue

            await save_callback(data)

            # Private delivery is handled inside save_callback (targeted publish per recipient).
            if channel == "private":
                continue

            # Broadcast a structured dict so clients receive author information.
            payload: dict = {"text": data, "channel": channel}
            if user_id:
                extra = await user_chat_ws_payload(int(user_id))
                payload.update(extra)
            await publish_message(channel, payload)

    except WebSocketDisconnect:
        logger.info("[WS_DISCONNECT] channel=%s user_id=%s", channel, user_id)
    except Exception as exc:
        logger.exception("[WS_ERROR] channel=%s user_id=%s error=%s", channel, user_id, exc)
        try:
            await websocket.close(code=1011)
        except Exception:
            pass
    finally:
        if send_task:
            send_task.cancel()
            await asyncio.gather(send_task, return_exceptions=True)
