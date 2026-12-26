import asyncio
import json
from redis.asyncio import Redis
from typing import AsyncGenerator, Optional
import os

REDIS_URL = os.getenv("REDIS_URL")

# In test environments the REDIS_URL may be intentionally unset; provide
# a lightweight no-op stub so import-time operations and test collection
# do not fail. In production the environment must provide `REDIS_URL`.
if REDIS_URL:
    redis_pubsub = Redis.from_url(REDIS_URL, encoding="utf-8", decode_responses=True)
else:
    class _StubPubSub:
        async def publish(self, *args, **kwargs):
            return 0

        async def sadd(self, *args, **kwargs):
            return 0

        async def sismember(self, *args, **kwargs):
            return False

        async def srem(self, *args, **kwargs):
            return 0

        def pubsub(self):
            return self

        async def subscribe(self, *args, **kwargs):
            return

        async def listen(self):
            if False:
                yield

        async def unsubscribe(self, *args, **kwargs):
            return

        async def close(self):
            return

    redis_pubsub = _StubPubSub()

# Канали: general, trade, private:{user_id}
AUCTIONS_UPDATES_CHANNEL = "auctions:updates"
CRAFT_UPDATES_CHANNEL = "craft:updates"


def get_channel_name(channel: str, user_id: Optional[int] = None) -> str:
    if channel in ("general", "trade", "system"):
        return f"chat:{channel}"
    if channel == "private" and user_id is not None:
        return f"chat:private:{user_id}"
    raise ValueError("Invalid channel")

async def publish_message(channel: str, message: dict, user_id: Optional[int] = None):
    chan = get_channel_name(channel, user_id)
    await redis_pubsub.publish(chan, json.dumps(message))

async def subscribe_channel(channel: str, user_id: Optional[int] = None, *, on_subscribed=None) -> AsyncGenerator[dict, None]:
    chan = get_channel_name(channel, user_id)
    pubsub = redis_pubsub.pubsub()
    await pubsub.subscribe(chan)
    try:
        if on_subscribed is not None:
            await on_subscribed()
        async for msg in pubsub.listen():
            if msg["type"] == "message":
                yield json.loads(msg["data"])
    finally:
        await pubsub.unsubscribe(chan)
        if hasattr(pubsub, "aclose"):
            await pubsub.aclose()
        else:
            await pubsub.close()


async def publish_auction_update(message: dict):
    await redis_pubsub.publish(AUCTIONS_UPDATES_CHANNEL, json.dumps(message))


async def publish_craft_update(message: dict):
    await redis_pubsub.publish(CRAFT_UPDATES_CHANNEL, json.dumps(message))


async def subscribe_auction_updates() -> AsyncGenerator[dict, None]:
    pubsub = redis_pubsub.pubsub()
    await pubsub.subscribe(AUCTIONS_UPDATES_CHANNEL)
    try:
        async for msg in pubsub.listen():
            if msg["type"] == "message":
                yield json.loads(msg["data"])
    finally:
        await pubsub.unsubscribe(AUCTIONS_UPDATES_CHANNEL)
        await pubsub.close()
