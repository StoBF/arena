"""PostgreSQL contact privacy, transitions and races; fictional account data."""
import asyncio
from uuid import uuid4
import pytest
from sqlalchemy import func, select
from app.database.models.chat_contact import ContactRequest
from app.database.models.models import ChatMessage, OfflineMessage
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.routers.chat_live import read_page, store_message
from app.services.chat_contacts import ensure_direct
from app.utils.jwt import create_access_token


async def account(db):
    suffix = uuid4().hex[:12]
    user = User(username="fiction_" + suffix, nickname="Pilot " + suffix,
                email=suffix + "@example.invalid", is_active=True)
    db.add(user)
    await db.commit()
    return user.id, {"Authorization": "Bearer " + create_access_token({"sub": str(user.id), "role": "user"})}


async def session(client, headers):
    r = await client.post("/chat/session", headers=headers)
    assert r.status_code == 200
    return r.json()["session"]


def intent(target, ticket, nonce=None, preview="fictional first contact"):
    return {"recipient_id": target, "preview": preview, "nonce": nonce or str(uuid4()), "session": ticket}


@pytest.mark.asyncio
async def test_scoped_request_accept_race_and_private_visibility(async_session, test_client):
    a, ah = await account(async_session)
    b, bh = await account(async_session)
    c, ch = await account(async_session)
    at, bt, ct = [await session(test_client, headers) for headers in (ah, bh, ch)]
    await store_message(a, "general", {"nonce": str(uuid4()), "text": "public discovery"})
    own_request = intent(a, bt)
    results = await asyncio.gather(*(test_client.post("/chat/contact-requests", headers=bh, json=own_request) for _ in range(4)))
    assert [r.json()["status"] for r in results] == ["pending"] * 4
    assert await async_session.scalar(select(func.count()).select_from(ContactRequest).where(ContactRequest.sender_id == b, ContactRequest.recipient_id == a)) == 1
    incoming = (await test_client.get("/chat/contact-requests", headers=ah)).json()
    assert incoming["unread_count"] == 1 and incoming["items"][0]["sender_id"] == b
    assert (await test_client.get("/chat/contact-requests", headers=ch)).json()["items"] == []
    rid = incoming["items"][0]["id"]
    assert (await test_client.post(f"/chat/contact-requests/{rid}/accept", headers=ch)).status_code == 404
    assert (await test_client.get("/chat/live", headers=ch, params={"session": bt, "channel": "private"})).status_code == 403
    transitions = await asyncio.gather(*(test_client.post(f"/chat/contact-requests/{rid}/accept", headers=ah) for _ in range(4)))
    assert [r.json()["status"] for r in transitions] == ["accepted"] * 4
    assert (await test_client.post("/chat/contact-requests", headers=bh, json=own_request)).json()["status"] == "accepted"
    assert await async_session.scalar(select(func.count()).select_from(ChatMessage).where(ChatMessage.event_key == f"live:{b}:{own_request['nonce']}")) == 1
    assert await async_session.scalar(select(func.count()).select_from(OfflineMessage).where(OfflineMessage.recipient_id == a, OfflineMessage.sender_id == b)) == 1
    # A late WS retry of the same request intent is the promoted message,
    # not a second private message, even after its acknowledgement was lost.
    retry_id, _ = await store_message(b, "private", {"nonce": own_request["nonce"], "to": a, "text": own_request["preview"]})
    assert retry_id == (await async_session.get(ContactRequest, rid)).message_id
    assert len((await read_page(a, "private", 0, 0))["items"]) == 1
    assert (await read_page(c, "private", 0, 0))["items"] == []
    reply, _ = await store_message(a, "private", {"nonce": str(uuid4()), "to": b, "text": "fictional reply"})
    assert any(row["id"] == reply for row in (await read_page(b, "private", 0, 0))["items"])


@pytest.mark.asyncio
async def test_discovery_prelogin_archive_foreign_ticket_and_direct_policy(async_session, test_client):
    a, ah = await account(async_session)
    b, bh = await account(async_session)
    c, ch = await account(async_session)
    await store_message(a, "general", {"nonce": str(uuid4()), "text": "archive public"})
    bt = await session(test_client, bh)
    ct = await session(test_client, ch)
    a_name = (await async_session.get(User, a)).nickname
    search = await test_client.get("/chat/contact-identities", headers=bh, params={"q": a_name, "session": bt})
    assert search.json()["items"] == []
    assert (await test_client.post("/chat/contact-requests", headers=bh, json=intent(a, bt))).status_code == 403
    assert (await test_client.get("/chat/contact-identities", headers=ch, params={"q": a_name, "session": bt})).status_code == 403
    await store_message(a, "general", {"nonce": str(uuid4()), "text": "visible public"})
    search = (await test_client.get("/chat/contact-identities", headers=bh, params={"q": a_name, "session": bt})).json()
    assert search["items"] == [{"id": a, "nickname": a_name}]
    assert (await test_client.put("/chat/contact-preference", headers=ah, json={"mode": "all"})).json()["mode"] == "all"
    assert (await test_client.post("/chat/contact-requests", headers=bh, json=intent(a, bt))).json()["status"] == "direct"
    with pytest.raises(ValueError, match="unavailable"):
        async with AsyncSessionLocal() as db:
            await ensure_direct(db, b, a)  # legacy has no discoverability ticket
    # Another account cannot forge the numeric ID of an unseen target.
    with pytest.raises(ValueError, match="unavailable"):
        await store_message(c, "private", {"nonce": str(uuid4()), "to": b, "text": "forged"}, session_floor=0)


