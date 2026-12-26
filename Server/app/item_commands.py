"""Actor-scoped physical-operation receipts, no independent transaction."""
import hashlib
import json

from fastapi import HTTPException
from sqlalchemy import text


def _digest(values):
    raw = json.dumps(values, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class ItemCommand:
    """Serialize a missing command key without serializing unrelated heroes."""

    def __init__(self, db, actor, action, intent, parameters):
        self.db = db
        if intent is not None and (not isinstance(intent, str) or not intent.strip()
                                   or len(intent) > 192 or "\0" in intent):
            raise HTTPException(422, detail={"code": "INVALID_ITEM_INTENT"})
        self.key = {"actor": int(actor), "action": action, "intent": intent,
                    "fp": _digest(parameters)}

    async def prior(self):
        if self.key["intent"] is None:
            return None
        identity = _digest([self.key[k] for k in ("actor", "action", "intent")])
        await self.db.execute(text("SELECT pg_advisory_xact_lock(:identity)"),
                              {"identity": int(identity[:15], 16)})
        prior = (await self.db.execute(text("""
            SELECT fingerprint, response FROM item_operation_receipts
             WHERE actor_id=:actor AND action=:action AND intent_id=:intent
        """), self.key)).first()
        if prior and prior.fingerprint != self.key["fp"]:
            raise HTTPException(409, detail={"code": "ITEM_INTENT_CONFLICT"})
        return prior.response if prior else None

    async def save(self, response, effect, *, notify=True):
        # The receipt is a historical copy. Replaying a successful equip never
        # grants permission to reread the next owner's current loadout.
        payload = json.dumps(response, ensure_ascii=False, allow_nan=False)
        if self.key["intent"] is not None:
            await self.db.execute(text("""
                INSERT INTO item_operation_receipts(actor_id,action,intent_id,fingerprint,response)
                VALUES(:actor,:action,:intent,:fp,CAST(:payload AS jsonb))
            """), {**self.key, "payload": payload})
        if notify:
            await self.db.execute(text("""
                INSERT INTO item_operation_outbox(event_key,actor_id,action,payload)
                VALUES(:effect,:actor,:action,CAST(:payload AS jsonb))
            """), {**self.key, "payload": payload, "effect": _digest([self.key["action"], effect])})
        return response
