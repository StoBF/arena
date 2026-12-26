"""One isolated PostgreSQL canonical auth flow for fresh-process evidence."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.orm import sessionmaker

from app.database.models.user import User
from app.main import app


async def main() -> None:
    index = sys.argv[1] if len(sys.argv) > 1 else "0"
    suffix = f"{index}-{uuid4().hex[:8]}"
    email = f"fresh-auth-{suffix}@example.com"
    nickname = f"Fresh{index}{uuid4().hex[:7]}"
    password = "Fresh-process-password-42"
    created_id: int | None = None
    engine = create_async_engine(os.environ["DATABASE_URL"])
    sessions = sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://fresh-process") as client:
            registered = await client.post(
                "/auth/register",
                json={"email": email, "nickname": nickname, "password": password},
            )
            assert registered.status_code == 200, registered.text
            created_id = int(registered.json()["id"])
            login = await client.post("/auth/login", json={"login": email, "password": password})
            assert login.status_code == 200, login.text
            tokens = login.json()
            me = await client.get("/auth/me", headers={"Authorization": f"Bearer {tokens['access_token']}"})
            assert me.status_code == 200 and me.json()["nickname"] == nickname, me.text
            refreshed = await client.post("/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
            assert refreshed.status_code == 200, refreshed.text
            refreshed_me = await client.get(
                "/auth/me", headers={"Authorization": f"Bearer {refreshed.json()['access_token']}"}
            )
            assert refreshed_me.status_code == 200 and refreshed_me.json()["nickname"] == nickname, refreshed_me.text
        print(json.dumps({"index": index, "ok": True, "user_id": created_id, "nickname": nickname}))
    finally:
        if created_id is not None:
            async with sessions() as session:
                await session.execute(delete(User).where(User.id == created_id))
                await session.commit()
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
