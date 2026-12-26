"""Recipient-scoped private contact requests; no request enters public chat."""
from datetime import timedelta
from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from app.auth import get_current_user_info
from app.database.models.chat_contact import ContactBlock, ContactPermission, ContactPreference, ContactRequest
from app.database.models.models import ChatMessage
from app.database.models.user import User
from app.database.session import get_session
from app.services.chat_contacts import discoverable, lock_pair, now, resolve_request, submit_request
from app.routers.chat_live import session_claims

router = APIRouter()


class RequestIn(BaseModel):
    recipient_id: int = Field(gt=0, strict=True)
    preview: str = Field(min_length=1, max_length=2000)
    nonce: UUID
    session: str = Field(min_length=1, max_length=4096)


class PreferenceIn(BaseModel):
    mode: str


@router.get("/chat/contact-identities")
async def identities(q: str = Query(..., min_length=1, max_length=64), session: str = Query(..., min_length=1, max_length=4096),
                     db=Depends(get_session), user=Depends(get_current_user_info)):
    viewer = int(user["user_id"])
    floor = int(session_claims(session, viewer)["floor"])
    term = q.strip()
    if not term:
        return {"items": []}
    public = select(ChatMessage.sender_id).where(ChatMessage.channel.in_(("general", "trade")),
                                                  ChatMessage.system_metadata.is_(None), ChatMessage.id > floor)
    permission_low = select(ContactPermission.low_id).where(ContactPermission.high_id == viewer)
    permission_high = select(ContactPermission.high_id).where(ContactPermission.low_id == viewer)
    requests_sender = select(ContactRequest.sender_id).where(ContactRequest.recipient_id == viewer, ContactRequest.status.in_(("pending", "accepted")))
    requests_recipient = select(ContactRequest.recipient_id).where(ContactRequest.sender_id == viewer, ContactRequest.status.in_(("pending", "accepted")))
    rows = (await db.execute(select(User.id, User.nickname).where(User.is_active.is_(True),
        User.id != viewer, User.nickname.is_not(None), User.nickname.icontains(term, autoescape=True),
        or_(User.id.in_(public), User.id.in_(permission_low), User.id.in_(permission_high),
            User.id.in_(requests_sender), User.id.in_(requests_recipient)))
        .order_by(User.nickname, User.id).limit(10))).all()
    return {"items": [{"id": row.id, "nickname": row.nickname} for row in rows]}


async def sent_requests(db, viewer):
    """The viewer's own undelivered requests, the latest for each recipient.

    Declined, blocked and expired requests look the same: the sender may know
    that nothing was delivered, but never why.
    """
    latest = (select(func.max(ContactRequest.id)).where(ContactRequest.sender_id == viewer)
              .group_by(ContactRequest.recipient_id))
    rows = (await db.execute(select(ContactRequest, User.nickname).join(User, User.id == ContactRequest.recipient_id)
        .where(ContactRequest.id.in_(latest), ContactRequest.status != "accepted",
               ContactRequest.created_at > now() - timedelta(days=14),
               ~select(ContactPermission.low_id).where(or_(
                   (ContactPermission.low_id == viewer) & (ContactPermission.high_id == ContactRequest.recipient_id),
                   (ContactPermission.high_id == viewer) & (ContactPermission.low_id == ContactRequest.recipient_id))).exists())
        .order_by(ContactRequest.id.desc()).limit(50))).all()
    return [{"id": row.id, "recipient_id": row.recipient_id, "nickname": nickname, "preview": row.preview,
             "created_at": row.created_at.isoformat() + "Z",
             "status": "pending" if row.status == "pending" and row.expires_at > now() else "not_accepted"}
            for row, nickname in rows]


