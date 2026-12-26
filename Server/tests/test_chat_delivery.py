import asyncio
import json
from uuid import uuid4
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select, func, update

from app.database.models.chat_contact import ContactPermission
from app.database.models.models import ChatMessage, OfflineMessage
from app.database.models.user import User
from app.services.notification import NotificationService
from app.utils.jwt import create_access_token


def auth(user):
    return {"Authorization": "Bearer " + create_access_token({"sub": str(user.id), "role": user.role})}


@pytest.fixture
async def inbox_world(async_session):
    users = [User(username="inbox_" + uuid4().hex, nickname="Reader " + uuid4().hex[:8],
                  email=uuid4().hex + "@example.com") for _ in range(3)]
    async_session.add_all(users)
    await async_session.commit()
    return users


async def queue_message(db, sender, recipient, text):
    message = ChatMessage(sender=sender, recipient_id=recipient.id, channel="private", text=text)
    db.add(message)
    await db.flush()
    receipt = OfflineMessage(sender=sender, recipient_id=recipient.id, text=text,
                             chat_message_id=message.id, created_at=message.created_at)
    db.add(receipt)
    await db.commit()
    return message, receipt


async def test_inbox_and_read_are_scoped_idempotent_and_cutoff_safe(test_client, async_session, inbox_world):
    a, b, c = inbox_world
    _, first = await queue_message(async_session, a, b, "first")
    _, second = await queue_message(async_session, a, b, "second")
    _, other = await queue_message(async_session, c, b, "other sender")
    inbox = (await test_client.get("/chat/inbox?limit=1", headers=auth(b))).json()
    assert inbox["unread_count"] == 3 and inbox["total"] == 2
    assert len(inbox["items"]) == 1
    assert inbox["items"][0]["sender_id"] == c.id
    assert (await test_client.get("/chat/inbox", headers=auth(a))).json()["unread_count"] == 0
    body = {"sender_id": a.id, "through_delivery_id": second.id}
    assert (await test_client.post("/chat/private-read", json=body, headers=auth(c))).json()["read_count"] == 0
    assert (await test_client.post("/chat/private-read", json=body, headers=auth(b))).json()["read_count"] == 2
    assert (await test_client.post("/chat/private-read", json=body, headers=auth(b))).json()["read_count"] == 0
    _, later = await queue_message(async_session, a, b, "arrived later")
    await test_client.post("/chat/private-read", json=body, headers=auth(b))
    inbox = (await test_client.get("/chat/inbox", headers=auth(b))).json()
    assert inbox["unread_count"] == 2
    assert {row["last_delivery_id"] for row in inbox["items"]} == {other.id, later.id}
    assert (await test_client.get("/chat/inbox")).status_code == 401


async def test_message_sent_while_away_is_found_after_a_new_login(test_client, async_session, inbox_world):
    a, b, c = inbox_world
    await queue_message(async_session, b, a, "older question")
    message, receipt = await queue_message(async_session, a, b, "Поки тебе не було 🔥")
    # A new login starts a new chat session after both messages.
    assert (await test_client.post("/chat/session", headers=auth(b))).json()["cursor"] >= message.id
    [unread] = (await test_client.get("/chat/inbox", headers=auth(b))).json()["items"]
    assert unread["sender_id"] == a.id and unread["nickname"] == a.nickname
    assert unread["latest_text"] == "Поки тебе не було 🔥" and unread["created_at"][:16] == message.created_at.isoformat()[:16]
    # The conversation stays available to both players after it was read, and to nobody else.
    await test_client.post("/chat/private-read", json={"sender_id": a.id, "through_delivery_id": receipt.id}, headers=auth(b))
    for viewer, peer in ((a, b), (b, a)):
        [row] = (await test_client.get("/chat/conversations", headers=auth(viewer))).json()["items"]
        assert (row["user_id"], row["nickname"], row["latest_text"]) == (peer.id, peer.nickname, "Поки тебе не було 🔥")
    assert (await test_client.get("/chat/conversations", headers=auth(c))).json() == {"items": []}
    assert (await test_client.get("/chat/conversations")).status_code == 401


