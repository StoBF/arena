from __future__ import annotations

from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import select

from app.database.models.battle_room import (
    BattleRoom,
    BattleRoomStatus,
    TacticalRoomChatMessage,
)
from app.database.models.user import User
from app.routers import battle_room as battle_room_router
from app.utils.jwt import create_access_token


def _auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


async def _create_user(async_session, prefix: str) -> tuple[User, str]:
    suffix = uuid4().hex[:8]
    user = User(
        username=f"{prefix}_{suffix}",
        email=f"{prefix}_{suffix}@example.com",
        nickname=f"{prefix.capitalize()} {suffix[:4]}",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add(user)
    await async_session.commit()
    await async_session.refresh(user)
    token = create_access_token({"sub": str(user.id), "role": user.role})
    return user, token


async def _create_room(async_session, user_a: User, user_b: User) -> BattleRoom:
    room = BattleRoom(
        creator_id=user_a.id,
        status=BattleRoomStatus.planning,
        team_a_ids=[user_a.id],
        team_b_ids=[user_b.id],
        team_a_hero_ids=[],
        team_b_hero_ids=[],
        ready_a=[],
        ready_b=[],
    )
    async_session.add(room)
    await async_session.commit()
    await async_session.refresh(room)
    return room


@pytest.mark.asyncio
async def test_tactical_room_chat_persists_history_and_broadcasts(
    test_client: AsyncClient,
    async_session,
    monkeypatch,
):
    user_a, token_a = await _create_user(async_session, "room_chat_a")
    user_b, token_b = await _create_user(async_session, "room_chat_b")
    room = await _create_room(async_session, user_a, user_b)
    emitted: list[tuple[int, dict]] = []

    async def fake_emit(room_id: int, payload: dict) -> None:
        emitted.append((room_id, payload))

    monkeypatch.setattr(battle_room_router, "emit_room_chat_event", fake_emit)

    first = await test_client.post(
        f"/battle/room/{room.id}/chat/message",
        json={"text": "hello from A"},
        headers=_auth(token_a),
    )
    assert first.status_code == 200
    body = first.json()
    assert body["id"] > 0
    assert body["message_id"] == body["id"]
    assert body["sender_user_id"] == user_a.id
    assert body["sender_name"] == user_a.nickname
    assert body["text"] == "hello from A"
    assert body["created_at"]

    row = (
        await async_session.execute(
            select(TacticalRoomChatMessage).where(TacticalRoomChatMessage.id == body["id"])
        )
    ).scalars().one()
    assert row.room_id == room.id
    assert row.body == "hello from A"

    assert len(emitted) == 1
    assert emitted[0][0] == room.id
    assert emitted[0][1]["id"] == body["id"]

    second = await test_client.post(
        f"/battle/room/{room.id}/chat/message",
        json={"text": "hello from B"},
        headers=_auth(token_b),
    )
    assert second.status_code == 200

    history = await test_client.get(
        f"/battle/room/{room.id}/chat/history",
        headers=_auth(token_b),
    )
    assert history.status_code == 200
    items = history.json()["items"]
    assert [item["text"] for item in items] == ["hello from A", "hello from B"]
    assert all(item["id"] == item["message_id"] for item in items)


@pytest.mark.asyncio
async def test_tactical_room_chat_non_participant_cannot_read_or_send(
    test_client: AsyncClient,
    async_session,
):
    user_a, token_a = await _create_user(async_session, "room_chat_owner")
    user_b, _token_b = await _create_user(async_session, "room_chat_other")
    _outsider, outsider_token = await _create_user(async_session, "room_chat_out")
    room = await _create_room(async_session, user_a, user_b)

    read = await test_client.get(
        f"/battle/room/{room.id}/chat/history",
        headers=_auth(outsider_token),
    )
    assert read.status_code == 403

    send = await test_client.post(
        f"/battle/room/{room.id}/chat/message",
        json={"text": "not allowed"},
        headers=_auth(outsider_token),
    )
    assert send.status_code == 403

    valid = await test_client.post(
        f"/battle/room/{room.id}/chat/message",
        json={"text": "allowed"},
        headers=_auth(token_a),
    )
    assert valid.status_code == 200
