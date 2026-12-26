"""Shared wallet primitives. The calling application owns commit and resource locks."""
from decimal import Decimal
import hashlib
import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select, text, func

from app.database.models.user import User
from app.database.models.wallet import WalletHold, WalletPosting, WalletReceipt, WalletOutbox


MAX_CENTS = 999_999_999_999  # users.balance / reserved are NUMERIC(12,2).


def reject(code, status=409):
    raise HTTPException(status, detail={"code": code})


def cents(value):
    """Stored major units -> exact signed minor units. No float or rounding."""
    if type(value) not in (int, Decimal):
        reject("INVALID_WALLET_MONEY", 422)
    value = Decimal(value)
    if not value.is_finite() or value.copy_abs() > Decimal("9999999999.99"):
        reject("INVALID_WALLET_MONEY", 422)
    minor = int(value * 100)
    if Decimal(minor).scaleb(-2) != value:
        reject("INVALID_WALLET_PRECISION", 422)
    return minor


def money(minor):
    if type(minor) is not int or abs(minor) > MAX_CENTS:
        reject("INVALID_WALLET_AMOUNT", 422)
    return Decimal(minor).scaleb(-2)


def _positive(minor):
    money(minor)
    if minor <= 0:
        reject("INVALID_WALLET_AMOUNT", 422)


def _name(value, limit=192):
    if not isinstance(value, str) or not value.strip() or len(value) > limit or "\0" in value:
        reject("WALLET_IDENTITY_REQUIRED", 422)
    return value


