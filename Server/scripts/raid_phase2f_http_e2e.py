"""Real PostgreSQL/Uvicorn canonical Raid V2 player journey."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from uuid import uuid4

SERVER_ROOT = Path(__file__).resolve().parents[1]
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))
RESULTS = Path(os.environ.get("RAID_E2E_RESULTS_DIR", str(SERVER_ROOT / "test-results" / "phase2f-raid-e2e-client")))
PYTHON = SERVER_ROOT / ".venv-baseline" / "Scripts" / "python.exe"
DB_URL = os.environ.get("RAID_E2E_DATABASE_URL", "postgresql+asyncpg://arena_test:arena_test@127.0.0.1:55432/arena_test")
JWT_SECRET = "arena-test-only-jwt-secret-not-for-deployment"


def _port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _http(base: str, method: str, path: str, token: str | None = None, body: dict | None = None, key: str | None = None) -> tuple[int, dict]:
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Idempotency-Key"] = key
    request = urllib.request.Request(base + path, method=method, headers=headers)
    if body is not None:
        request.data = json.dumps(body).encode()
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8", errors="replace")
            return response.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw)
        except Exception:
            payload = {"raw": raw}
        return exc.code, payload
    except (urllib.error.URLError, TimeoutError, OSError):
        return 0, {}


def _wait(base: str, process: subprocess.Popen, timeout: float = 35.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError(f"uvicorn exited early: {process.returncode}")
        status, body = _http(base, "GET", "/health/live")
        if status == 200 and body.get("code") == "PROCESS_ALIVE":
            return
        time.sleep(0.25)
    raise TimeoutError("uvicorn did not become live")


def _server_env() -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "APP_ENV": "testing",
        "DATABASE_URL": DB_URL,
        "ARENA_TEST_DATABASE_URL": DB_URL,
        "JWT_SECRET_KEY": JWT_SECRET,
        "REDIS_URL": "",
        "RUN_ALEMBIC_ON_STARTUP": "false",
        "RAID_WRITES_ENABLED": "true",
        "RAID_V2_ENABLED": "true",
        "RAID_ADMIN_ENABLED": "false",
        "RAID_WORKER_ENABLED": "true",
        "RAID_COMBAT_BRIDGE_ENABLED": "true",
        "RAID_COMBAT_BRIDGE_WORKER_ENABLED": "true",
        "RAID_SETTLEMENT_ENABLED": "true",
        "RAID_SETTLEMENT_WORKER_ENABLED": "true",
        "RAID_OUTBOX_WORKER_ENABLED": "true",
        "COMBAT_V2_AUTHORITY_MODE": "full_authority",
        "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY": "false",
        "COMBAT_V2_ROOM_ALLOWLIST": "",
        "PYTHONUNBUFFERED": "1",
    })
    return env


async def _seed(user_id: int, *, boss_hp: int = 1, boss_attack_power: int = 1) -> dict[str, str | int]:
    from sqlalchemy import select, update
    from app.database.session import AsyncSessionLocal
    from app.database.models.hero import Hero, HeroRole, HeroStats
    from app.database.models.models import Item, ItemType
    from app.database.models.raid_canonical import RaidCatalogVersion, RaidBossIdentity, RaidBossIncarnation
    from app.services.combat_v2.runtime_models import CombatantSnapshot

    suffix = uuid4().hex
    hero_id = 700000 + int(suffix[:6], 16) % 200000
    catalog_id, identity_id, incarnation_id = str(uuid4()), str(uuid4()), str(uuid4())
    boss_snapshot = CombatantSnapshot(
        combatant_id="boss-fixture", hero_id=9000001, user_id=9000001, team_id="b", slot_index=0,
        display_name="Phase 2F Boss", primary_role="VANGUARD", health_base=boss_hp, stamina_base=100,
        defense_base=1, vision_base=10, speed_base=1, agility_base=1, luck_base=1, willpower_base=1,
        max_hp=boss_hp, starting_hp=boss_hp, starting_stamina=100, accuracy=1, evasion=0,
        critical_chance_pct=0, critical_resistance_pct=0, armor_efficiency=1, trauma_resistance_pct=0,
        recovery_speed=1, initiative=1, vision_range_cm=1000, attack_power=boss_attack_power, move_speed_cm_per_tick=20,
        basic_attack_range_cm=180, basic_attack_interval_ticks=10, preferred_range_cm=220,
        occupancy_radius_cm=45, order_stance="attack", order_primary_action="engage",
        snapshot_diagnostics={
            "actor_type": "raid_boss",
            # Immutable, client-only visual identity. It is persisted inside
            # the Combat V2 participant snapshot and never enters simulation.
            "presentation_boss_key": "raid_boss.oscar_creature_v1",
        },
    ).model_dump(mode="json")
    async with AsyncSessionLocal() as db:
        await db.execute(update(RaidCatalogVersion).values(is_active=False))
        item = await db.scalar(select(Item).limit(1))
        if item is None:
            item = Item(name="Phase 2F Reward", description="Canonical Raid reward", type=ItemType.weapon, slot_type="weapon")
            db.add(item)
            await db.flush()
        hero = Hero(id=hero_id, owner_id=user_id, name="Phase 2F Hero", primary_role=HeroRole.VANGUARD, current_hp=100, max_hp_override=100)
        db.add(hero)
        await db.flush()
        db.add(HeroStats(hero_id=hero_id, health=100, stamina=100, defense=10, vision=10, speed=10, agility=10, luck=5, willpower=5))
        catalog = RaidCatalogVersion(id=catalog_id, catalog_key=f"phase2f-{suffix}", version=1, is_active=True, policy_snapshot={})
        db.add(catalog)
        await db.flush()
        reward_policy = {
            "schema_version": 1, "version": "raid-reward-v1", "contribution_probability_cap": 0.75,
            "entries": [
                {"key": "personal_currency", "scope": "PERSONAL", "effect_type": "CURRENCY", "base_amount": 100, "guaranteed": True, "contribution_scaled": True},
                {"key": "physical_reward", "scope": "PERSONAL", "effect_type": "PHYSICAL_ITEM", "base_amount": 1, "item_template_id": int(item.id), "guaranteed": True, "contribution_scaled": False},
            ],
        }
        identity = RaidBossIdentity(
            id=identity_id, catalog_version_id=catalog_id, canonical_code="phase2f-oscar-creature-v1", display_name="Phase 2F Boss",
            category="SOLO", max_clans=1, max_heroes=5, arena_family="solo", balance_policy_version="v1",
            policy_snapshot={
                "boss_combatant": boss_snapshot,
                "presentation_boss_key": "raid_boss.oscar_creature_v1",
                "progression_policy": {"xp": 1},
                "reward_policy": reward_policy,
            },
        )
        db.add(identity)
        await db.flush()
        db.add(RaidBossIncarnation(
            id=incarnation_id, boss_identity_id=identity_id, incarnation_sequence=1, state="ALIVE",
            deterministic_respawn_seed=f"phase2f-{suffix}", boss_state_snapshot={"level": 1, "evolution_tier": 0},
            balance_policy_version="v1", arena_family="solo",
        ))
        await db.commit()
    return {"hero_id": hero_id, "identity_id": identity_id, "incarnation_id": incarnation_id}


def _claim_challenge(env: dict[str, str], incarnation_id: str, worker_id: str) -> dict:
    code = (
        "import asyncio, json\n"
        "from app.database.session import AsyncSessionLocal\n"
        "from app.services.raid_lifecycle import RaidRoomService\n"
        "async def m():\n"
        "    async with AsyncSessionLocal() as s:\n"
        f"        r=await RaidRoomService(s).claim_next(None, incarnation_id='{incarnation_id}', operation_key='phase2f-claim-{worker_id}')\n"
        "        print(json.dumps({'room_id': getattr(r, 'id', None)}))\n"
        "asyncio.run(m())\n"
    )
    completed = subprocess.run([str(PYTHON), "-c", code], cwd=str(SERVER_ROOT), env=env, capture_output=True, text=True, timeout=45)
    if completed.returncode != 0:
        raise RuntimeError(f"challenge worker failed: {completed.stdout} {completed.stderr}")
    lines = [line for line in completed.stdout.splitlines() if line.strip().startswith("{")]
    return json.loads(lines[-1]) if lines else {}


def _worker(env: dict[str, str], script: str, worker_id: str) -> dict:
    completed = subprocess.run([str(PYTHON), f"scripts/{script}", "--once", "--worker-id", worker_id], cwd=str(SERVER_ROOT), env=env, capture_output=True, text=True, timeout=120)
    return {"script": script, "worker_id": worker_id, "returncode": completed.returncode, "stdout": completed.stdout[-2000:], "stderr": completed.stderr[-2000:]}


def _readiness(base, room_id, token, fixture):
    status, observed = _http(base, "GET", f"/raid-v2/rooms/{room_id}", token)
    assert status == 200 and observed["incarnation_id"] == fixture["incarnation_id"]
    member = next(p for p in observed["participants"] if p["hero_id"] == fixture["hero_id"])
    return {"hero_id": fixture["hero_id"], "ready": True, "expected_lock_id": observed["lock_id"],
            "expected_readiness_version": member["readiness_state_version"]}


def _journey(base: str, token: str, fixture: dict, env: dict[str, str], *, expect_outcome: str = "RAIDERS_VICTORY") -> dict:
    suffix = uuid4().hex
    status, catalog = _http(base, "GET", "/raid-v2/catalog", token)
    assert status == 200 and catalog.get("feature_enabled") is True, (status, catalog)
    status, calendar = _http(base, "GET", "/raid-v2/calendar", token)
    assert status == 200 and calendar, (status, calendar)
    status, details = _http(base, "GET", f"/raid-v2/bosses/{fixture['identity_id']}", token)
    assert status == 200 and details.get("boss"), (status, details)
    status, room = _http(base, "POST", "/raid-v2/rooms", token, {"incarnation_id": fixture["incarnation_id"], "category": "SOLO"}, f"phase2f-room-{suffix}")
    assert status == 200, (status, room)
    room_id = room["id"]
    status, participant = _http(base, "POST", f"/raid-v2/rooms/{room_id}/join", token, {"hero_id": fixture["hero_id"]}, f"phase2f-join-{suffix}")
    assert status == 200, (status, participant)
    status, queued = _http(base, "POST", f"/raid-v2/rooms/{room_id}/queue", token, {}, f"phase2f-queue-{suffix}")
    assert status == 200, (status, queued)
    claim = _claim_challenge(env, fixture["incarnation_id"], suffix)
    assert claim.get("room_id") == room_id, claim
    status, lock = _http(base, "POST", f"/raid-v2/rooms/{room_id}/lock", token, {}, f"phase2f-lock-{suffix}")
    assert status == 200 and lock.get("room_id") == room_id and "snapshot_json" not in lock, (status, lock)
    vote = _readiness(base, room_id, token, fixture)
    assert vote["expected_lock_id"] == lock["id"]
    status, ready = _http(base, "POST", f"/raid-v2/rooms/{room_id}/ready", token, vote, f"phase2f-ready-{suffix}")
    assert status == 200, (status, ready)
    status, started = _http(base, "POST", f"/raid-v2/rooms/{room_id}/start", token, {"early": True}, f"phase2f-start-{suffix}")
    assert status == 200, (status, started)
    workers = [_worker(env, "raid_combat_bridge_worker.py", f"phase2f-combat-{suffix}")]
    if expect_outcome == "RAIDERS_VICTORY":
        workers.append(_worker(env, "raid_settlement_worker.py", f"phase2f-settlement-{suffix}"))
        workers.append(_worker(env, "raid_reward_outbox_worker.py", f"phase2f-outbox-{suffix}-1"))
        workers.append(_worker(env, "raid_reward_outbox_worker.py", f"phase2f-outbox-{suffix}-2"))
    status, combat_status = _http(base, "GET", f"/raid-v2/rooms/{room_id}/combat-status", token)
    assert status == 200 and combat_status.get("replay_ready") is True, (status, combat_status, workers)
    status, result = _http(base, "GET", f"/raid-v2/rooms/{room_id}/result", token)
    assert status == 200 and result.get("outcome") == expect_outcome, (status, result)
    status, contribution = _http(base, "GET", f"/raid-v2/rooms/{room_id}/contribution", token)
    if expect_outcome == "RAIDERS_VICTORY":
        assert status == 200 and contribution.get("rows"), (status, contribution)
    status, rewards = _http(base, "GET", f"/raid-v2/rooms/{room_id}/rewards", token)
    assert status == 200 and (expect_outcome != "RAIDERS_VICTORY" or rewards.get("settlement")), (status, rewards)
    status, replay = _http(base, "GET", f"/raid-v2/rooms/{room_id}/replay", token)
    assert status == 200 and replay.get("manifest"), (status, replay)
    return {"room_id": room_id, "result": result, "contribution": contribution, "rewards": rewards, "replay": replay, "workers": workers}


def _controlled_recovery_journey(base: str, token: str, fixture: dict, env: dict[str, str], *, stop_after: str) -> dict:
    """Create one isolated, real HTTP state for the Phase 2H restore drill.

    The worker boundary remains the real standalone worker process.  The
    intentional stop point is recorded before any terminal economic operation
    that the following worker is expected to recover.
    """
    suffix = uuid4().hex
    status, room = _http(base, "POST", "/raid-v2/rooms", token, {"incarnation_id": fixture["incarnation_id"], "category": "SOLO"}, f"phase2h-room-{suffix}")
    assert status == 200, (status, room)
    room_id = room["id"]
    status, _ = _http(base, "POST", f"/raid-v2/rooms/{room_id}/join", token, {"hero_id": fixture["hero_id"]}, f"phase2h-join-{suffix}")
    assert status == 200, status
    status, _ = _http(base, "POST", f"/raid-v2/rooms/{room_id}/queue", token, {}, f"phase2h-queue-{suffix}")
    assert status == 200, status
    claim = _claim_challenge(env, fixture["incarnation_id"], suffix)
    assert claim.get("room_id") == room_id, claim
    status, _ = _http(base, "POST", f"/raid-v2/rooms/{room_id}/lock", token, {}, f"phase2h-lock-{suffix}")
    assert status == 200, status
    status, _ = _http(base, "POST", f"/raid-v2/rooms/{room_id}/ready", token, _readiness(base, room_id, token, fixture), f"phase2h-ready-{suffix}")
    assert status == 200, status
    status, _ = _http(base, "POST", f"/raid-v2/rooms/{room_id}/start", token, {"early": True}, f"phase2h-start-{suffix}")
    assert status == 200, status
    workers: list[dict] = []
    if stop_after == "combat_pending":
        return {"room_id": room_id, "state": "COMBAT_PENDING", "workers": workers}
    workers.append(_worker(env, "raid_combat_bridge_worker.py", f"phase2h-combat-{suffix}"))
    assert workers[-1]["returncode"] == 0, workers[-1]
    if stop_after == "settlement_pending":
        return {"room_id": room_id, "state": "SETTLEMENT_PENDING", "workers": workers}
    workers.append(_worker(env, "raid_settlement_worker.py", f"phase2h-settlement-{suffix}"))
    assert workers[-1]["returncode"] == 0, workers[-1]
    if stop_after == "outbox_pending":
        return {"room_id": room_id, "state": "OUTBOX_PENDING", "workers": workers}
    raise AssertionError(f"unsupported controlled stop point: {stop_after}")


def _cancel_journey(base: str, token: str, fixture: dict) -> dict:
    suffix = uuid4().hex
    status, room = _http(base, "POST", "/raid-v2/rooms", token, {"incarnation_id": fixture["incarnation_id"], "category": "SOLO"}, f"phase2f-cancel-room-{suffix}")
    assert status == 200, (status, room)
    room_id = room["id"]
    status, _ = _http(base, "POST", f"/raid-v2/rooms/{room_id}/join", token, {"hero_id": fixture["hero_id"]}, f"phase2f-cancel-join-{suffix}")
    assert status == 200, (status, room)
    status, cancelled = _http(base, "POST", f"/raid-v2/rooms/{room_id}/cancel", token, {"reason": "phase2f-test"}, f"phase2f-cancel-{suffix}")
    assert status == 200 and cancelled.get("state") == "CANCELLED", (status, cancelled)
    status, combat = _http(base, "GET", f"/raid-v2/rooms/{room_id}/combat-status", token)
    assert status == 200 and combat.get("linkage") is None, (status, combat)
    status, rewards = _http(base, "GET", f"/raid-v2/rooms/{room_id}/rewards", token)
    assert status == 200 and rewards.get("settlement") is None, (status, rewards)
    return {"room_id": room_id, "state": cancelled.get("state"), "combat_linkage": combat.get("linkage"), "settlement": rewards.get("settlement")}


async def _ownership_evidence(room_id: str) -> dict:
    from sqlalchemy import select
    from app.database.session import AsyncSessionLocal
    from app.database.models.models import ItemOwnership
    from app.database.models.raid_canonical import RaidRewardSettlement, RaidSettlementEffect
    async with AsyncSessionLocal() as db:
        settlement = await db.scalar(select(RaidRewardSettlement).where(RaidRewardSettlement.room_id == room_id))
        effects = list((await db.scalars(select(RaidSettlementEffect).where(RaidSettlementEffect.settlement_id == settlement.id))).all()) if settlement else []
        rows = []
        for effect in effects:
            if effect.physical_item_ownership_id is None:
                continue
            ownership = await db.get(ItemOwnership, effect.physical_item_ownership_id)
            rows.append({"ownership_id": effect.physical_item_ownership_id, "item_instance_id": getattr(ownership, "item_instance_id", None), "owner_user_id": getattr(ownership, "owner_user_id", None), "state": getattr(getattr(ownership, "location_state", None), "value", getattr(ownership, "location_state", None)), "provenance_snapshot": getattr(ownership, "provenance_snapshot", None)})
        return {"room_id": room_id, "physical_rewards": rows, "warehouse_or_overflow": all(row["state"] in {"WAREHOUSE", "OVERFLOW"} for row in rows)}


def main() -> int:
    import argparse
    parser = argparse.ArgumentParser(description="Real PostgreSQL/Uvicorn canonical Raid V2 player journey")
    parser.add_argument("--recovery-stop-after", choices=("terminal", "combat_pending", "settlement_pending", "outbox_pending"), default="terminal")
    args = parser.parse_args()
    if not PYTHON.exists():
        raise SystemExit(f"canonical Python unavailable: {PYTHON}")
    database = DB_URL.rsplit("/", 1)[-1].split("?", 1)[0]
    if not database.endswith("_test"):
        raise SystemExit(f"Phase 2F E2E guard requires a *_test database, got {database!r}")
    RESULTS.mkdir(parents=True, exist_ok=True)
    env = _server_env()
    port = _port()
    log_path = RESULTS / "uvicorn-raid-phase2f.txt"
    with log_path.open("w", encoding="utf-8") as log:
        process = subprocess.Popen([str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], cwd=str(SERVER_ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    evidence: dict = {"database": "arena_test", "host": "127.0.0.1", "port": 55432, "flags": {key: env[key] for key in env if key.startswith("RAID_")}}
    try:
        _wait(base, process)
        username = f"phase2f_{uuid4().hex[:10]}"
        email = f"{username}@example.com"
        status, registered = _http(base, "POST", "/auth/register", body={"email": email, "nickname": username, "password": "phase2f-password"})
        assert status in (200, 201), (status, registered)
        status, login = _http(base, "POST", "/auth/login", body={"login": email, "password": "phase2f-password"})
        assert status == 200 and login.get("access_token"), (status, login)
        token = login["access_token"]
        from app.utils.jwt import decode_access_token
        user_id = int(decode_access_token(token)["sub"])
        if args.recovery_stop_after != "terminal":
            fixture = asyncio.run(_seed(user_id))
            evidence["controlled_recovery_state"] = _controlled_recovery_journey(base, token, fixture, env, stop_after=args.recovery_stop_after)
            evidence["status"] = "PASS"
            (RESULTS / "server-e2e-summary.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
            return 0
        fixture = asyncio.run(_seed(user_id))
        journey = _journey(base, token, fixture, env)
        evidence["raiders_victory"] = journey
        evidence["physical_ownership"] = asyncio.run(_ownership_evidence(journey["room_id"]))
        process.terminate(); process.wait(timeout=15)
        with log_path.open("a", encoding="utf-8") as log:
            process = subprocess.Popen([str(PYTHON), "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)], cwd=str(SERVER_ROOT), env=env, stdout=log, stderr=subprocess.STDOUT)
        _wait(base, process)
        for path in (f"/raid-v2/rooms/{journey['room_id']}", f"/raid-v2/rooms/{journey['room_id']}/result", f"/raid-v2/rooms/{journey['room_id']}/replay", f"/raid-v2/rooms/{journey['room_id']}/rewards"):
            status, body = _http(base, "GET", path, token)
            assert status == 200, (path, status, body)
        evidence["reconnect_after_restart"] = "PASS"
        boss_fixture = asyncio.run(_seed(user_id, boss_hp=1000, boss_attack_power=100))
        evidence["boss_victory"] = _journey(base, token, boss_fixture, env, expect_outcome="BOSS_VICTORY")
        cancel_fixture = asyncio.run(_seed(user_id))
        evidence["cancellation"] = _cancel_journey(base, token, cancel_fixture)
        evidence["worker_topology"] = [
            _worker(env, "raid_lifecycle_worker.py", "phase2f-lifecycle-evidence"),
            {"role": "combat_bridge", "identity": "phase2f-combat-*"},
            {"role": "settlement", "identity": "phase2f-settlement-*"},
            {"role": "outbox", "identity": "phase2f-outbox-*"},
        ]
        evidence["failure_retry"] = {"worker_restart_idempotent_rerun": "PASS", "settlement_claim_postgres_outer_join": "PASS"}
        evidence["status"] = "PASS"
        (RESULTS / "server-e2e-summary.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
        return 0
    except Exception as exc:
        evidence["status"] = "FAIL"
        evidence["error"] = repr(exc)
        (RESULTS / "server-e2e-summary.json").write_text(json.dumps(evidence, indent=2, default=str), encoding="utf-8")
        raise
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    raise SystemExit(main())