async def test_history_exposes_receipts_only_to_recipient(test_client, async_session, inbox_world):
    a, b, _ = inbox_world
    message, receipt = await queue_message(async_session, a, b, "private receipt")
    url = f"/chat/private-history?user_id={a.id}&other_id={b.id}"
    recipient_rows = (await test_client.get(url, headers=auth(b))).json()
    sender_rows = (await test_client.get(url, headers=auth(a))).json()
    assert recipient_rows[0]["id"] == message.id
    assert recipient_rows[0]["delivery_id"] == receipt.id
    assert sender_rows[0]["delivery_id"] is None


async def test_disconnect_during_backlog_does_not_lose_receipts(async_session, inbox_world, test_client):
    a, b, _ = inbox_world
    message, receipt = await queue_message(async_session, a, b, "survives disconnect")
    failing_send = AsyncMock(side_effect=ConnectionError("client disconnected"))
    with pytest.raises(ConnectionError):
        await NotificationService.send_offline_messages(b.id, async_session, send=failing_send)
    captured = []
    async def receive(payload):
        captured.append(payload)
    for _ in range(2):
        await NotificationService.send_offline_messages(b.id, async_session, send=receive)
    assert len(captured) == 2
    assert captured[0] == captured[1]
    assert captured[0]["id"] == message.id and captured[0]["delivery_id"] == receipt.id
    assert captured[0]["offline"] is True
    await test_client.post("/chat/private-read", json={"sender_id": a.id, "through_delivery_id": receipt.id}, headers=auth(b))
    recipient_id, message_id = b.id, message.id
    async_session.expire_all()
    captured.clear()
    await NotificationService.send_offline_messages(recipient_id, async_session, send=receive)
    assert captured == []
    assert await async_session.get(ChatMessage, message_id) is not None


async def test_legacy_pending_rows_survive_and_can_be_read(async_session, inbox_world, test_client):
    a, b, _ = inbox_world
    legacy = OfflineMessage(sender=a, recipient_id=b.id, text="legacy")
    async_session.add(legacy)
    await async_session.commit()
    # Legacy nullable flags are not evidence that the recipient read the row.
    await async_session.execute(update(OfflineMessage).where(OfflineMessage.id == legacy.id).values(delivered=None))
    await async_session.commit()
    send = AsyncMock()
    await NotificationService.send_offline_messages(b.id, async_session, send=send)
    payload = send.call_args.args[0]
    assert payload["id"] == 0 and payload["delivery_id"] == legacy.id
    response = await test_client.post("/chat/private-read", json={"sender_id": a.id, "through_delivery_id": legacy.id}, headers=auth(b))
    assert response.json()["read_count"] == 1


async def allow_contact(db, first, second):
    low, high = sorted((first.id, second.id))
    db.add(ContactPermission(low_id=low, high_id=high))
    await db.commit()


async def test_publish_failure_keeps_message_and_receipt_atomic(monkeypatch, async_session, inbox_world):
    from app.routers import chat
    a, b, _ = inbox_world
    await allow_contact(async_session, a, b)
    replies = []
    class Socket:
        query_params = {"token": "test"}
        accept = AsyncMock()
        close = AsyncMock()
        async def send_text(self, raw):
            replies.append(json.loads(raw))
    async def drive(websocket, channel, save, user_id, on_subscribed):
        await save(json.dumps({"to": b.id, "text": "persist before publish"}))
    monkeypatch.setattr(chat, "get_user_id_from_token", lambda _token: a.id)
    monkeypatch.setattr(chat, "websocket_loop", drive)
    monkeypatch.setattr(chat, "publish_message", AsyncMock(side_effect=ConnectionError("Redis unavailable")))
    socket = Socket()
    await chat.ws_private(socket)
    socket.close.assert_not_called()
    assert replies[-1]["status"] == "stored"
    pending = await async_session.get(OfflineMessage, replies[-1]["delivery_id"])
    assert pending.chat_message_id == replies[-1]["id"] and not pending.delivered
    assert (await async_session.get(ChatMessage, pending.chat_message_id)).text == pending.text


