"""Transactional contact policies shared by both private write transports."""
from datetime import datetime, timedelta, timezone
from sqlalchemy import func, or_, select, text
from app.database.models.chat_contact import ContactBlock, ContactPermission, ContactPreference, ContactRequest
from app.database.models.models import ChatMessage, OfflineMessage
from app.database.models.user import User

UNAVAILABLE = "Private contact is unavailable"


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


async def lock_pair(db, first, second):
    low, high = sorted((int(first), int(second)))
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                     {"key": f"chat-contact-pair:{low}:{high}"})
    return low, high


async def is_blocked(db, first, second):
    return bool(await db.scalar(select(func.count()).select_from(ContactBlock).where(or_(
        (ContactBlock.blocker_id == first) & (ContactBlock.blocked_id == second),
        (ContactBlock.blocker_id == second) & (ContactBlock.blocked_id == first)))))


async def direct_allowed_locked(db, sender, recipient):
    if sender == recipient or await is_blocked(db, sender, recipient):
        return False
    a = await db.get(User, sender)
    b = await db.get(User, recipient)
    if not a or not a.is_active or not b or not b.is_active:
        return False
    if await db.get(ContactPermission, tuple(sorted((sender, recipient)))):
        return True
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                     {"key": f"chat-contact-preference:{recipient}"})
    preference = await db.get(ContactPreference, recipient)
    return bool(preference and preference.mode == "all")


async def ensure_direct(db, sender, recipient, floor=None):
    await lock_pair(db, sender, recipient)
    if not await direct_allowed_locked(db, sender, recipient):
        raise ValueError(UNAVAILABLE)
    # Legacy transport has no owner-bound public-session floor. It may send
    # only to a previously accepted contact, never to a guessed account ID.
    if not await db.get(ContactPermission, tuple(sorted((sender, recipient)))) and (
            floor is None or not await discoverable(db, sender, recipient, floor)):
        raise ValueError(UNAVAILABLE)


async def discoverable(db, viewer, target, floor):
    # A target must have appeared publicly, or already be connected to this
    # viewer by an explicit private/request record; numeric IDs alone are not
    # a directory of all accounts.
    return bool(await db.scalar(select(func.count()).select_from(ChatMessage).where(
        ChatMessage.sender_id == target, ChatMessage.channel.in_(("general", "trade")),
        ChatMessage.system_metadata.is_(None), ChatMessage.id > floor))
        or await db.get(ContactPermission, tuple(sorted((viewer, target))))
        or await db.scalar(select(func.count()).select_from(ContactRequest).where(
            ContactRequest.status.in_(("pending", "accepted")), or_(
            (ContactRequest.sender_id == target) & (ContactRequest.recipient_id == viewer),
            (ContactRequest.sender_id == viewer) & (ContactRequest.recipient_id == target)))))


async def submit_request(db, sender, recipient, nonce, preview, floor):
    # One global short-lived admission lock makes aggregate rate limits exact;
    # pair lock serializes transitions, blocking and actual private sends.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('chat-contact-admission', 0))"))
    key = f"live:{sender}:{nonce}"
    # The same lock/event key spans request promotion and ordinary WS send.
    # A lost preflight/WS acknowledgement can never create two messages.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})
    await lock_pair(db, sender, recipient)
    old = await db.scalar(select(ContactRequest).where(ContactRequest.sender_id == sender, ContactRequest.nonce == nonce))
    if old:
        if old.status not in ("pending", "accepted") or (old.status == "pending" and old.expires_at <= now()):
            raise ValueError(UNAVAILABLE)
        # The request's copy can be scrubbed after its retention window.  An
        # accepted message remains the authority for an identical late retry.
        original = old.preview
        if not original and old.status == "accepted" and old.message_id:
            message = await db.get(ChatMessage, old.message_id)
            original = message.text if message is not None else ""
        if old.recipient_id != recipient or original != preview:
            raise ValueError("Contact request intent conflicts with an earlier request")
        if old.status in ("pending", "accepted") and (old.status == "accepted" or old.expires_at > now()):
            return old.status
        raise ValueError(UNAVAILABLE)
    delivered = await db.scalar(select(ChatMessage).where(ChatMessage.event_key == key))
    if delivered is not None:
        if (delivered.channel, delivered.recipient_id, delivered.text) != ("private", recipient, preview):
            raise ValueError("Contact request intent conflicts with an earlier message")
        return "accepted"
    if not await discoverable(db, sender, recipient, floor):
        raise ValueError(UNAVAILABLE)
    if await direct_allowed_locked(db, sender, recipient):
        return "direct"
    target = await db.get(User, recipient)
    source = await db.get(User, sender)
    if (not target or not target.is_active or not source or not source.is_active or
            sender == recipient or await is_blocked(db, sender, recipient)):
        raise ValueError(UNAVAILABLE)
    # direct_allowed_locked already holds the preference lock.
    preference = await db.get(ContactPreference, recipient)
    if preference and preference.mode == "accepted":
        raise ValueError(UNAVAILABLE)
    if len(preview) > 240:
        raise ValueError("Contact request preview must be at most 240 characters")
    timestamp = now()
    pair = or_((ContactRequest.sender_id == sender) & (ContactRequest.recipient_id == recipient),
               (ContactRequest.sender_id == recipient) & (ContactRequest.recipient_id == sender))
    rows = (await db.scalars(select(ContactRequest).where(pair, or_(
        ContactRequest.status == "pending",
        (ContactRequest.status.in_(("declined", "blocked"))) &
        (ContactRequest.resolved_at > timestamp - timedelta(days=1)))))).all()
    for row in rows:
        if row.status == "pending" and row.expires_at <= timestamp:
            row.status, row.resolved_at = "expired", timestamp
        elif row.status == "pending" or (row.status in ("declined", "blocked") and row.resolved_at and row.resolved_at > timestamp - timedelta(days=1)):
            raise ValueError(UNAVAILABLE)
    recent = timestamp - timedelta(hours=1)
    sent = await db.scalar(select(func.count()).select_from(ContactRequest).where(ContactRequest.sender_id == sender, ContactRequest.created_at >= recent))
    received = await db.scalar(select(func.count()).select_from(ContactRequest).where(ContactRequest.recipient_id == recipient, ContactRequest.created_at >= recent))
    if sent >= 5 or received >= 20:
        raise ValueError(UNAVAILABLE)
    db.add(ContactRequest(sender_id=sender, recipient_id=recipient, nonce=nonce, preview=preview,
                          status="pending", created_at=timestamp, expires_at=timestamp + timedelta(days=7)))
    return "pending"


