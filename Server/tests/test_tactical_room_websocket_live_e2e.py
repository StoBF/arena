"""Real Uvicorn/PostgreSQL tactical-room WebSocket lifecycle acceptance test."""
from __future__ import annotations

import asyncio
import json
import os
import re
import socket
import subprocess
import sys
from contextlib import suppress
from datetime import timedelta
from pathlib import Path
from urllib.parse import quote
from uuid import uuid4

import httpx
import pytest
import websockets
from sqlalchemy import func, select
from websockets.exceptions import InvalidStatus

from app.database.models.battle_room import BattleResult, BattleRoom
from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
from app.database.models.hero import Hero, HeroStats
from app.utils.jwt import create_access_token
from tests.database_isolation import disposable_database_url


ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "test-results" / "phase1-closure"


def _unused_loopback_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _register(client: httpx.AsyncClient, label: str) -> tuple[dict, str]:
    suffix = uuid4().hex[:10]
    username = f"ws_e2e_{label}_{suffix}"
    email = f"{username}@example.com"
    password = "Arena-E2E-Password-42!"
    response = await client.post(
        "/auth/register",
        json={"email": email, "nickname": username, "password": password},
    )
    assert response.status_code == 200, response.text
    response = await client.post("/auth/login", json={"login": email, "password": password})
    assert response.status_code == 200, response.text
    token = response.json()["access_token"]
    me = await client.get("/auth/me", headers=_auth(token))
    assert me.status_code == 200, me.text
    return me.json(), token


async def _hero(session, owner_id: int, name: str) -> int:
    hero = Hero(name=name, owner_id=owner_id, primary_role="STRIKER", locale="en")
    session.add(hero)
    await session.flush()
    session.add(
        HeroStats(
            hero_id=hero.id,
            health=120,
            stamina=90,
            defense=12,
            vision=12,
            speed=12,
            agility=12,
            luck=5,
            willpower=8,
        )
    )
    await session.commit()
    return int(hero.id)


async def _create_room(client, token_a, token_b, hero_a, hero_b) -> int:
    response = await client.post(
        "/battle/room/create",
        json={"mode": "one_v_one", "hero_ids": [hero_a]},
        headers=_auth(token_a),
    )
    assert response.status_code == 200, response.text
    room_id = int(response.json()["id"])
    response = await client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hero_b]},
        headers=_auth(token_b),
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "planning"
    return room_id


def _ws_url(port: int, room_id: int, token: str | None) -> str:
    suffix = "" if token is None else f"?token={quote(token, safe='')}"
    return f"ws://127.0.0.1:{port}/battle/room/ws/{room_id}{suffix}"


async def _connect(port: int, room_id: int, token: str):
    return await websockets.connect(_ws_url(port, room_id, token), open_timeout=5, close_timeout=5)


async def _receive_event(websocket, event_name: str, *, timeout: float = 30.0) -> tuple[dict, list[dict]]:
    seen: list[dict] = []
    async with asyncio.timeout(timeout):
        while True:
            payload = json.loads(await websocket.recv())
            seen.append(payload)
            if payload.get("event") == event_name:
                return payload, seen


async def _assert_event_not_repeated(websocket, event_name: str) -> None:
    try:
        payload = json.loads(await asyncio.wait_for(websocket.recv(), timeout=0.15))
    except TimeoutError:
        return
    assert payload.get("event") != event_name, payload


async def _assert_denied(url: str) -> int:
    with pytest.raises(InvalidStatus) as captured:
        await websockets.connect(url, open_timeout=5)
    return int(captured.value.response.status_code)


async def _poll_health(client: httpx.AsyncClient) -> None:
    last_error: Exception | None = None
    for _ in range(80):
        try:
            health = await client.get("/health")
            status = await client.get("/server/status")
            if health.status_code == status.status_code == 200 and health.json().get("db") is True:
                return
        except Exception as exc:  # server is still starting
            last_error = exc
        await asyncio.sleep(0.1)
    pytest.fail(f"live Uvicorn did not become healthy: {last_error}")


async def _room_counts(session, room_id: int) -> dict[str, int]:
    await session.rollback()
    battle_ids = list(
        (await session.execute(select(CombatV2Battle.id).where(CombatV2Battle.room_id == room_id))).scalars()
    )
    return {
        "battle_results": int(
            await session.scalar(select(func.count()).select_from(BattleResult).where(BattleResult.room_id == room_id))
            or 0
        ),
        "combat_v2_battles": len(battle_ids),
        "replay_manifests": int(
            await session.scalar(
                select(func.count()).select_from(CombatV2ReplayManifest).where(
                    CombatV2ReplayManifest.battle_id.in_(battle_ids)
                )
            )
            or 0
        ) if battle_ids else 0,
    }


