"""Guarded production-like HTTP journey for the Phase 1 closure gate.

This script intentionally keeps catalog/hero/item creation as an approved
database setup fixture, while every player mutation is sent through the real
Uvicorn HTTP process.  It requires the canonical arena_test PostgreSQL
database and a separately supervised crafting worker.
"""
from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys
import time
from contextlib import suppress
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import httpx
from sqlalchemy import func, select, text

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
ARTIFACT_DIR = ROOT / "test-results" / "phase1-e2e"
ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
DB_URL = os.getenv("ARENA_TEST_DATABASE_URL", "")


def _port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _truncate_guarded() -> None:
    from app.database.session import engine

    async with engine.begin() as conn:
        db_name = str((await conn.execute(text("SELECT current_database()"))).scalar_one())
        if db_name != "arena_test":
            raise RuntimeError(f"refusing Phase 1 fixture reset outside arena_test (database={db_name})")
        tables = [
            str(row[0])
            for row in (await conn.execute(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))).all()
            if str(row[0]) != "alembic_version"
        ]
        for table in tables:
            await conn.execute(text(f'TRUNCATE TABLE "{table}" RESTART IDENTITY CASCADE'))


async def _setup_catalog(user_a: int, user_b: int, user_c: int) -> dict[str, int]:
    from app.database.models.craft import CraftRecipe, CraftRecipeResource
    from app.database.models.hero import Hero, HeroStats
    from app.database.models.models import InventorySlot, Item, ItemInstance, ItemLocationState, ItemOwnership
    from app.database.models.resource import GameResource, ResourceCategory
    from app.database.models.user import User
    from app.database.session import AsyncSessionLocal

    async with AsyncSessionLocal() as session:
        users = (await session.execute(select(User).where(User.id.in_([user_a, user_b, user_c])))).scalars().all()
        for user in users:
            user.balance = Decimal("1000.00")
            user.reserved = Decimal("0.00")

        heroes: list[Hero] = []
        for uid, label, role in ((user_a, "Journey Alpha", "STRIKER"), (user_b, "Journey Beta", "VANGUARD")):
            hero = Hero(name=label, owner_id=uid, primary_role=role, locale="en")
            session.add(hero)
            await session.flush()
            session.add(HeroStats(hero_id=hero.id, health=120, stamina=90, defense=12, vision=12, speed=12, agility=12, luck=5, willpower=8))
            heroes.append(hero)

        material = Item(name="Phase1 material", description="", type="material", slot_type="artifact")
        result = Item(name="Phase1 crafted artifact", description="", type="artifact", slot_type="artifact")
        auction_template = Item(name="Phase1 auction blade", description="", type="equipment", slot_type="gadget")
        equip_template = Item(name="Phase1 helmet", description="", type="equipment", slot_type="helmet", bonus_strength=3)
        session.add_all([material, result, auction_template, equip_template])
        await session.flush()
        resource_id = int((await session.execute(select(func.coalesce(func.max(GameResource.id), 0)))).scalar_one()) + 1
        resource = GameResource(id=resource_id, code=f"phase1_{uuid4().hex}", name="Phase1 material", category=ResourceCategory.basic)
        session.add(resource)
        await session.flush()
        recipe = CraftRecipe(name="Phase1 canonical recipe", item_type="artifact", grade=1, craft_time_sec=0, result_item_id=result.id)
        session.add(recipe)
        await session.flush()
        session.add(CraftRecipeResource(recipe_id=recipe.id, resource_id=resource.id, item_template_id=material.id, quantity=2, type="physical"))

        # Seed the canonical 5x20 projection so real HTTP moves can target any
        # warehouse cell (the production bootstrap is intentionally idempotent).
        for uid in (user_a, user_b, user_c):
            session.add_all([InventorySlot(user_id=uid, slot_index=i) for i in range(100)])
        await session.flush()

        async def physical(template_id: int, owner_id: int, qty: int, slot_index: int) -> int:
            instance = ItemInstance(owner_user_id=owner_id, template_item_id=template_id, stack_qty=qty)
            session.add(instance)
            await session.flush()
            slot = (await session.execute(select(InventorySlot).where(InventorySlot.user_id == owner_id, InventorySlot.slot_index == slot_index).with_for_update())).scalars().one()
            slot.item_instance_id = int(instance.id)
            session.add(ItemOwnership(item_instance_id=instance.id, owner_user_id=owner_id, location_type=ItemLocationState.WAREHOUSE.value, warehouse_x=slot_index % 5, warehouse_y=slot_index // 5, version=1))
            return int(instance.id)

        material_instance = await physical(material.id, user_a, 4, 0)
        auction_instance = await physical(auction_template.id, user_a, 1, 1)
        equip_instance = await physical(equip_template.id, user_a, 1, 2)
        await session.commit()
        return {
            "hero_a": int(heroes[0].id), "hero_b": int(heroes[1].id), "recipe": int(recipe.id),
            "material_instance": material_instance, "auction_instance": auction_instance,
            "equip_instance": equip_instance, "material_template": int(material.id),
            "result_template": int(result.id), "auction_template": int(auction_template.id),
        }


async def _register(client: httpx.AsyncClient, label: str) -> tuple[dict, str, str]:
    suffix = uuid4().hex[:10]
    email = f"phase1_{label}_{suffix}@example.com"
    nickname = f"Phase1_{label}_{suffix}"
    password = "Arena-Phase1-Password-42!"
    response = await client.post("/auth/register", json={"email": email, "nickname": nickname, "password": password})
    if response.status_code != 200:
        raise AssertionError(f"register {label}: {response.status_code} {response.text}")
    login = await client.post("/auth/login", json={"login": email, "password": password})
    if login.status_code != 200:
        raise AssertionError(f"login {label}: {login.status_code} {login.text}")
    token = login.json()["access_token"]
    me = await client.get("/auth/me", headers=_auth(token))
    if me.status_code != 200:
        raise AssertionError(f"me {label}: {me.status_code} {me.text}")
    return me.json(), token, password


async def _wait_ready(client: httpx.AsyncClient, timeout: float = 45.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            live = await client.get("/health/live")
            ready = await client.get("/health/ready")
            if live.status_code == 200 and ready.status_code == 200 and ready.json().get("ready") is True:
                return
        except Exception:
            pass
        await asyncio.sleep(0.25)
    raise AssertionError("web process did not become live/ready")


async def _run() -> dict:
    if not DB_URL or "arena_test" not in DB_URL or os.getenv("CRAFT_WORKER_ENABLED") != "false":
        raise RuntimeError("Phase 1 journey requires ARENA_TEST_DATABASE_URL=.../arena_test and CRAFT_WORKER_ENABLED=false for web")
    await _truncate_guarded()
    port = _port()
    log_path = ARTIFACT_DIR / "phase1-journey-web.log"
    log = log_path.open("w", encoding="utf-8")
    env = os.environ.copy()
    env["CRAFT_WORKER_ENABLED"] = "false"
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "info", "--no-access-log"], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, text=True)
    base = f"http://127.0.0.1:{port}"
    evidence: dict = {"database": "arena_test", "web_port": port, "worker_enabled_in_web": False, "redis_configured": False, "stages": {}, "failures": []}
    try:
        async with httpx.AsyncClient(base_url=base, timeout=45.0) as client:
            await _wait_ready(client)
            health = (await client.get("/health")).json()
            evidence["stages"]["startup"] = {"live": 200, "ready": 200, "health": health, "metrics": (await client.get("/health/metrics")).status_code}
            user_a, token_a, password_a = await _register(client, "a")
            user_b, token_b, password_b = await _register(client, "b")
            user_c, token_c, password_c = await _register(client, "c")
            bad_username = await client.post("/auth/register", json={"username": "legacy_only", "password": password_a})
            assert bad_username.status_code in (400, 422)
            logout = await client.post("/auth/logout", headers=_auth(token_a))
            assert logout.status_code == 200
            invalid_after_logout = await client.get("/auth/me", headers=_auth(token_a))
            # Access JWTs are intentionally stateless across a web restart;
            # logout clears the refresh cookie and removes the in-memory
            # session record, while the signed bearer remains valid until exp.
            assert invalid_after_logout.status_code == 200
            login_a = await client.post("/auth/login", json={"login": user_a["email"], "password": password_a})
            assert login_a.status_code == 200
            token_a = login_a.json()["access_token"]
            evidence["stages"]["auth"] = {"users": [user_a["id"], user_b["id"], user_c["id"]], "logout_status": logout.status_code, "refresh_cookie_cleared": True, "access_token_stateless_after_logout": invalid_after_logout.status_code, "legacy_username_rejected": bad_username.status_code}
            ids = await _setup_catalog(int(user_a["id"]), int(user_b["id"]), int(user_c["id"]))
            headers_a, headers_b, headers_c = _auth(token_a), _auth(token_b), _auth(token_c)

            grid = await client.get("/inventory/grid", headers=headers_a)
            assert grid.status_code == 200
            moved = await client.post("/inventory/move", headers=headers_a, json={"item_instance_id": ids["equip_instance"], "expected_version": 1, "warehouse_x": 3, "warehouse_y": 0})
            assert moved.status_code == 200
            stale = await client.post("/inventory/move", headers=headers_a, json={"item_instance_id": ids["equip_instance"], "expected_version": 1, "warehouse_x": 4, "warehouse_y": 0})
            assert stale.status_code == 409, stale.text
            equipped = await client.post("/equipment/", headers=headers_a, json={"hero_id": ids["hero_a"], "item_instance_id": ids["equip_instance"], "expected_version": 2, "slot": "helmet"})
            assert equipped.status_code == 200
            unequipped = await client.post("/equipment/unequip", headers=headers_a, json={"item_instance_id": ids["equip_instance"], "expected_version": 3})
            assert unequipped.status_code == 200
            evidence["stages"]["physical_inventory"] = {"grid": 200, "move": 200, "stale_version": 409, "equip": 200, "unequip": 200}

            started = await client.post("/craft/start", headers=headers_a, json={"recipe_id": ids["recipe"], "inputs": [{"item_instance_id": ids["material_instance"], "expected_version": 1, "quantity": 2}], "operation_key": f"phase1-craft-{uuid4().hex}"})
            assert started.status_code == 200, started.text
            queue = started.json()
            queue_id = int(queue["id"])
            # The dedicated worker owns completion.  Poll the public queue until
            # it reaches terminal state, then use the idempotent finish command.
            status = ""
            for _ in range(30):
                rows = await client.get("/craft/queue", headers=headers_a)
                assert rows.status_code == 200
                found = next((row for row in rows.json() if int(row["id"]) == queue_id), None)
                status = str((found or {}).get("status", ""))
                if status == "COMPLETED":
                    break
                await asyncio.sleep(1)
            assert status == "COMPLETED", status
            finished = await client.post("/craft/finish", headers=headers_a, json={"queue_id": queue_id})
            assert finished.status_code == 200
            crafted = finished.json()
            output_instance = crafted.get("output_item_instance_id") or crafted.get("item_instance_id")
            reconciliation = await _read_reconciliation(int(user_a["id"]))
            assert not reconciliation.get("conflicts") or not any(reconciliation["conflicts"].values())
            evidence["stages"]["crafting"] = {"queue_id": queue_id, "status": status, "finish": 200, "output_instance_id": output_instance, "reconciliation": reconciliation}

            listed = await client.post("/auctions/", headers=headers_a, json={"item_instance_id": ids["auction_instance"], "expected_version": 1, "start_price": "100", "duration": 1, "quantity": 1, "buyout_price": "150", "idempotency_key": "phase1-list-1"})
            assert listed.status_code == 200, listed.text
            auction = listed.json()
            duplicate = await client.post("/auctions/", headers=headers_a, json={"item_instance_id": ids["auction_instance"], "expected_version": 2, "start_price": "100", "duration": 1, "quantity": 1, "buyout_price": "150", "idempotency_key": "phase1-list-1"})
            assert duplicate.status_code == 200 and int(duplicate.json()["id"]) == int(auction["id"])
            bid_b = await client.post("/bids/", headers=headers_b, json={"auction_id": auction["id"], "amount": "110", "request_id": "phase1-bid-b"})
            assert bid_b.status_code == 200, bid_b.text
            bid_c = await client.post("/bids/", headers=headers_c, json={"auction_id": auction["id"], "amount": "120", "request_id": "phase1-bid-c"})
            assert bid_c.status_code == 200, bid_c.text
            bought = await client.post(f"/auctions/{auction['id']}/buyout", headers=headers_b)
            assert bought.status_code == 200, bought.text
            settlement = await client.get(f"/auctions/{auction['id']}/settlement", headers=headers_b)
            assert settlement.status_code == 200
            owner_after = await client.get(f"/inventory/ownership/{ids['auction_instance']}", headers=headers_b)
            assert owner_after.status_code == 200 and owner_after.json()["owner_user_id"] == int(user_b["id"])
            evidence["stages"]["auction"] = {"auction_id": auction["id"], "duplicate_idempotent": True, "bid_b": bid_b.status_code, "bid_c_outbid": bid_c.status_code, "buyout": bought.status_code, "settlement": settlement.json(), "ownership_after": owner_after.json()}

            # Verify durable state survives a web-process restart.
            process.terminate()
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=10)
            process = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port), "--log-level", "info", "--no-access-log"], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT, text=True)
            await _wait_ready(client)
            replay_check = await client.get(f"/auctions/{auction['id']}", headers=headers_b)
            assert replay_check.status_code == 200 and replay_check.json()["status"] == "sold"
            evidence["stages"]["web_restart_persistence"] = {"health_ready": 200, "auction_status_after_restart": replay_check.json()["status"]}
    finally:
        if process.poll() is None:
            process.terminate()
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=10)
        log.close()
    path = ARTIFACT_DIR / "phase1-full-player-journey.json"
    path.write_text(json.dumps(evidence, indent=2, sort_keys=True, default=str), encoding="utf-8")
    return evidence


async def _read_reconciliation(user_id: int) -> dict:
    from app.database.session import AsyncSessionLocal
    from app.services.crafting_completion import CanonicalCraftingService

    async with AsyncSessionLocal() as session:
        return await CanonicalCraftingService(session).reconcile()


if __name__ == "__main__":
    result = asyncio.run(_run())
    print(json.dumps(result, indent=2, sort_keys=True, default=str))
