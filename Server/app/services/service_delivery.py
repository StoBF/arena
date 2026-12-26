"""Transactional service entitlement and settlement, not a simulator or scheduler.

Only trusted server callers choose intro vs paid and supply the immutable quote
or a confirmed result. No HTTP path accepts a price, free flag or outcome.
Every function participates in its caller's single transaction.
"""
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import text

from app.services.hero_activity import acquire_claim, release_claim, takeover_claim
from app.services.physical_loadout import capture_sources, verify_sources
from app.services.wallet import Wallet, digest


def reject(code):
    raise HTTPException(409, detail={"code": code})


def key(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 160 or "\0" in value:
        reject("INVALID_OPERATION_KEY")
    return value


async def notify(db, operation_id, event_type, payload):
    """Emit only inside the transition's transaction, never while awaiting a network."""
    await db.execute(text("""
        INSERT INTO service_outbox(operation_id,event_type,payload)
        VALUES(:op,:event,CAST(:payload AS jsonb))
    """), dict(op=operation_id, event=event_type, payload=json.dumps(payload, allow_nan=False)))


async def consume_once(db, consumer, operation_id, event_type, apply):
    """The consumer callback must use this session for its durable local effect."""
    params = dict(consumer=key(consumer), op=operation_id, event=event_type)
    first = await db.scalar(text("""
        INSERT INTO service_event_receipts(consumer,operation_id,event_type)
        SELECT :consumer,operation_id,event_type FROM service_outbox
        WHERE operation_id=:op AND event_type=:event
        ON CONFLICT DO NOTHING RETURNING true
    """), params)
    if first:
        payload = await db.scalar(text("""
            SELECT payload FROM service_outbox WHERE operation_id=:op AND event_type=:event
        """), params)
        await apply(db, payload)
    return bool(first)


async def reserve_intro(db, actor_id, intent_id, hero_id, owner_epoch):
    return await _reserve(db, actor_id, intent_id, hero_id, owner_epoch, None, "intro-v1")


async def reserve_paid(db, actor_id, intent_id, hero_id, owner_epoch, amount_cents, quote_id):
    if type(amount_cents) is not int or amount_cents <= 0:
        reject("INVALID_SERVICE_QUOTE")
    return await _reserve(db, actor_id, intent_id, hero_id, owner_epoch, amount_cents, key(quote_id))


async def _reserve(db, actor_id, intent_id, hero_id, epoch, amount, quote):
    key(intent_id)
    action = "intro" if amount is None else "paid"
    terms = dict(hero=hero_id, epoch=epoch, amount=amount, quote=quote)
    fp = digest(terms)
    # Different heroes can share an account. Inserting a claim first takes
    # KEY SHARE on users via its owner FK; two reservations would then both
    # try to promote that lock to FOR UPDATE in Wallet. Serialize reservation
    # admission per account before either claim, not just per intent. Receipt
    # identity remains (account, action, intent); other accounts do not wait.
    await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"),
                     {"k": digest("delivery-reservation", actor_id)})
    prior = (await db.execute(text("""
        SELECT d.id,d.fingerprint FROM service_intents i
        JOIN service_deliveries d ON d.id=i.operation_id
        WHERE i.account_id=:user AND i.action=:action AND i.intent_id=:intent
    """), dict(user=actor_id, action=action, intent=intent_id))).first()
    if prior:
        if prior.fingerprint != fp:
            reject("DELIVERY_INTENT_CONFLICT")
        # No current buyer data or permission is returned with this historical receipt.
        return {"operation_id": prior.id, "accepted": True}

    # A client can generate a second intent after losing the first response.
    # The server-issued quote still represents ONE approved purchase.
    if action == "paid":
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"),
                         {"k":digest("service_quote", actor_id, quote)})
        existing = (await db.execute(text("""
            SELECT id,fingerprint FROM service_deliveries
            WHERE account_id=:actor AND action='paid' AND quote_id=:quote
        """),dict(actor=actor_id,quote=quote))).first()
        if existing:
            if existing.fingerprint != fp:
                reject("DELIVERY_QUOTE_CONFLICT")
            return await _accept_intent(db, actor_id, action, intent_id, existing.id)
    op = str(uuid4())
    await acquire_claim(db, hero_id=hero_id, owner_id=actor_id, owner_epoch=epoch,
                        kind="practice", operation_id=op)
    sources = await capture_sources(db, [hero_id])
    wallet = Wallet(db)
    if action == "intro":
        await wallet.lock(actor_id)
        hold_id = None
    else:
        hold = await wallet.hold(actor_id, "practice", op, op, amount, terms=terms)
        hold_id = hold["hold_id"]

    await db.execute(text("""
        INSERT INTO service_deliveries(id, account_id, action, quote_id, fingerprint,
                                       hero_id, owner_epoch, sources, hold_id)
        VALUES(:op,:user,:action,:quote,:fp,:hero,:epoch,CAST(:sources AS jsonb),:hold)
    """), dict(op=op, user=actor_id, action=action, quote=quote, fp=fp,
               hero=hero_id, epoch=epoch, sources=json.dumps(sources), hold=hold_id))
    if action == "intro":
        claimed = await db.scalar(text("""
            INSERT INTO introductory_claims(operation_id,account_id,state)
            VALUES(:op,:user,'HELD') ON CONFLICT DO NOTHING RETURNING true
        """), dict(op=op, user=actor_id))
        if not claimed:
            reject("INTRO_ALREADY_CLAIMED")
    receipt = await _accept_intent(db, actor_id, action, intent_id, op)
    await notify(db, op, "ACCEPTED", receipt)
    return receipt


