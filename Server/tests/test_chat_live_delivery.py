"""Opt-in real Redis/WebSocket tests; never use or flush production Redis keys."""
import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
from uuid import uuid4

import httpx
import pytest
from redis.asyncio import Redis
import uvicorn
from websockets.asyncio.client import connect

from app.database.models.chat_contact import ContactPermission
from app.database.models.user import User
from app.main import app
from app.utils.jwt import create_access_token


@pytest.fixture
async def live_chat(monkeypatch, tmp_path, async_session):
    from app.core import redis_pubsub
    binary = os.environ.get("ARENA_CHAT_REDIS_BINARY")
    url = os.environ.get("ARENA_CHAT_REDIS_URL")
    if not binary and not url:
        pytest.skip("Set ARENA_CHAT_REDIS_URL or ARENA_CHAT_REDIS_BINARY for real transport tests")
    process = None
    redis_log = None
    server_task = None
    redis_client = None
    server = None
    listener = socket.socket()
    try:
        if not url:
            with socket.socket() as port_socket:
                port_socket.bind(("127.0.0.1", 0))
                port = port_socket.getsockname()[1]
            config = tmp_path / "redis.conf"
            config.write_text(f'bind 127.0.0.1\nport {port}\nsave ""\nappendonly no\n', encoding="ascii")
            redis_log = (tmp_path / "redis.log").open("w", encoding="utf-8")
            process = subprocess.Popen([binary, str(config)], cwd=tmp_path, stdout=redis_log,
                                       stderr=subprocess.STDOUT,
                                       creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            url = f"redis://127.0.0.1:{port}/0"
        redis_client = Redis.from_url(url, decode_responses=True, protocol=2, socket_connect_timeout=1)
        for _ in range(40):
            try:
                if await asyncio.wait_for(redis_client.ping(), timeout=1):
                    break
            except Exception as exc:
                if process and process.poll() is not None:
                    raise RuntimeError("Test Redis exited; inspect redis.log") from exc
                await asyncio.sleep(0.1)
        else:
            pytest.fail("Real Redis did not become ready")
        namespace = "arena-chat-test:" + uuid4().hex + ":"
        original_name = redis_pubsub.get_channel_name
        monkeypatch.setattr(redis_pubsub, "get_channel_name", lambda channel, user_id=None: namespace + original_name(channel, user_id))
        monkeypatch.setattr(redis_pubsub, "redis_pubsub", redis_client)
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, lifespan="off", log_level="info", log_config=None, ws="websockets-sansio"))
        server_task = asyncio.create_task(server.serve(sockets=[listener]))
        for _ in range(100):
            if server.started:
                break
            if server_task.done():
                await server_task
            await asyncio.sleep(0.02)
        assert server.started
        users = [User(username="live_" + uuid4().hex, nickname="Live " + uuid4().hex[:8],
                      email=uuid4().hex + "@example.com", hashed_password="hashed-chat-test-pass") for _ in range(3)]
        async_session.add_all(users)
        await async_session.flush()
        # Delivery between accepted contacts; asking for consent has its own tests.
        async_session.add(ContactPermission(low_id=users[0].id, high_id=users[1].id))
        await async_session.commit()
        yield {"base": f"http://127.0.0.1:{port}", "ws": f"ws://127.0.0.1:{port}",
               "port": port, "users": users, "redis": redis_client, "namespace": namespace}
        assert await redis_client.pubsub_numsub(namespace + "chat:private:" + str(users[1].id)) == [(namespace + "chat:private:" + str(users[1].id), 0)]
    finally:
        if server is not None:
            server.should_exit = True
        if server_task is not None:
            await asyncio.wait_for(server_task, timeout=15)
        listener.close()
        if redis_client is not None:
            await redis_client.aclose()
        if process is not None:
            process.terminate()
            process.wait(timeout=10)
        if redis_log is not None:
            redis_log.close()


def token(user):
    return create_access_token({"sub": str(user.id), "role": user.role})


async def receive_private(ws):
    for _ in range(20):
        event = json.loads(await asyncio.wait_for(ws.recv(), timeout=5))
        if event.get("type") == "private":
            return event
    pytest.fail("Private payload not received")


