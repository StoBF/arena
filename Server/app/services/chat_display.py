"""Chat sender display for WebSocket payloads and REST ChatMessageOut."""
from __future__ import annotations

from typing import Any, Dict, Optional

from app.database.models.models import ChatMessage
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.schemas.chat import ChatMessageOut


async def user_chat_ws_payload(user_id: int) -> Dict[str, Any]:
    """Merge into WS broadcast: sender_id, username, and nickname when set."""
    if not user_id:
        return {}
    uid = int(user_id)
    async with AsyncSessionLocal() as db:
        u: Optional[User] = await db.get(User, uid)
        if u is None:
            return {"sender_id": uid}
        out: Dict[str, Any] = {"sender_id": uid, "username": u.username}
        if u.nickname:
            out["nickname"] = u.nickname
        return out


def chat_message_to_out(m: ChatMessage) -> ChatMessageOut:
    nick = None
    un = None
    if m.sender is not None:
        un = m.sender.username
        nick = m.sender.nickname
    return ChatMessageOut(
        id=m.id,
        channel=m.channel,
        sender_id=m.sender_id,
        recipient_id=m.recipient_id,
        text=m.text,
        created_at=m.created_at,
        nickname=nick,
        username=un,
    )