async def _accept_intent(db, actor, action, intent, op):
    await db.execute(text("""
        INSERT INTO service_intents(account_id,action,intent_id,operation_id)
        VALUES(:actor,:action,:intent,:op)
    """), dict(actor=actor,action=action,intent=intent,op=op))
    return {"operation_id": op, "accepted": True}


async def _locked(db, op, attempt):
    row = (await db.execute(text("SELECT * FROM service_deliveries WHERE id=:op FOR UPDATE"),
                            {"op": key(op)})).mappings().one_or_none()
    if not row or type(attempt) is not int or row.attempt != attempt:
        reject("STALE_DELIVERY_ATTEMPT")
    return row


def _claim(row):
    return dict(hero_id=row.hero_id, owner_epoch=row.owner_epoch, kind="practice",
                operation_id=row.id, attempt=row.attempt)


async def _verify(db, row):
    await verify_sources(db, row.sources)
    if not await db.scalar(text("""
        SELECT true FROM hero_activity_claims WHERE hero_id=:hero_id AND owner_id=:actor
          AND kind=:kind AND operation_id=:operation_id AND owner_epoch=:owner_epoch
          AND attempt=:attempt FOR UPDATE
    """), {**_claim(row), "actor": row.account_id}):
        reject("SERVICE_RESERVATION_LOST")


async def start_delivery(db, op, attempt):
    row = await _locked(db, op, attempt)
    if row.state not in ("HELD", "STARTED"):
        reject("DELIVERY_CLOSED")
    await _verify(db, row)
    if row.state == "HELD":
        await db.execute(text("""
            UPDATE service_deliveries SET state='STARTED', updated_at=clock_timestamp() WHERE id=:op
        """), {"op": op})
    return attempt


async def retry_delivery(db, op, attempt):
    row = await _locked(db, op, attempt)
    if row.state != "STARTED":
        reject("DELIVERY_NOT_STARTED")
    await _verify(db, row)
    if not await takeover_claim(db, **_claim(row), next_attempt=attempt + 1):
        reject("STALE_DELIVERY_ATTEMPT")
    await db.execute(text("""
        UPDATE service_deliveries SET attempt=attempt+1, updated_at=clock_timestamp() WHERE id=:op
    """), {"op": op})
    return attempt + 1


async def finalize_delivery(db, op, attempt, outcome, *, actor_id=None, result_id=None,
                            policy_accepted=False, reason=None):
    """Internal delivery/technical outcome, or owner cancellation before start.

    Successful paid delivery is independent of whether the tactic changed.
    The terminal row is also the immutable confirmed service-result receipt.
    """
    row = await _locked(db, op, attempt)
    if outcome == "cancel":
        if row.account_id != actor_id:
            reject("NOT_DELIVERY_OWNER")
        reason = "cancelled_by_owner"
    elif outcome == "technical":
        key(reason)
    elif outcome == "delivered":
        key(result_id)
        if type(policy_accepted) is not bool:
            reject("INVALID_DELIVERY_RESULT")
    else:
        reject("UNKNOWN_DELIVERY_OUTCOME")
    state = {"delivered":"DELIVERED", "cancel":"CANCELLED", "technical":"FAILED"}[outcome]
    result = dict(state=state, operation_id=op, result_id=result_id, reason=reason,
                  policy_accepted=policy_accepted)
    if row.terminal is not None:
        if result != row.terminal:
            reject("DELIVERY_RESULT_CONFLICT")
        return row.terminal
    if outcome == "cancel" and row.state != "HELD":
        reject("DELIVERY_ALREADY_STARTED")
    delivered = outcome == "delivered"
    if delivered:
        if row.state != "STARTED":
            reject("DELIVERY_NOT_STARTED")
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"),
                         {"k":digest("service_result",result_id)})
        if await db.scalar(text("""
            SELECT true FROM service_deliveries
            WHERE state='DELIVERED' AND terminal->>'result_id'=:rid
        """), {"rid":result_id}):
            reject("DELIVERY_RESULT_CONFLICT")
        await _verify(db, row)
    # A confirmed non-delivery can free its own resources even if the source
    # failed validation. Never release a later attempt or a different owner.
    if not await release_claim(db, **_claim(row)):
        reject("STALE_DELIVERY_ATTEMPT")
    if row.action == "intro":
        updated = await db.scalar(text("""
            UPDATE introductory_claims SET state=:state
            WHERE account_id=:account AND operation_id=:op AND state='HELD' RETURNING true
        """), dict(state="CONSUMED" if delivered else "RELEASED", account=row.account_id, op=op))
        if not updated:
            reject("INTRO_CLAIM_LOST")
    elif delivered:
        await Wallet(db).capture(row.account_id, "practice", op)
    else:
        await Wallet(db).release(row.account_id, "practice", op, reason)
    await db.execute(text("""
        UPDATE service_deliveries SET state=:state,terminal=CAST(:receipt AS jsonb),
            updated_at=clock_timestamp() WHERE id=:op
    """), dict(state=state,receipt=json.dumps(result),op=op))
    await notify(db, op, state, result)
    return result


async def unsettled_deliveries(db, before, limit=50):
    """Inspection only. Age does not prove a worker has stopped or a refund is due."""
    return (await db.execute(text("""
        SELECT id,attempt,state,updated_at FROM service_deliveries
        WHERE terminal IS NULL AND updated_at<=:cutoff ORDER BY updated_at,id LIMIT :n
    """), dict(cutoff=before,n=max(1,min(100,limit))))).mappings().all()