async def test_real_redis_offline_reconnect_and_multiple_sessions(live_chat):
    a, b, c = live_chat["users"]
    ws_base = live_chat["ws"]
    async with httpx.AsyncClient(base_url=live_chat["base"]) as http:
        async with connect(f"{ws_base}/ws/private?token={token(a)}") as sender:
            await sender.send(json.dumps({"to": b.id, "text": "offline first"}))
            first = await receive_private(sender)
            assert first["status"] == "stored"
            inbox = (await http.get("/chat/inbox", headers={"Authorization": "Bearer " + token(b)})).json()
            assert inbox["unread_count"] == 1
            receiver1 = await connect(f"{ws_base}/ws/private?token={token(b)}")
            try:
                first_delivery = await receive_private(receiver1)
                assert first_delivery["id"] == first["id"] and first_delivery["offline"]
                async with connect(f"{ws_base}/ws/private?token={token(b)}") as receiver2:
                    assert (await receive_private(receiver2))["delivery_id"] == first["delivery_id"]
                    await receiver1.close()
                    await sender.send(json.dumps({"to": b.id, "text": "second session stays online"}))
                    second = await receive_private(sender)
                    delivered = await receive_private(receiver2)
                    assert delivered["id"] == second["id"] and not delivered["offline"]
            finally:
                await receiver1.close()
            await sender.send(json.dumps({"to": b.id, "text": "offline again"}))
            third = await receive_private(sender)
            async with connect(f"{ws_base}/ws/private?token={token(b)}") as reconnect:
                replayed = [await receive_private(reconnect) for _ in range(3)]
                assert [item["id"] for item in replayed] == [first["id"], second["id"], third["id"]]
                read = {"sender_id": a.id, "through_delivery_id": second["delivery_id"]}
                assert (await http.post("/chat/private-read", json=read, headers={"Authorization": "Bearer " + token(c)})).json()["read_count"] == 0
                assert (await http.post("/chat/private-read", json=read, headers={"Authorization": "Bearer " + token(b)})).json()["read_count"] == 2
                notice = json.loads(await asyncio.wait_for(reconnect.recv(), 5))
                assert notice["type"] == "private_read"
            async with connect(f"{ws_base}/ws/private?token={token(b)}") as after_read:
                remaining = await receive_private(after_read)
                assert remaining["id"] == third["id"]
                await http.post("/chat/private-read", json={"sender_id": a.id, "through_delivery_id": third["delivery_id"]}, headers={"Authorization": "Bearer " + token(b)})
            assert (await http.get("/chat/inbox", headers={"Authorization": "Bearer " + token(b)})).json()["unread_count"] == 0
            history = (await http.get(f"/chat/private-history?user_id={a.id}&other_id={b.id}", headers={"Authorization": "Bearer " + token(b)})).json()
            assert {row["id"] for row in history} == {first["id"], second["id"], third["id"]}
            print("[RealRedisChat] offline=ok reconnect=ok multi_session=ok recipient_read=ok history_retained=3")
    await asyncio.sleep(0.1)


async def test_two_godot_clients_login_and_deliver_private_chat(live_chat, tmp_path):
    repo = Path(__file__).resolve().parents[2]
    godot = Path(os.environ.get("ARENA_CHAT_GODOT_BINARY", repo / ".codex-tools/godot-4.5-stable/Godot_v4.5-stable_win64_console.exe"))
    if not godot.is_file():
        pytest.skip("Godot executable unavailable")
    artifacts = repo / "artifacts/chat_delivery"
    artifacts.mkdir(parents=True, exist_ok=True)
    a, b, _ = live_chat["users"]
    processes = []
    streams = []

    def launch(mode, user, peer):
        config = tmp_path / f"{mode}.json"
        config.write_text(json.dumps({"mode": mode, "email": user.email, "password": "chat-test-pass",
                                      "peer_id": peer.id, "port": live_chat["port"], "shared_dir": str(tmp_path)}), encoding="utf-8")
        profile = tmp_path / f"{mode}-profile"  # Never the player's real settings folder.
        profile.mkdir()
        env = {**os.environ, "ARENA_GODOT_CHAT_CONFIG": str(config),
               "APPDATA": str(profile), "LOCALAPPDATA": str(profile)}
        log_path = artifacts / f"godot-{mode}.log"
        log = log_path.open("w", encoding="utf-8")
        streams.append(log)
        process = subprocess.Popen([str(godot), "--headless", "--path", str(repo / "client"),
                                    "--scene", "res://tests/e2e/test_chat_delivery.tscn"],
                                   env=env, stdout=log, stderr=subprocess.STDOUT,
                                   creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        processes.append(process)
        return process, log_path

    try:
        sender, sender_log = launch("sender", a, b)
        for _ in range(400):
            if (tmp_path / "sender-first.json").exists():
                break
            assert sender.poll() is None, sender_log.read_text(encoding="utf-8")
            await asyncio.sleep(0.05)
        assert (tmp_path / "sender-first.json").exists(), sender_log.read_text(encoding="utf-8")
        receiver, receiver_log = launch("receiver", b, a)
        for _ in range(1200):
            if sender.poll() is not None and receiver.poll() is not None:
                break
            await asyncio.sleep(0.05)
        for mode, process, path in [("sender", sender, sender_log), ("receiver", receiver, receiver_log)]:
            output = path.read_text(encoding="utf-8")
            assert process.poll() == 0, output
            assert f"[ChatDeliveryE2E] mode={mode}" in output and "passed" in output, output
            assert "SCRIPT ERROR" not in output and "ObjectDB instances leaked" not in output, output
        assert (tmp_path / "receiver-done.json").exists()
        print("[TwoGodotChat] login=ok offline=ok live=ok reconnect=ok unread=ok duplicates=0 exits=0,0")
    finally:
        for process in processes:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=10)
        for stream in streams:
            stream.close()
    await asyncio.sleep(0.1)
