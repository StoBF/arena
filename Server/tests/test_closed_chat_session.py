"""Real PostgreSQL cursor/authorization/idempotence boundaries (not GUI proof)."""
import asyncio
from uuid import uuid4
import pytest
from sqlalchemy import select, func
from app.database.models.models import ChatMessage
from app.database.models.chat_contact import ContactPermission
from app.database.session import AsyncSessionLocal
from app.routers.chat_live import read_page, store_message
from tests.test_hero_generation_integrity import account


@pytest.mark.asyncio
async def test_session_excludes_archive_recovers_race_and_checks_owner(async_session, test_client):
    a, ah = await account(async_session)
    b, bh = await account(async_session)
    old, _ = await store_message(a, "general", {"nonce": str(uuid4()), "text": "archive"})
    ticket = (await test_client.post("/chat/session", headers=bh)).json()
    assert ticket["cursor"] >= old
    new, _ = await store_message(a, "general", {"nonce": str(uuid4()), "text": "committed before socket"})
    page = await test_client.get("/chat/live", headers=bh, params={"session": ticket["session"], "channel": "general"})
    assert [r["id"] for r in page.json()["items"]] == [new]
    assert (await test_client.get("/chat/live", headers=ah, params={"session": ticket["session"], "channel": "private"})).status_code == 403
    assert await async_session.get(ChatMessage, old) is not None


@pytest.mark.asyncio
async def test_concurrent_nonce_retry_is_one_canonical_message(async_session):
    a, _ = await account(async_session)
    intent = {"nonce": str(uuid4()), "text": "repeat same intent"}
    ids = await asyncio.gather(*(store_message(a, "general", intent) for _ in range(4)))
    assert len({r[0] for r in ids}) == 1
    assert await async_session.scalar(select(func.count()).select_from(ChatMessage).where(ChatMessage.event_key == f"live:{a}:{intent['nonce']}")) == 1
    with pytest.raises(ValueError, match="conflicts"):
        await store_message(a, "general", dict(intent, text="different"))


@pytest.mark.asyncio
async def test_committed_cursor_waits_for_lower_uncommitted_id(async_session):
    a, _ = await account(async_session)
    async with AsyncSessionLocal() as writer:
        message = ChatMessage(sender_id=a, channel="general", text="held insert")
        writer.add(message)
        await writer.flush()
        task = asyncio.create_task(read_page(a, "general", 0, message.id - 1))
        await asyncio.sleep(0.15)
        assert not task.done(), "cursor must not skip the writer's allocated ID"
        identifier = message.id
        await writer.commit()
        page = await asyncio.wait_for(task, 3)
        assert page["items"][0]["id"] == identifier


@pytest.mark.asyncio
async def test_private_filter_is_authoritative_and_invalid_payloads_are_rejected(async_session):
    a, _ = await account(async_session)
    b, _ = await account(async_session)
    stranger, _ = await account(async_session)
    # These tests exercise delivery visibility after an existing consent;
    # creation of consent is covered by the separate Quick Contact tests.
    async_session.add(ContactPermission(low_id=min(a, b), high_id=max(a, b)))
    await async_session.commit()
    private, _ = await store_message(a, "private", {"nonce": str(uuid4()), "text": "private body", "to": b})
    assert any(r["id"] == private for r in (await read_page(b, "private", 0, 0))["items"])
    assert all(r["id"] != private for r in (await read_page(stranger, "private", 0, 0))["items"])
    assert all(r["id"] != private for r in (await read_page(b, "general", 0, 0))["items"])
    for body in ("", "x" * 2001, "a\x00b"):
        with pytest.raises(ValueError):
            await store_message(a, "general", {"nonce": str(uuid4()), "text": body})


@pytest.mark.asyncio
async def test_current_session_inbox_never_exposes_archived_private_preview(async_session, test_client):
    a, _ = await account(async_session)
    b, bh = await account(async_session)
    async_session.add(ContactPermission(low_id=min(a, b), high_id=max(a, b)))
    await async_session.commit()
    await store_message(a, "private", {"nonce": str(uuid4()), "text": "old private", "to": b})
    ticket = (await test_client.post("/chat/session", headers=bh)).json()
    path = "/chat/live-inbox"
    assert (await test_client.get(path, headers=bh, params={"session": ticket["session"]})).json() == {"items": [], "unread_count": 0}
    await store_message(a, "private", {"nonce": str(uuid4()), "text": "current private", "to": b})
    inbox = (await test_client.get(path, headers=bh, params={"session": ticket["session"]})).json()
    assert inbox["unread_count"] == 1 and inbox["items"][0]["latest_text"] == "current private"


@pytest.mark.asyncio
async def test_reconnect_backlog_drains_multiple_pages_in_stable_order(async_session):
    a, _ = await account(async_session)
    messages = [ChatMessage(sender_id=a, channel="general", text=f"page-boundary-{i}") for i in range(205)]
    async_session.add_all(messages)
    await async_session.commit()
    expected = [row.id for row in messages]
    first = await read_page(a, "general", expected[0]-1, expected[0]-1)
    second = await read_page(a, "general", expected[0]-1, first["cursor"])
    assert first["has_more"] is True and second["has_more"] is False
    assert [row["id"] for row in first["items"]+second["items"]] == expected
