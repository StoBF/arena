from uuid import uuid4
import json
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select

from app.database.models.chat_contact import ContactPermission
from app.database.models.models import ChatMessage
from app.database.models.user import User
from app.utils.jwt import create_access_token


@pytest.fixture
async def conversations(async_session):
    users = []
    for _ in range(3):
        name = "chat_" + uuid4().hex[:12]
        users.append(User(username=name, nickname=name, email=f"{name}@example.com"))
    async_session.add_all(users)
    await async_session.flush()
    a, b, c = users
    messages = [
        ChatMessage(channel="private", sender_id=a.id, recipient_id=b.id, text="a to b"),
        ChatMessage(channel="private", sender_id=b.id, recipient_id=a.id, text="b to a"),
        ChatMessage(channel="private", sender_id=b.id, recipient_id=c.id, text="b to c"),
        ChatMessage(channel="general", sender_id=c.id, text="public"),
    ]
    async_session.add_all(messages)
    await async_session.commit()
    return users, messages


def headers(user):
    token = create_access_token({"sub": str(user.id), "role": user.role})
    return {"Authorization": f"Bearer {token}"}


async def test_generic_private_history_is_scoped_to_viewer(test_client, conversations):
    (a, b, c), messages = conversations
    for viewer, expected in [(a, messages[:2]), (c, [messages[2]])]:
        response = await test_client.get("/chat/history?channel=private", headers=headers(viewer))
        assert response.status_code == 200
        assert {m["id"] for m in response.json()} == {m.id for m in expected}
    response = await test_client.get(
        f"/chat/history?channel=private&user_id={b.id}", headers=headers(a)
    )
    assert [m["id"] for m in response.json()] == [messages[1].id]


async def test_private_dialog_includes_both_directions_and_rejects_outsider(test_client, conversations):
    (a, b, c), messages = conversations
    url = f"/chat/private-history?user_id={a.id}&other_id={b.id}"
    response = await test_client.get(url, headers=headers(a))
    assert response.status_code == 200
    assert {m["id"] for m in response.json()} == {m.id for m in messages[:2]}
    assert (await test_client.get(url, headers=headers(c))).status_code == 403


async def test_public_history_remains_shared(test_client, conversations):
    (a, _, c), messages = conversations
    response = await test_client.get(
        f"/chat/history?channel=general&user_id={c.id}", headers=headers(a)
    )
    assert response.status_code == 200
    assert [m["id"] for m in response.json()] == [messages[3].id]
    assert response.json()[0]["nickname"] == c.nickname


@pytest.mark.parametrize("limit", [0, -1, 201])
@pytest.mark.parametrize("endpoint", ["/chat/history?channel=general", "/chat/private-history?user_id=1&other_id=2"])
async def test_history_rejects_unbounded_limits(test_client, test_user_token, endpoint, limit):
    response = await test_client.get(
        f"{endpoint}&limit={limit}", headers={"Authorization": f"Bearer {test_user_token}"}
    )
    assert response.status_code == 422


async def test_private_socket_rejects_invalid_payloads_then_accepts_valid_message(
    monkeypatch, conversations, async_session
):
    from app.routers import chat

    (a, b, _), _ = conversations
    replies = []
    # Archived messages are not consent: a fresh valid message needs it explicitly.
    async_session.add(ContactPermission(low_id=min(a.id, b.id), high_id=max(a.id, b.id)))
    await async_session.commit()

    class Socket:
        query_params = {"token": "test"}
        accept = AsyncMock()
        close = AsyncMock()

        async def send_text(self, raw):
            replies.append(json.loads(raw))

    async def drive_socket(websocket, channel, save, user_id, on_subscribed=None):
        assert channel == "private" and user_id == a.id
        for raw in [
            "not json", "[]", "null",
            json.dumps({"to": True, "text": "bad"}),
            json.dumps({"to": str(b.id), "text": "bad"}),
            json.dumps({"to": a.id, "text": "bad"}),
            json.dumps({"to": b.id, "text": " "}),
            json.dumps({"to": b.id, "text": 5}),
            json.dumps({"to": b.id, "text": "x" * 2001}),
            json.dumps({"to": 999999999, "text": "bad"}),
        ]:
            await save(raw)
        await save(json.dumps({"to": b.id, "text": "  valid private message  "}))

    monkeypatch.setattr(chat, "get_user_id_from_token", lambda _token: a.id)
    monkeypatch.setattr(chat, "websocket_loop", drive_socket)
    monkeypatch.setattr(chat.NotificationService, "send_offline_messages", AsyncMock())
    socket = Socket()
    await chat.ws_private(socket)
    assert [reply["type"] for reply in replies] == ["error"] * 10 + ["private"]
    assert {key: replies[-1][key] for key in ("type", "to", "text")} == {
        "type": "private", "to": b.id, "text": "valid private message"
    }
    assert replies[-1]["id"] > 0 and replies[-1]["delivery_id"] > 0
    assert replies[-1]["status"] == "stored"
    socket.close.assert_not_called()
    rows = (await async_session.execute(select(ChatMessage).where(ChatMessage.sender_id == a.id))).scalars().all()
    assert {row.text for row in rows} == {"a to b", "valid private message"}