def digest(*parts):
    return hashlib.sha256(json.dumps(parts, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def adjust_reserved(user, change_cents):
    """Call only under account lock, together with the matching domain hold."""
    new_value = cents(user.reserved) + change_cents
    if new_value < 0:
        reject("WALLET_HOLD_MISMATCH")
    if new_value > cents(user.balance):
        reject("INSUFFICIENT_AVAILABLE_BALANCE", 400)
    user.reserved = money(new_value)


class Wallet:
    def __init__(self, session):
        self.db = session

    async def lock(self, *ids):
        ordered = sorted(set(ids))
        rows = (await self.db.scalars(select(User).where(User.id.in_(ordered))
            .order_by(User.id).with_for_update().execution_options(populate_existing=True))).all()
        if len(rows) != len(ordered):
            reject("WALLET_ACCOUNT_NOT_FOUND", 404)
        return {u.id: u for u in rows}

    async def serialize_command(self, actor_id, action, intent_id):
        """Serialize discovery of a not-yet-present receipt without locking unrelated actors."""
        _name(intent_id)
        if self.db.get_bind().dialect.name == "postgresql":
            await self.db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:k,0))"),
                {"k": digest("wallet-command", actor_id, action, intent_id)})

    async def receipt(self, actor_id, command, action, intent_id, *semantics):
        key = (actor_id, _name(command, 16), _name(action, 64), _name(intent_id))
        fingerprint = digest(*key[:3], *semantics)
        prior = await self.db.get(WalletReceipt, key, populate_existing=True)
        if prior is not None and prior.fingerprint != fingerprint:
            reject("WALLET_INTENT_CONFLICT")
        return prior.result if prior else None, dict(actor_id=actor_id, command=command,
            action=action, intent_id=intent_id, fingerprint=fingerprint)

    async def save(self, receipt, result):
        self.db.add(WalletReceipt(**receipt, result=result))
        await self.db.flush()
        return result

    def _notify(self, uid, identity, result):
        self.db.add(WalletOutbox(event_id=digest("wallet", uid, identity), user_id=uid, payload=result))

    async def post_locked(self, user, delta_cents, kind, business_id, *,
                          counterparty=None, hold_id=None, reverses_id=None):
        """Post once against a fresh locked account, balancing with a named source/sink.

        The caller supplies a trusted, stable business identity. User command keys
        never share a namespace with a capture or a domain settlement.
        """
        money(delta_cents)
        _positive(abs(delta_cents))
        _name(kind, 64)
        if business_id is None:
            reject("WALLET_EFFECT_ID_REQUIRED")
        account = f"user:{user.id}"
        peer = counterparty or "system:" + kind
        if not peer.startswith(("system:", "escrow:", "alliance:")) or len(peer) > 128:
            reject("WALLET_INVALID_COUNTERPARTY")
        debit, credit = (account, peer) if delta_cents < 0 else (peer, account)
        effect = digest("posting", user.id, kind, business_id)
        prior = await self.db.scalar(select(WalletPosting).where(WalletPosting.effect == effect))
        if prior:
            if (prior.debit_account, prior.credit_account, prior.amount_cents,
                    prior.hold_id, prior.reverses_id) != (debit, credit, abs(delta_cents), hold_id, reverses_id):
                reject("WALLET_EFFECT_CONFLICT")
            return prior
        new_total = cents(user.balance) + delta_cents
        if new_total < cents(user.reserved):
            reject("INSUFFICIENT_AVAILABLE_BALANCE", 400)
        user.balance = money(new_total)
        row = WalletPosting(id=str(uuid4()), effect=effect, kind=kind, debit_account=debit,
            credit_account=credit, amount_cents=abs(delta_cents), hold_id=hold_id, reverses_id=reverses_id)
        self.db.add(row)
        self._notify(user.id, effect, {"posting_id":row.id, "kind":kind,"delta_cents":delta_cents})
        await self.db.flush()
        return row

    async def system_transfer(self, kind, business_id, debit, credit, amount_cents):
        """Post a fee or upkeep while the caller owns the auction/treasury lock."""
        _positive(amount_cents)
        if not debit.startswith(("escrow:", "alliance:")) or not credit.startswith("system:"):
            reject("INVALID_SYSTEM_TRANSFER")
        key = digest("system_transfer", kind, business_id)
        prior = await self.db.scalar(select(WalletPosting).where(WalletPosting.effect == key))
        if prior:
            if (prior.debit_account, prior.credit_account, prior.amount_cents) != (debit, credit, amount_cents):
                reject("WALLET_EFFECT_CONFLICT")
            return prior
        row = WalletPosting(effect=key, kind=kind, debit_account=debit, credit_account=credit, amount_cents=amount_cents)
        self.db.add(row)
        await self.db.flush()
        return row

    async def credit(self, actor_id, action, operation_id, amount_cents):
        _positive(amount_cents)
        user = (await self.lock(actor_id))[actor_id]
        row = await self.post_locked(user, amount_cents, "credit", [action, operation_id],
                                     counterparty="system:" + _name(action, 64))
        return {"posting_id": row.id, "amount_cents": amount_cents}

    async def spend(self, actor_id, action, intent_id, amount_cents, *, terms=None):
        _positive(amount_cents)
        user = (await self.lock(actor_id))[actor_id]
        prior, receipt = await self.receipt(actor_id, "spend", action, intent_id, amount_cents, terms)
        if prior is not None:
            return prior
        row = await self.post_locked(user, -amount_cents, "spend", [action, intent_id],
                                     counterparty="system:" + action)
        return await self.save(receipt, {"posting_id":row.id, "amount_cents":amount_cents})

    async def refund(self, actor_id, posting_id):
        """Full reversal of a settled service debit; not a release of a live hold."""
        user = (await self.lock(actor_id))[actor_id]
        row = await self.db.get(WalletPosting, posting_id, with_for_update=True)
        if not row or row.debit_account != f"user:{actor_id}" or not row.credit_account.startswith("system:"):
            reject("WALLET_NOT_REFUNDABLE")
        refund = await self.post_locked(user, row.amount_cents, "refund", row.id,
            counterparty=row.credit_account, reverses_id=row.id)
        return {"posting_id":refund.id, "amount_cents":refund.amount_cents, "reverses_id":row.id}

    async def _find(self, actor_id, action, operation_id):
        return await self.db.scalar(select(WalletHold).where(WalletHold.user_id==actor_id,
            WalletHold.action==_name(action, 64), WalletHold.operation_id==_name(operation_id))
            .with_for_update().execution_options(populate_existing=True))

    async def hold(self, actor_id, action, intent_id, operation_id, amount_cents, *, terms=None):
        _positive(amount_cents)
        user = (await self.lock(actor_id))[actor_id]
        prior, receipt = await self.receipt(actor_id, "hold", action, intent_id,
                                            operation_id, amount_cents, terms)
        if prior is not None:
            return prior
        hold = await self._find(actor_id, action, operation_id)
        if hold is None:
            adjust_reserved(user, amount_cents)
            hold = WalletHold(id=str(uuid4()), user_id=actor_id, action=action, operation_id=operation_id,
                              amount_cents=amount_cents, state="HELD", terms_hash=digest(terms))
            self.db.add(hold)
            self._notify(actor_id, ["held",hold.id], {"hold_id":hold.id,"state":"HELD"})
        elif (hold.amount_cents, hold.terms_hash) != (amount_cents, digest(terms)):
            reject("WALLET_HOLD_CONFLICT")
        return await self.save(receipt, {"hold_id":hold.id,"amount_cents":amount_cents,"state":hold.state})

    async def capture(self, actor_id, action, operation_id, *, recipient_id=None):
        if recipient_id == actor_id:
            reject("WALLET_SELF_TRANSFER")
        users = await self.lock(actor_id, *(() if recipient_id is None else (recipient_id,)))
        hold = await self._find(actor_id, action, operation_id)
        if not hold or hold.state == "RELEASED":
            reject("WALLET_HOLD_NOT_ACTIVE")
        if hold.state == "CAPTURED":
            if hold.recipient_id != recipient_id:
                reject("WALLET_CAPTURE_CONFLICT")
            row = await self.db.scalar(select(WalletPosting).where(WalletPosting.hold_id == hold.id))
            if row is None:
                reject("WALLET_CAPTURE_MISSING_POSTING")
        else:
            hold.state = "CAPTURED"
            hold.closed_at = func.now()
            hold.recipient_id = recipient_id
            adjust_reserved(users[actor_id], -hold.amount_cents)
            peer = "system:" + action if recipient_id is None else "escrow:"+hold.id
            row = await self.post_locked(users[actor_id], -hold.amount_cents, "capture", hold.id,
                                          counterparty=peer, hold_id=hold.id)
            if recipient_id is not None:
                await self.post_locked(users[recipient_id], hold.amount_cents, "settle", hold.id, counterparty=peer)
        return {"posting_id":row.id, "hold_id":hold.id, "amount_cents":hold.amount_cents,"state":hold.state}

    async def release(self, actor_id, action, operation_id, reason):
        user = (await self.lock(actor_id))[actor_id]
        hold = await self._find(actor_id, action, operation_id)
        if not hold or hold.state == "CAPTURED":
            reject("WALLET_HOLD_NOT_ACTIVE")
        if hold.state == "HELD":
            hold.state = "RELEASED"
            hold.reason = _name(reason, 128)
            hold.closed_at = func.now()
            adjust_reserved(user, -hold.amount_cents)
            self._notify(actor_id, ["released", hold.id], {"hold_id":hold.id,"state":"RELEASED","reason":reason})
            await self.db.flush()
        return {"hold_id":hold.id, "amount_cents":hold.amount_cents, "state":hold.state,"reason":hold.reason}

    async def consume_once(self, consumer, event_id, apply):
        """Deduplicate a local transactional projection, not a network call.

        The subscriber may only use this session and may not commit. The
        caller controls the transaction; a failed subscriber rolls back even
        if an outer loop catches the exception and continues with another row.
        """
        if not self.db.in_transaction():
            await self.db.begin()
        async with self.db.begin_nested():
            event = await self.db.get(WalletOutbox, _name(event_id, 64),
                                      with_for_update=True, populate_existing=True)
            if event is None:
                reject("WALLET_EVENT_NOT_FOUND", 404)
            prior, receipt = await self.receipt(event.user_id, "delivery", consumer, event.event_id,
                                                event.payload)
            if prior is not None:
                return False
            await apply(self.db, event.user_id, dict(event.payload))
            if event.delivered_at is None:
                event.delivered_at = func.now()
            await self.save(receipt, {"event_id": event.event_id})
            return True

    async def reconcile(self, user_id=None):
        """Read-only executable reconciliation, never manufactures missing obligations."""
        rows = await self.db.execute(text("SELECT * FROM wallet_reconciliation WHERE "
            "(CAST(:uid AS integer) IS NULL OR user_id=:uid) ORDER BY user_id").bindparams(uid=user_id))
        return [dict(row) for row in rows.mappings()]
