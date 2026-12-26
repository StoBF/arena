"""Isolated PostgreSQL retention checks, including accepted-message retries."""
import asyncio
from contextlib import suppress
from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select

from app.database.models.chat_contact import ContactRequest
from app.database.models.models import ChatMessage, OfflineMessage
from app.database.session import AsyncSessionLocal
from app.routers.chat_live import store_message
from app.services import chat_contacts
from app.services.chat_contacts import now, resolve_request, scrub_expired_previews
from app.tasks.cleanup import cleanup_contact_previews_task
from tests.test_quick_contact import account, intent, session


@pytest.mark.asyncio
async def test_bounded_scrub_preserves_accepted_message_and_retry(async_session, test_client):
    sender, sh = await account(async_session)
    recipient, rh = await account(async_session)
    st = await session(test_client, sh)
    await session(test_client, rh)
    await store_message(recipient, "general", {"nonce": str(uuid4()), "text": "discoverable"})
    request = intent(recipient, st, preview="accepted preview survives in conversation")
    assert (await test_client.post("/chat/contact-requests", headers=sh, json=request)).json()["status"] == "pending"
    rid = (await test_client.get("/chat/contact-requests", headers=rh)).json()["items"][0]["id"]
    assert (await test_client.post(f"/chat/contact-requests/{rid}/accept", headers=rh)).json()["status"] == "accepted"
    async with AsyncSessionLocal() as db:
        async with db.begin():
            accepted = await db.get(ContactRequest, rid)
            message_id = accepted.message_id
            accepted.expires_at = now() - timedelta(seconds=3)
            db.add(ContactRequest(sender_id=sender, recipient_id=recipient, nonce=str(uuid4()), preview="expired pending", status="pending", created_at=now() - timedelta(days=8), expires_at=now() - timedelta(seconds=2)))
            db.add(ContactRequest(sender_id=sender, recipient_id=recipient, nonce=str(uuid4()), preview="not expired", status="pending", created_at=now(), expires_at=now() + timedelta(days=1)))
    async with AsyncSessionLocal() as db:
        async with db.begin():
            assert await scrub_expired_previews(db, batch_size=1) == 1
    async with AsyncSessionLocal() as db:
        async with db.begin():
            assert await scrub_expired_previews(db, batch_size=1) == 1
            assert await scrub_expired_previews(db, batch_size=1) == 0
    async with AsyncSessionLocal() as db:
        rows = (await db.scalars(select(ContactRequest).where(
            ContactRequest.sender_id == sender,
            ContactRequest.recipient_id == recipient,
        ).order_by(ContactRequest.id))).all()
        assert [(row.status, row.preview) for row in rows] == [("accepted", ""), ("expired", ""), ("pending", "not expired")]
        assert (await db.get(ChatMessage, message_id)).text == request["preview"]
        assert (await db.scalar(select(OfflineMessage).where(OfflineMessage.chat_message_id == message_id))).text == request["preview"]
    assert (await test_client.post("/chat/contact-requests", headers=sh, json=request)).json()["status"] == "accepted"
    request["preview"] = "different intent"
    assert (await test_client.post("/chat/contact-requests", headers=sh, json=request)).status_code >= 400


@pytest.mark.asyncio
async def test_expiry_races_accept_and_locked_rows_are_skipped(async_session, test_client):
    sender, sh = await account(async_session)
    recipient, rh = await account(async_session)
    st = await session(test_client, sh)
    await session(test_client, rh)
    await store_message(recipient, "general", {"nonce": str(uuid4()), "text": "discoverable"})
    request = intent(recipient, st, preview="expired request")
    assert (await test_client.post("/chat/contact-requests", headers=sh, json=request)).json()["status"] == "pending"
    rid = (await test_client.get("/chat/contact-requests", headers=rh)).json()["items"][0]["id"]
    async with AsyncSessionLocal() as db:
        async with db.begin():
            (await db.get(ContactRequest, rid)).expires_at = now() - timedelta(seconds=1)

    async with AsyncSessionLocal() as locker:
        async with locker.begin():
            await locker.scalar(select(ContactRequest).where(ContactRequest.id == rid).with_for_update())
            async with AsyncSessionLocal() as cleaner:
                async with cleaner.begin():
                    assert await scrub_expired_previews(cleaner, batch_size=1) == 0

    async def clean():
        async with AsyncSessionLocal() as db:
            async with db.begin():
                return await scrub_expired_previews(db, batch_size=1)

    cleaned, accepted = await asyncio.gather(clean(), test_client.post(f"/chat/contact-requests/{rid}/accept", headers=rh))
    assert cleaned == 1 and accepted.status_code >= 400
    async with AsyncSessionLocal() as db:
        row = await db.get(ContactRequest, rid)
        assert row.status == "expired" and row.preview == "" and row.message_id is None
    retry = await test_client.post("/chat/contact-requests", headers=sh, json=request)
    assert retry.status_code >= 400 and "unavailable" in str(retry.json()).lower()