@pytest.mark.asyncio
async def test_live_tactical_room_websocket_lifecycle(async_session) -> None:
    # The HTTP server and fixture must write to the same explicitly isolated DB.
    db_url = disposable_database_url(async_session.bind.url.render_as_string(hide_password=False), postgres_only=True)
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    server_log_path = ARTIFACT_DIR / "ws-server.log"
    client_log_path = ARTIFACT_DIR / "ws-client.log"
    events_path = ARTIFACT_DIR / "ws-events.json"
    registry_path = ARTIFACT_DIR / "ws-registry-summary.json"
    port = _unused_loopback_port()
    env = os.environ.copy()
    env.update(
        {
            "APP_ENV": "testing",
            "ARENA_TEST_DATABASE_URL": db_url,
            "DATABASE_URL": db_url,
            "JWT_SECRET_KEY": "arena-test-only-jwt-secret-not-for-deployment",
            "REDIS_URL": "",
            "RUN_ALEMBIC_ON_STARTUP": "false",
        }
    )
    all_events: dict[str, list[dict]] = {"room_1": [], "room_2": []}
    auth_matrix: dict[str, int | str] = {}
    room_counts: dict[str, dict[str, int]] = {}
    server_log = server_log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "info",
            "--no-access-log",
        ],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        stdout=server_log,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=45.0) as client:
            await _poll_health(client)
            for _ in range(3):
                assert (await client.get("/health")).json()["db"] is True
                assert (await client.get("/server/status")).status_code == 200

            user_a, token_a = await _register(client, "a")
            user_b, token_b = await _register(client, "b")
            outsider, outsider_token = await _register(client, "outsider")
            hero_a = await _hero(async_session, int(user_a["id"]), "WS Phase1 Alpha")
            hero_b = await _hero(async_session, int(user_b["id"]), "WS Phase1 Beta")
            room_1 = await _create_room(client, token_a, token_b, hero_a, hero_b)

            expired = create_access_token(
                {"sub": str(user_a["id"]), "role": "user"},
                expires_delta=timedelta(seconds=-1),
            )
            auth_matrix["missing_token"] = await _assert_denied(_ws_url(port, room_1, None))
            auth_matrix["malformed_token"] = await _assert_denied(_ws_url(port, room_1, "not-a-jwt"))
            auth_matrix["expired_token"] = await _assert_denied(_ws_url(port, room_1, expired))
            auth_matrix["non_participant"] = await _assert_denied(_ws_url(port, room_1, outsider_token))
            auth_matrix["nonexistent_room"] = await _assert_denied(_ws_url(port, room_1 + 10_000_000, token_a))

            ws_a = await _connect(port, room_1, token_a)
            ws_b = await _connect(port, room_1, token_b)
            sync_a, seen = await _receive_event(ws_a, "planning_sync", timeout=5)
            all_events["room_1"].extend(seen)
            sync_b, seen = await _receive_event(ws_b, "planning_sync", timeout=5)
            all_events["room_1"].extend(seen)
            assert sync_a["data"]["viewer_team"] == "a"
            assert sync_b["data"]["viewer_team"] == "b"

            response = await client.post(
                f"/battle/room/{room_1}/order",
                json={
                    "hero_id": hero_a,
                    "stance": "attack",
                    "primary_action": "basic_attack",
                    "primary_target": str(hero_b),
                    "fallback_rule": "nearest_enemy",
                },
                headers=_auth(token_a),
            )
            assert response.status_code == 200, response.text
            for ws in (ws_a, ws_b):
                event, seen = await _receive_event(ws, "order_updated", timeout=5)
                all_events["room_1"].extend(seen)
                assert event["order"]["hero_id"] == hero_a
            await _assert_event_not_repeated(ws_b, "order_updated")

            assert (await client.post(f"/battle/room/{room_1}/ready", headers=_auth(token_a))).status_code == 200
            for ws in (ws_a, ws_b):
                event, seen = await _receive_event(ws, "player_ready", timeout=5)
                all_events["room_1"].extend(seen)
                assert event["user_id"] == user_a["id"]
            await _assert_event_not_repeated(ws_b, "player_ready")

            assert (await client.post(f"/battle/room/{room_1}/ready", headers=_auth(token_b))).status_code == 200
            for ws in (ws_a, ws_b):
                complete, seen = await _receive_event(ws, "battle_complete", timeout=45)
                all_events["room_1"].extend(seen)
                assert complete["room_status"] == "completed"
                assert sum(event.get("event") == "player_ready" for event in seen) == 1
                assert sum(event.get("event") == "simulation_started" for event in seen) == 1
                assert sum(event.get("event") == "battle_complete" for event in seen) == 1
            assert (await client.post(f"/battle/room/{room_1}/ready", headers=_auth(token_b))).status_code == 400
            result_before = (await client.get(f"/battle/room/{room_1}/result", headers=_auth(token_a))).json()
            result_after = (await client.get(f"/battle/room/{room_1}/result", headers=_auth(token_a))).json()
            assert result_before == result_after
            room_counts[str(room_1)] = await _room_counts(async_session, room_1)
            assert room_counts[str(room_1)] == {
                "battle_results": 1,
                "combat_v2_battles": 1,
                "replay_manifests": 1,
            }
            await ws_a.close()
            await ws_b.close()

            completed_ws = await _connect(port, room_1, token_a)
            completed_sync, seen = await _receive_event(completed_ws, "planning_sync", timeout=5)
            all_events["room_1"].extend(seen)
            assert completed_sync["data"]["room"]["status"] == "completed"
            auth_matrix["completed_participant_policy"] = "accepted_read_only_sync"
            await completed_ws.close()

            room_2 = await _create_room(client, token_a, token_b, hero_a, hero_b)
            ws_a = await _connect(port, room_2, token_a)
            ws_b = await _connect(port, room_2, token_b)
            await _receive_event(ws_a, "planning_sync", timeout=5)
            await _receive_event(ws_b, "planning_sync", timeout=5)
            await ws_a.close()
            ws_a = await _connect(port, room_2, token_a)
            reconnect_sync, seen = await _receive_event(ws_a, "planning_sync", timeout=5)
            all_events["room_2"].extend(seen)
            assert reconnect_sync["data"]["room"]["status"] == "planning"

            response = await client.post(
                f"/battle/room/{room_2}/order",
                json={
                    "hero_id": hero_b,
                    "stance": "attack",
                    "primary_action": "basic_attack",
                    "primary_target": str(hero_a),
                    "fallback_rule": "nearest_enemy",
                },
                headers=_auth(token_b),
            )
            assert response.status_code == 200, response.text
            for ws in (ws_a, ws_b):
                _, seen = await _receive_event(ws, "order_updated", timeout=5)
                all_events["room_2"].extend(seen)
            await _assert_event_not_repeated(ws_a, "order_updated")

            assert (await client.post(f"/battle/room/{room_2}/ready", headers=_auth(token_a))).status_code == 200
            await _receive_event(ws_a, "player_ready", timeout=5)
            await _receive_event(ws_b, "player_ready", timeout=5)
            await ws_a.close()
            assert (await client.post(f"/battle/room/{room_2}/ready", headers=_auth(token_b))).status_code == 200
            complete, seen = await _receive_event(ws_b, "battle_complete", timeout=45)
            all_events["room_2"].extend(seen)
            assert complete["room_status"] == "completed"
            assert sum(event.get("event") == "simulation_started" for event in seen) == 1
            room_counts[str(room_2)] = await _room_counts(async_session, room_2)
            assert room_counts[str(room_2)] == {
                "battle_results": 1,
                "combat_v2_battles": 1,
                "replay_manifests": 1,
            }
            await ws_b.close()
            assert (await client.get("/health")).json()["db"] is True
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        server_log.close()

    server_text = server_log_path.read_text(encoding="utf-8")
    server_text = re.sub(r"token=[^\s\"]+", "token=<redacted>", server_text)
    server_log_path.write_text(server_text, encoding="utf-8")
    assert "token=eyJ" not in server_text
    registry_summary = {
        "auth_matrix": auth_matrix,
        "database_counts": room_counts,
        "registered_lines": server_text.count("tactical_room_ws.registered"),
        "unregistered_lines": server_text.count("tactical_room_ws.unregistered"),
        "zero_connection_cleanup_lines": server_text.count("connections=0"),
    }
    assert registry_summary["registered_lines"] == registry_summary["unregistered_lines"]
    assert registry_summary["zero_connection_cleanup_lines"] >= 2
    events_path.write_text(json.dumps(all_events, indent=2, sort_keys=True), encoding="utf-8")
    registry_path.write_text(json.dumps(registry_summary, indent=2, sort_keys=True), encoding="utf-8")
    client_log_path.write_text(
        json.dumps(
            {
                "authentication": auth_matrix,
                "rooms": room_counts,
                "tokens_redacted": True,
                "health_remained_available": True,
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
