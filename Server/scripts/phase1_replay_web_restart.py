"""Real HTTP Combat V2 replay retrieval across a web-process restart."""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

import httpx
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = ROOT / "test-results" / "phase1-e2e" / "replay-web-restart.json"


def port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def seed_heroes(a: int, b: int) -> tuple[int, int]:
    from app.database.models.hero import Hero, HeroStats
    from app.database.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        result = []
        for owner, name, role in ((a, "Restart Alpha", "STRIKER"), (b, "Restart Beta", "VANGUARD")):
            hero = Hero(name=name, owner_id=owner, primary_role=role, locale="en")
            session.add(hero)
            await session.flush()
            session.add(HeroStats(hero_id=hero.id, health=120, stamina=90, defense=12, vision=12, speed=12, agility=12, luck=5, willpower=8))
            result.append(int(hero.id))
        await session.commit()
        return result[0], result[1]


async def wait_ready(client: httpx.AsyncClient) -> None:
    for _ in range(100):
        try:
            r = await client.get("/health/ready")
            if r.status_code == 200 and r.json().get("ready") is True:
                return
        except Exception:
            pass
        await asyncio.sleep(0.2)
    raise RuntimeError("web readiness timeout")


async def register(client: httpx.AsyncClient, label: str) -> tuple[int, str]:
    suffix = uuid4().hex[:10]
    email = f"restart_{label}_{suffix}@example.com"
    password = "Arena-Restart-Password-42!"
    nickname = f"Restart_{label}_{suffix}"
    r = await client.post("/auth/register", json={"email": email, "nickname": nickname, "password": password})
    assert r.status_code == 200, r.text
    r = await client.post("/auth/login", json={"login": email, "password": password})
    assert r.status_code == 200, r.text
    token = r.json()["access_token"]
    return int((await client.get("/auth/me", headers=auth(token))).json()["id"]), token


async def main() -> None:
    url = os.getenv("ARENA_TEST_DATABASE_URL", "")
    if "arena_test" not in url:
        raise RuntimeError("guard requires arena_test")
    from app.database.session import AsyncSessionLocal
    async with AsyncSessionLocal() as session:
        db = str((await session.execute(text("select current_database()"))).scalar_one())
        rev = str((await session.execute(text("select version_num from alembic_version"))).scalar_one())
    p = port()
    env = os.environ.copy()
    env["CRAFT_WORKER_ENABLED"] = "false"
    log_path = ROOT / "test-results" / "phase1-e2e" / "replay-web-restart.log"
    log = log_path.open("w", encoding="utf-8")
    cmd = [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(p), "--log-level", "warning", "--no-access-log"]
    process = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, text=True)
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{p}", timeout=60) as client:
            await wait_ready(client)
            user_a, token_a = await register(client, "a")
            user_b, token_b = await register(client, "b")
            hero_a, hero_b = await seed_heroes(user_a, user_b)
            created = await client.post("/battle/room/create", headers=auth(token_a), json={"mode": "one_v_one", "hero_ids": [hero_a]})
            assert created.status_code == 200, created.text
            room = int(created.json()["id"])
            joined = await client.post(f"/battle/room/{room}/join", headers=auth(token_b), json={"hero_ids": [hero_b]})
            assert joined.status_code == 200, joined.text
            for token, hero, target in ((token_a, hero_a, hero_b), (token_b, hero_b, hero_a)):
                assert (await client.post(f"/battle/room/{room}/directive", headers=auth(token), json={"opening_mode": "focus_fire", "priority_target": str(target)})).status_code == 200
                assert (await client.post(f"/battle/room/{room}/order", headers=auth(token), json={"hero_id": hero, "stance": "attack", "primary_action": "basic_attack", "primary_target": str(target), "fallback_rule": "nearest_enemy"})).status_code == 200
            assert (await client.post(f"/battle/room/{room}/ready", headers=auth(token_a))).status_code == 200
            assert (await client.post(f"/battle/room/{room}/ready", headers=auth(token_b))).status_code == 200
            for _ in range(120):
                state = await client.get(f"/battle/room/{room}", headers=auth(token_a))
                if state.json().get("status") == "completed":
                    break
                await asyncio.sleep(0.25)
            assert state.json().get("status") == "completed", state.text
            manifest = await client.get(f"/battle/room/{room}/replay-manifest", headers=auth(token_a))
            assert manifest.status_code == 200, manifest.text
            battle_uuid = manifest.json()["battle_uuid"]
            first = {
                "manifest": manifest.json(),
                "events": (await client.get(f"/combat-replays/{battle_uuid}/events", headers=auth(token_a))).json(),
                "checkpoints": (await client.get(f"/combat-replays/{battle_uuid}/checkpoints", headers=auth(token_a))).json(),
            }
            process.terminate()
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=10)
            process = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, text=True)
            await wait_ready(client)
            second = {
                "manifest": (await client.get(f"/battle/room/{room}/replay-manifest", headers=auth(token_a))).json(),
                "events": (await client.get(f"/combat-replays/{battle_uuid}/events", headers=auth(token_a))).json(),
                "checkpoints": (await client.get(f"/combat-replays/{battle_uuid}/checkpoints", headers=auth(token_a))).json(),
            }
            result = {"database": db, "revision": rev, "room_id": room, "battle_uuid": battle_uuid, "web_restart_ready": True, "identical_after_restart": first == second, "event_count": len(first["events"].get("events", [])), "checkpoint_count": len(first["checkpoints"].get("checkpoints", []))}
    finally:
        if process.poll() is None:
            process.terminate()
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=10)
        log.close()
    OUT.write_text(json.dumps(result, indent=2, sort_keys=True), encoding="utf-8")
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    asyncio.run(main())
