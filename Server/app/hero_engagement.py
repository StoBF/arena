"""Opt-in durable engagement primitive; no default route or schema activation.

Requires provisioned life_foundation schema. The caller supplies an existing
transaction and authenticated owner/subject revision. No commit, flag fallback,
legacy migration, death evaluation or entitlement decision is made here.
"""
from dataclasses import dataclass
import hashlib
import json
from sqlalchemy import text


@dataclass(frozen=True, slots=True)
class EngagementRequest:
    subject_id: str
    owner_id: int
    epoch: int
    revision: int
    token: str
    mode: str
    encounter: str
    payload: dict


class HeroEngagementAuthority:
    def __init__(self, connection):
        self.connection = connection

    async def acquire(self, request: EngagementRequest):
        for value in (request.owner_id, request.epoch, request.revision):
            if type(value) is not int or not 1 <= value <= 2**63-1:
                raise ValueError("ENGAGEMENT_INTEGER_INVALID")
        for value in (request.subject_id, request.token, request.encounter):
            if type(value) is not str or not 1 <= len(value) <= 128:
                raise ValueError("ENGAGEMENT_ID_INVALID")
        if request.mode not in {'raid','pvp','tactical','challenge','auction','equipment','healing','resurrection','delete','training'}:
            raise ValueError("ENGAGEMENT_MODE_INVALID")
        if type(request.payload) is not dict:
            raise ValueError("ENGAGEMENT_PAYLOAD_INVALID")
        digest = hashlib.sha256(json.dumps(request.payload, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()
        result = await self.connection.execute(text('SELECT life_foundation.acquire(:subject,:owner,:epoch,:revision,:token,:mode,:encounter,:hash)'),
            dict(subject=request.subject_id, owner=request.owner_id, epoch=request.epoch, revision=request.revision,
                token=request.token,mode=request.mode,encounter=request.encounter,hash=digest))
        return result.scalar_one()

    async def acquire_team(self, requests):
        rows = sorted(requests, key=lambda r:r.subject_id)
        if len({r.subject_id for r in rows}) != len(rows):
            raise ValueError("ENGAGEMENT_DUPLICATE_SUBJECT")
        # Caller must roll back the entire transaction on any failed member.
        return [await self.acquire(r) for r in rows]

    async def release(self, *, subject_id: str, token: str, fence: int, reason: str):
        if type(fence) is not int or fence < 1 or reason not in {'success','cancel','technical'}:
            raise ValueError("ENGAGEMENT_RELEASE_INVALID")
        result = await self.connection.execute(text('SELECT life_foundation.release(:subject,:token,:fence,:reason)'),
            dict(subject=subject_id,token=token,fence=fence,reason=reason))
        return result.scalar_one()