@router.get("/chat/contact-requests")
async def requests(db=Depends(get_session), user=Depends(get_current_user_info)):
    rows = (await db.execute(select(ContactRequest, User.nickname).join(User, User.id == ContactRequest.sender_id)
        .where(ContactRequest.recipient_id == int(user["user_id"]), ContactRequest.status == "pending",
               ContactRequest.expires_at > now()).order_by(ContactRequest.id.desc()).limit(100))).all()
    return {"items": [{"id": row.id, "sender_id": row.sender_id, "nickname": nickname,
                       "preview": row.preview, "created_at": row.created_at.isoformat() + "Z",
                       "expires_at": row.expires_at.isoformat() + "Z"} for row, nickname in rows],
            "unread_count": len(rows), "sent": await sent_requests(db, int(user["user_id"]))}


@router.post("/chat/contact-requests")
async def request_contact(body: RequestIn, db=Depends(get_session), user=Depends(get_current_user_info)):
    preview = body.preview.strip()
    if not preview or "\x00" in preview:
        raise HTTPException(422, "Invalid private message")
    floor = int(session_claims(body.session, int(user["user_id"]))["floor"])
    try:
        status = await submit_request(db, int(user["user_id"]), body.recipient_id, str(body.nonce), preview, floor)
        await db.commit()
        return {"status": status}
    except ValueError as exc:
        await db.rollback()
        raise HTTPException(403, str(exc))


@router.post("/chat/contact-requests/{request_id}/{action}")
async def request_action(request_id: int, action: str, db=Depends(get_session), user=Depends(get_current_user_info)):
    if action not in ("accept", "decline", "block"):
        raise HTTPException(404, "Request unavailable")
    try:
        status = await resolve_request(db, int(user["user_id"]), request_id, action)
        await db.commit()
        return {"status": status}
    except LookupError:
        await db.rollback()
        raise HTTPException(404, "Request unavailable")
    except ValueError:
        await db.rollback()
        raise HTTPException(409, "Request unavailable")


@router.get("/chat/contact-preference")
async def get_preference(db=Depends(get_session), user=Depends(get_current_user_info)):
    row = await db.get(ContactPreference, int(user["user_id"]))
    return {"mode": row.mode if row else "requests"}


@router.put("/chat/contact-preference")
async def put_preference(body: PreferenceIn, db=Depends(get_session), user=Depends(get_current_user_info)):
    if body.mode not in ("requests", "all", "accepted"):
        raise HTTPException(422, "Invalid preference")
    viewer = int(user["user_id"])
    # Per-user advisory lock also avoids concurrent first-insert conflicts.
    from sqlalchemy import text
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": f"chat-contact-preference:{viewer}"})
    row = await db.get(ContactPreference, viewer)
    if row is None:
        row = ContactPreference(user_id=viewer, mode=body.mode)
        db.add(row)
    row.mode = body.mode
    await db.commit()
    return {"mode": row.mode}


@router.post("/chat/contact-block/{other_id}")
async def block_contact(other_id: int, session: str = Query(..., min_length=1, max_length=4096), db=Depends(get_session), user=Depends(get_current_user_info)):
    viewer = int(user["user_id"])
    floor = int(session_claims(session, viewer)["floor"])
    if other_id <= 0 or other_id == viewer or not await discoverable(db, viewer, other_id, floor):
        raise HTTPException(404, "Contact unavailable")
    await lock_pair(db, viewer, other_id)
    if not await db.get(ContactBlock, (viewer, other_id)):
        db.add(ContactBlock(blocker_id=viewer, blocked_id=other_id))
    # Suppress outstanding requests in either direction without exposing why.
    pending = (await db.scalars(select(ContactRequest).where(ContactRequest.status == "pending", or_(
        (ContactRequest.sender_id == viewer) & (ContactRequest.recipient_id == other_id),
        (ContactRequest.sender_id == other_id) & (ContactRequest.recipient_id == viewer))))).all()
    for row in pending:
        row.status, row.resolved_at = "blocked", now()
    await db.commit()
    return {"status": "blocked"}
