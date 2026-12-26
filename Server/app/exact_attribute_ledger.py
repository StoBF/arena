"""Generic durable grants. No hero, boss, death, reward or replay write integration.

The engine must use a role granted arena_exact_ledger_writer, not schema owner.
Each public command owns its transaction; enqueue commits before application so
overflow or a dead worker cannot erase accepted evidence. Do not nest in a live
gameplay settlement: that integration has not been authorized.
"""
import json
from sqlalchemy import text
from app.domain.exact_attributes import exact_vector, ExactAttributeError

class ExactLedgerError(RuntimeError):
    def __init__(self, code, consequence_id):
        self.code, self.consequence_id = code, consequence_id
        super().__init__(f"{code}: {consequence_id}")

class ExactAttributeLedger:
    def __init__(self, engine): self.engine=engine

    async def enqueue(self, consequence_id, account_id, attributes, evidence):
        vector=exact_vector(attributes)
        if not isinstance(evidence,dict) or not evidence:
            raise ExactAttributeError("MISSING_GRANT_EVIDENCE","evidence")
        # allow_nan=False also rejects nonfinite evidence before a DB call.
        payload=json.dumps(evidence,sort_keys=True,allow_nan=False)
        async with self.engine.begin() as conn:
            result=await conn.execute(text("SELECT exact_progression.enqueue(:id, :account, CAST(:vector AS jsonb), CAST(:evidence AS jsonb))"),
                dict(id=consequence_id,account=account_id,vector=json.dumps(vector),evidence=payload))
            return result.scalar_one()

    async def apply(self, consequence_id):
        async with self.engine.begin() as conn:
            result=await conn.execute(text("SELECT exact_progression.apply_grant(:id)"),dict(id=consequence_id))
            outcome=result.scalar_one()
        # Raise only AFTER committing PENDING+error evidence.
        if outcome['status']!='APPLIED':
            raise ExactLedgerError(outcome['error'],consequence_id)
        return outcome