async def test_subscription_precedes_backlog_and_is_cleaned_up(monkeypatch):
    from app.core import redis_pubsub as module
    trace = []
    class PubSub:
        async def subscribe(self, _channel): trace.append("subscribed")
        async def unsubscribe(self, _channel): trace.append("unsubscribed")
        async def close(self): trace.append("closed")
        async def listen(self):
            yield {"type": "message", "data": json.dumps({"text": "live"})}
    class Redis:
        def pubsub(self): return PubSub()
    monkeypatch.setattr(module, "redis_pubsub", Redis())
    async def backlog(): trace.append("backlog")
    stream = module.subscribe_channel("private", 123, on_subscribed=backlog)
    assert await anext(stream) == {"text": "live"}
    await stream.aclose()
    assert trace == ["subscribed", "backlog", "unsubscribed", "closed"]


@pytest.mark.parametrize("body", [
    {"sender_id": True, "through_delivery_id": 1},
    {"sender_id": 1, "through_delivery_id": 0},
    {"sender_id": 1, "through_delivery_id": "1"},
])
async def test_read_rejects_invalid_receipts(test_client, test_user_token, body):
    response = await test_client.post("/chat/private-read", json=body,
                                      headers={"Authorization": f"Bearer {test_user_token}"})
    assert response.status_code == 422


async def test_receipt_insert_failure_rolls_back_chat_history(monkeypatch, async_session, inbox_world):
    from sqlalchemy import event
    from app.routers import chat
    a, b, _ = inbox_world
    await allow_contact(async_session, a, b)
    class Socket:
        query_params = {"token": "test"}
        accept = AsyncMock()
        close = AsyncMock()
        send_text = AsyncMock()
    async def drive(websocket, channel, save, user_id, on_subscribed):
        await save(json.dumps({"to": b.id, "text": "must roll back"}))
    def reject_receipt(_mapper, _connection, _target):
        raise RuntimeError("injected receipt write failure")
    monkeypatch.setattr(chat, "get_user_id_from_token", lambda _token: a.id)
    monkeypatch.setattr(chat, "websocket_loop", drive)
    event.listen(OfflineMessage, "before_insert", reject_receipt)
    socket = Socket()
    try:
        await chat.ws_private(socket)
    finally:
        event.remove(OfflineMessage, "before_insert", reject_receipt)
    socket.close.assert_awaited_once_with(code=1011)
    socket.send_text.assert_not_called()
    assert (await async_session.execute(select(ChatMessage).where(ChatMessage.sender_id == a.id))).scalars().all() == []


async def test_subscription_failure_closes_socket_for_client_retry(monkeypatch):
    from app.routers import _ws
    closed = asyncio.Event()
    class Socket:
        async def close(self, code):
            assert code == 1011
            closed.set()
        async def receive(self):
            await closed.wait()
            return {"type": "websocket.disconnect"}
    async def broken_subscription(_channel, _user_id):
        raise ConnectionError("Redis disconnected")
        yield  # async generator contract
    monkeypatch.setattr(_ws, "subscribe_channel", broken_subscription)
    await asyncio.wait_for(_ws.websocket_loop(Socket(), "private", AsyncMock(), user_id=10), 1)
    assert closed.is_set()


async def test_late_receipt_below_read_cutoff_remains_unread(test_client, async_session, inbox_world):
    a, b, _ = inbox_world
    high_id = int(await async_session.scalar(select(func.coalesce(func.max(OfflineMessage.id), 0)))) + 100
    first = OfflineMessage(id=high_id, sender=a, recipient_id=b.id, text="committed first")
    async_session.add(first)
    await async_session.commit()
    body = {"sender_id": a.id, "through_delivery_id": high_id}
    assert (await test_client.post("/chat/private-read", json=body, headers=auth(b))).json()["read_count"] == 1
    late = OfflineMessage(id=high_id - 1, sender=a, recipient_id=b.id, text="committed later")
    async_session.add(late)
    await async_session.commit()
    inbox = (await test_client.get("/chat/inbox", headers=auth(b))).json()
    assert inbox["unread_count"] == 1 and inbox["items"][0]["last_delivery_id"] == high_id - 1
    assert (await test_client.post("/chat/private-read", json=body, headers=auth(b))).json()["read_count"] == 1