@pytest.mark.asyncio
async def test_cleanup_task_runs_on_start_and_stops_cleanly(async_session):
    sender, _ = await account(async_session)
    recipient, _ = await account(async_session)
    async with AsyncSessionLocal() as db:
        async with db.begin():
            row = ContactRequest(sender_id=sender, recipient_id=recipient, nonce=str(uuid4()), preview="discard after deadline", status="pending", created_at=now() - timedelta(days=8), expires_at=now() - timedelta(seconds=1))
            db.add(row)
            await db.flush()
            rid = row.id
    task = asyncio.create_task(cleanup_contact_previews_task())
    try:
        for _ in range(50):
            async with AsyncSessionLocal() as db:
                row = await db.get(ContactRequest, rid)
                if row.preview == "":
                    assert row.status == "expired"
                    break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("scheduled cleanup did not process the expired preview")
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task


@pytest.mark.asyncio
async def test_accept_wins_row_lock_before_expiry(async_session, test_client, monkeypatch):
    sender, sh = await account(async_session)
    recipient, rh = await account(async_session)
    st = await session(test_client, sh)
    await session(test_client, rh)
    await store_message(recipient, "general", {"nonce": str(uuid4()), "text": "discoverable"})
    request = intent(recipient, st, preview="accepted before deadline")
    assert (await test_client.post("/chat/contact-requests", headers=sh, json=request)).json()["status"] == "pending"
    rid = (await test_client.get("/chat/contact-requests", headers=rh)).json()["items"][0]["id"]
    base = now()
    async with AsyncSessionLocal() as db:
        async with db.begin():
            (await db.get(ContactRequest, rid)).expires_at = base + timedelta(seconds=3)
    monkeypatch.setattr(chat_contacts, "now", lambda: base)
    async with AsyncSessionLocal() as accepting:
        async with accepting.begin():
            assert await resolve_request(accepting, recipient, rid, "accept") == "accepted"
            await accepting.flush()  # Hold the request's FOR UPDATE lock across expiry.
            monkeypatch.setattr(chat_contacts, "now", lambda: base + timedelta(seconds=4))
            async with AsyncSessionLocal() as cleaning:
                async with cleaning.begin():
                    assert await scrub_expired_previews(cleaning, 1) == 0
    async with AsyncSessionLocal() as cleaning:
        async with cleaning.begin():
            assert await scrub_expired_previews(cleaning, 1) == 1
    async with AsyncSessionLocal() as db:
        row = await db.get(ContactRequest, rid)
        assert row.status == "accepted" and row.preview == ""
        assert (await db.get(ChatMessage, row.message_id)).text == request["preview"]
    assert (await test_client.post("/chat/contact-requests", headers=sh, json=request)).json()["status"] == "accepted"


@pytest.mark.asyncio
async def test_cleanup_wins_row_lock_before_accept(async_session, test_client, monkeypatch):
    sender, sh = await account(async_session)
    recipient, rh = await account(async_session)
    st = await session(test_client, sh)
    await session(test_client, rh)
    await store_message(recipient, "general", {"nonce": str(uuid4()), "text": "discoverable"})
    request = intent(recipient, st, preview="expired before acceptance")
    assert (await test_client.post("/chat/contact-requests", headers=sh, json=request)).json()["status"] == "pending"
    rid = (await test_client.get("/chat/contact-requests", headers=rh)).json()["items"][0]["id"]
    async with AsyncSessionLocal() as db:
        async with db.begin():
            (await db.get(ContactRequest, rid)).expires_at = now() - timedelta(seconds=1)
    entered = asyncio.Event()
    original_lock_pair = chat_contacts.lock_pair

    async def signal_pair_locked(db, first, second):
        result = await original_lock_pair(db, first, second)
        entered.set()
        return result

    monkeypatch.setattr(chat_contacts, "lock_pair", signal_pair_locked)
    async with AsyncSessionLocal() as cleaning:
        async with cleaning.begin():
            assert await scrub_expired_previews(cleaning, 1) == 1
            # Flush retains the exclusive row lock until the surrounding commit.
            await cleaning.flush()
            pending = asyncio.create_task(test_client.post(f"/chat/contact-requests/{rid}/accept", headers=rh))
            await asyncio.wait_for(entered.wait(), timeout=30)
            await asyncio.sleep(0.1)
            assert not pending.done(), "accept must wait for the cleanup row lock"
        response = await asyncio.wait_for(pending, timeout=10)
    assert response.status_code >= 400
    async with AsyncSessionLocal() as db:
        row = await db.get(ContactRequest, rid)
        assert row.status == "expired" and row.preview == "" and row.message_id is None