async def scrub_expired_previews(db, batch_size=100):
    """Clear at most one bounded batch; retain messages and nonce tombstones.

    Row locks let multiple API processes safely share this maintenance task.
    A pending request past its deadline cannot be accepted, even if cleanup is
    delayed. The empty string is the non-null tombstone for the preview copy.
    """
    batch_size = max(1, min(int(batch_size), 500))
    timestamp = now()
    rows = (await db.scalars(select(ContactRequest).where(
        ContactRequest.expires_at <= timestamp, ContactRequest.preview != ""
    ).order_by(ContactRequest.expires_at, ContactRequest.id)
        .limit(batch_size).with_for_update(skip_locked=True))).all()
    for row in rows:
        row.preview = ""
        if row.status == "pending":
            row.status, row.resolved_at = "expired", timestamp
    return len(rows)


async def resolve_request(db, viewer, request_id, action):
    # Load only to learn the pair; reload after obtaining the pair lock.
    row = await db.get(ContactRequest, request_id)
    if not row or row.recipient_id != viewer:
        raise LookupError("Request unavailable")
    key = f"live:{row.sender_id}:{row.nonce}"
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})
    await lock_pair(db, row.sender_id, row.recipient_id)
    # Cleanup also writes this row.  Serialize the post-advisory recheck and
    # promotion with it, so neither an expired tombstone nor a scrubbed empty
    # preview can race a previously read pending request into acceptance.
    await db.refresh(row, with_for_update=True)
    if row.status == {"accept": "accepted", "decline": "declined", "block": "blocked"}.get(action):
        return row.status
    if row.status != "pending" or row.expires_at <= now():
        raise ValueError("Request unavailable")
    if action == "accept":
        if await is_blocked(db, row.sender_id, row.recipient_id):
            raise ValueError("Request unavailable")
        low, high = sorted((row.sender_id, row.recipient_id))
        if await db.get(ContactPermission, (low, high)) is None:
            db.add(ContactPermission(low_id=low, high_id=high))
        message = await db.scalar(select(ChatMessage).where(ChatMessage.event_key == key))
        if message is not None:
            if (message.channel, message.sender_id, message.recipient_id, message.text) != (
                    "private", row.sender_id, row.recipient_id, row.preview):
                raise ValueError("Request unavailable")
        else:
            message = ChatMessage(sender_id=row.sender_id, recipient_id=row.recipient_id,
                                  channel="private", text=row.preview, event_key=key)
            db.add(message)
            await db.flush()
            db.add(OfflineMessage(sender_id=row.sender_id, recipient_id=row.recipient_id,
                                  text=row.preview, chat_message_id=message.id))
        row.message_id, row.status = message.id, "accepted"
    elif action == "decline":
        row.status = "declined"
    elif action == "block":
        if await db.get(ContactBlock, (viewer, row.sender_id)) is None:
            db.add(ContactBlock(blocker_id=viewer, blocked_id=row.sender_id))
        row.status = "blocked"
    else:
        raise ValueError("Invalid action")
    row.resolved_at = now()
    return row.status
