"""At-least-once terminal notification after committed battle finality."""
import asyncio
from uuid import uuid4

from .store import ExecutionStore


class OutboxPublisher:
    def __init__(self, sessions, policy, publish, *, owner=None):
        self.sessions, self.policy, self.publish = sessions, policy, publish
        self.owner = owner or "outbox:" + str(uuid4())
        self.delivered = 0
        self.failures = 0

    async def __call__(self, limit=16):
        for _ in range(limit):
            async with self.sessions() as session:
                async with session.begin():
                    lease = await ExecutionStore(session, self.policy).claim_outbox(self.owner)
            if lease is None:
                return
            # Claim COMMIT is above. A failed network send leaves the durable
            # item unacknowledged; duplicate delivery is expected after retry.
            try:
                if lease.payload["room_id"] is not None:
                    await asyncio.wait_for(self.publish(lease.payload), timeout=max(1, self.policy.lease_seconds // 2))
                async with self.sessions() as session:
                    async with session.begin():
                        await ExecutionStore(session, self.policy).acknowledge_outbox(lease)
                self.delivered += 1
            except Exception:
                self.failures += 1