@pytest.mark.asyncio
async def test_decline_cooldown_block_and_preference_do_not_expose_reason(async_session, test_client):
    a, ah = await account(async_session)
    b, bh = await account(async_session)
    bt = await session(test_client, bh)
    await store_message(a, "general", {"nonce": str(uuid4()), "text": "visible"})
    assert (await test_client.post("/chat/contact-requests", headers=bh, json=intent(a, bt))).json()["status"] == "pending"
    rid = (await test_client.get("/chat/contact-requests", headers=ah)).json()["items"][0]["id"]
    assert (await test_client.post(f"/chat/contact-requests/{rid}/decline", headers=ah)).json()["status"] == "declined"
    assert (await test_client.post(f"/chat/contact-requests/{rid}/decline", headers=ah)).json()["status"] == "declined"
    denied = await test_client.post("/chat/contact-requests", headers=bh, json=intent(a, bt))
    assert denied.status_code == 403 and denied.json()["detail"] == "Private contact is unavailable"
    assert (await test_client.put("/chat/contact-preference", headers=ah, json={"mode": "accepted"})).status_code == 200
    rejected = await test_client.post("/chat/contact-requests", headers=bh, json=intent(a, bt))
    assert rejected.json()["detail"] == denied.json()["detail"]
    at = await session(test_client, ah)
    assert (await test_client.post(f"/chat/contact-block/{b}", headers=ah, params={"session": at})).status_code == 404
    # The recipient can block the sender through the explicit request action;
    # after decline, a contradictory transition is rejected rather than applied.
    assert (await test_client.post(f"/chat/contact-requests/{rid}/block", headers=ah)).status_code == 409


@pytest.mark.asyncio
async def test_block_closes_pending_and_both_private_write_paths(async_session, test_client):
    a, ah = await account(async_session)
    b, bh = await account(async_session)
    bt = await session(test_client, bh)
    await store_message(a, "general", {"nonce": str(uuid4()), "text": "visible"})
    assert (await test_client.post("/chat/contact-requests", headers=bh, json=intent(a, bt))).status_code == 200
    rid = (await test_client.get("/chat/contact-requests", headers=ah)).json()["items"][0]["id"]
    assert (await test_client.post(f"/chat/contact-requests/{rid}/block", headers=ah)).json()["status"] == "blocked"
    assert (await test_client.post(f"/chat/contact-requests/{rid}/block", headers=ah)).json()["status"] == "blocked"
    assert (await test_client.get("/chat/contact-requests", headers=ah)).json()["items"] == []
    assert (await test_client.post("/chat/contact-requests", headers=bh, json=intent(a, bt))).json()["detail"] == "Private contact is unavailable"
    with pytest.raises(ValueError, match="unavailable"):
        await store_message(b, "private", {"nonce": str(uuid4()), "to": a, "text": "forged"}, session_floor=0)
    with pytest.raises(ValueError, match="unavailable"):
        async with AsyncSessionLocal() as db:
            await ensure_direct(db, b, a)


@pytest.mark.asyncio
async def test_sender_sees_undelivered_request_but_never_the_reason(async_session, test_client):
    a, ah = await account(async_session)
    at = await session(test_client, ah)

    async def sent(headers):
        return (await test_client.get("/chat/contact-requests", headers=headers)).json()["sent"]

    states = {}
    for action in ("accept", "decline", "block"):
        b, bh = await account(async_session)
        await store_message(b, "general", {"nonce": str(uuid4()), "text": "visible"})
        assert (await test_client.post("/chat/contact-requests", headers=ah, json=intent(b, at, preview="Привіт 👋"))).json()["status"] == "pending"
        [row] = [row for row in await sent(ah) if row["recipient_id"] == b]
        assert row["status"] == "pending" and row["preview"] == "Привіт 👋" and row["nickname"].startswith("Pilot ")
        assert await sent(bh) == []
        [incoming] = (await test_client.get("/chat/contact-requests", headers=bh)).json()["items"]
        assert (await test_client.post(f"/chat/contact-requests/{incoming['id']}/{action}", headers=bh)).status_code == 200
        states[action] = [{key: row[key] for key in row if key not in ("id", "recipient_id", "nickname", "created_at")}
                          for row in await sent(ah) if row["recipient_id"] == b]
    assert states["accept"] == []  # Now an ordinary delivered message.
    assert states["decline"] == states["block"] == [{"preview": "Привіт 👋", "status": "not_accepted"}]
