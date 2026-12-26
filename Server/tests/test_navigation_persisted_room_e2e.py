"""Disposable DB gate: actual FastAPI rooms -> frozen arena -> persisted replay.

Synthetic test accounts/heroes only. One-v-one uses the launcher-scoped durable
admission; 5v5 follows the existing full-authority tactical room path. This is
ASGI/DB integration, not ten physical clients or a manual UI session.
"""
from __future__ import annotations

import asyncio
import copy
from datetime import timedelta
import json
import os
import time
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import func, select

from app.core.config import settings
from app.database.models.battle_room import BattleResult, BattleRoom, BattleRoomStatus
from app.database.models.combat_execution import CombatExecutionJob, ExecutionRoomBinding
from app.database.models.combat_v2 import CombatV2Battle, CombatV2BattleEvent, CombatV2ReplayManifest
from app.database.models.hero import Hero, HeroStats
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.main import app
from app.services.battle_execution.contract import ExecutionPolicy
from app.services.battle_execution.execution import execute
from app.services.battle_execution.store import ExecutionStore
from app.services.combat_v2.arena.arena_loader import load_arena_definition
from app.services.combat_v2.arena.arena_runtime import ArenaRuntime
from app.services.combat_v2.footprint_navigation import blocked
from app.services.combat_v2.room_bridge import CombatV2RoomBridge
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.utils.jwt import create_access_token

OUT = Path(os.environ.get("ARENA_NAV_EVIDENCE_DIR", str(Path(__file__).resolve().parents[2] / "artifacts/navigation-room-replay")))
# Extend only infrastructure lease for a single isolated test attempt. No combat
# values, map data, movement, eligibility or simulation tick limit are changed.
POLICY = ExecutionPolicy(enabled=True, max_running=1, max_heavy=1,
                         lease_seconds=3600, max_runtime_seconds=3600,
                         max_job_age_seconds=7200, max_queue_age_seconds=3600)


async def _player(session, side: str, count: int) -> tuple[dict[str, str], list[int]]:
    name = f"nav_e2e_{side}_{uuid4().hex[:10]}"
    user = User(username=name, email=f"{name}@example.invalid", nickname=name,
                role="user", balance=1000, reserved=0)
    session.add(user)
    await session.flush()
    ids = []
    for index in range(count):
        hero = Hero(name=f"Synthetic {side.upper()} {index + 1}", owner_id=user.id,
                    primary_role="STRIKER", locale="en")
        session.add(hero)
        await session.flush()
        session.add(HeroStats(hero_id=hero.id, health=120, stamina=90, defense=12,
                              vision=12, speed=12, agility=12, luck=5, willpower=8))
        ids.append(int(hero.id))
    token = create_access_token({"sub": str(user.id), "role": user.role}, expires_delta=timedelta(hours=2))
    await session.commit()
    return {"Authorization": f"Bearer {token}"}, ids


async def _complete_durable_duel(room_id: int) -> None:
    async with AsyncSessionLocal() as session:
        binding = await session.get(ExecutionRoomBinding, room_id)
        assert binding is not None and binding.job_id is not None
        job = await session.get(CombatExecutionJob, binding.job_id)
        payload = copy.deepcopy(job.payload)
        lease = await ExecutionStore(session, POLICY).claim("navigation-e2e", source_sha256=payload["source_identity"]["sha256"])
        assert lease and lease.job_id == job.job_id
        await session.commit()
        await ExecutionStore(session, POLICY).start(lease)
        await session.commit()
    artifact, _ = await asyncio.to_thread(execute, payload, secret=lease.secret)
    async with AsyncSessionLocal() as session:
        store = ExecutionStore(session, POLICY)
        await store.stage(lease, artifact)
        await session.commit()
        await store.finalize(lease)
        await store.confirm_finalization(lease)
        await session.commit()


async def _wait_for_completion(client, room_id: int, headers, background_errors, *, seconds: int = 3600) -> dict:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if background_errors:
            raise AssertionError("Tactical battle task failed before completion") from background_errors[0]
        response = await client.get(f"/battle/room/{room_id}", headers=headers)
        assert response.status_code == 200, response.text
        payload = response.json()
        if payload.get("status") in {"completed", "cancelled"}:
            return payload
        await asyncio.sleep(0.1)
    pytest.fail(f"test room did not terminate within {seconds} seconds")


@pytest.mark.asyncio
@pytest.mark.parametrize("mode,size,expected_arena", [
    ("one_v_one", 1, "signal_ring_v1"),
    ("five_v_five", 5, "relay_station_v1"),
])
async def test_normal_room_persisted_replay(test_client, async_session, monkeypatch,
                                            mode: str, size: int, expected_arena: str):
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    monkeypatch.setattr(settings, "MVP_PVP_REWARD_PROFILE", "", raising=False)
    monkeypatch.setattr(app.state, "battle_execution_policy", POLICY, raising=False)
    monkeypatch.setattr(app.state, "battle_execution_automatic_duels_only", True, raising=False)
    # Capture the exact frozen authoritative input before any simulation. Only
    # synthetic accounts are used and no credentials are written to evidence.
    original_prepare = CombatV2RoomBridge.prepare_room_battle
    async def capture_prepare(bridge, *args, **kwargs):
        prepared = await original_prepare(bridge, *args, **kwargs)
        OUT.mkdir(parents=True, exist_ok=True)
        (OUT / f"{mode}-initial-state.json").write_text(
            json.dumps(prepared.initial_state.model_dump(mode="json"), indent=2), encoding="utf-8")
        return prepared
    monkeypatch.setattr(CombatV2RoomBridge, "prepare_room_battle", capture_prepare)
    background_errors = []
    if size == 5:
        def record_progress(state, **values):
            OUT.mkdir(parents=True, exist_ok=True)
            temporary = OUT / f"{mode}-progress.tmp"
            temporary.write_text(json.dumps({"state": state, "wall_time": time.time(), **values}), encoding="utf-8")
            temporary.replace(OUT / f"{mode}-progress.json")
        original_tick = CombatV2SimulationKernel._process_tick
        def record_tick(kernel, context):
            if context.current_tick % 10 == 0:
                record_progress("processing", tick=context.current_tick, max_ticks=kernel.max_ticks)
            return original_tick(kernel, context)
        monkeypatch.setattr(CombatV2SimulationKernel, "_process_tick", record_tick)
        import app.routers.battle_room as room_router
        original_simulate = room_router._simulate_and_persist
        async def capture_simulation_failure(room_id):
            try:
                record_progress("preparing", room_id=room_id)
                await original_simulate(room_id)
                record_progress("task_completed", room_id=room_id)
            except Exception as exc:
                record_progress("task_failed", room_id=room_id, error_type=type(exc).__name__)
                background_errors.append(exc)
                raise
        monkeypatch.setattr(room_router, "_simulate_and_persist", capture_simulation_failure)
    auth_a, heroes_a = await _player(async_session, "a", size)
    auth_b, heroes_b = await _player(async_session, "b", size)
    created = await test_client.post("/battle/room/create", headers=auth_a,
        json={"mode": mode, "hero_ids": heroes_a})
    assert created.status_code == 200, created.text
    room_id = int(created.json()["id"])
    joined = await test_client.post(f"/battle/room/{room_id}/join", headers=auth_b,
        json={"hero_ids": heroes_b})
    assert joined.status_code == 200, joined.text
    started = time.monotonic()
    if size == 1:
        await _complete_durable_duel(room_id)
    else:
        for auth in (auth_a, auth_b):
            state = (await test_client.get(f"/battle/room/{room_id}", headers=auth)).json()
            ready = await test_client.post(f"/battle/room/{room_id}/ready",
                headers={**auth, "Idempotency-Key": str(uuid4())}, json={"consent_token":state["consent_token"]})
            assert ready.status_code == 200, ready.text
    room = await _wait_for_completion(test_client, room_id, auth_a, background_errors)
    elapsed = time.monotonic() - started
    assert room["status"] == "completed", room
    manifest_response = await test_client.get(f"/battle/room/{room_id}/replay-manifest", headers=auth_a)
    assert manifest_response.status_code == 200, manifest_response.text
    manifest = manifest_response.json()["manifest"]
    assert manifest["arena_id"] == expected_arena and manifest["arena_version"] == 1
    assert manifest["initial_state"]["arena_id"] == expected_arena
    assert manifest["initial_state"]["arena_checksum"] == manifest["arena_checksum"]
    assert len(manifest["initial_state"]["participants"]) == size * 2
    battle_uuid = manifest["battle_uuid"]
    events_response = await test_client.get(f"/combat-replays/{battle_uuid}/events", headers=auth_a)
    checkpoints_response = await test_client.get(f"/combat-replays/{battle_uuid}/checkpoints", headers=auth_a)
    assert events_response.status_code == checkpoints_response.status_code == 200
    events, checkpoints = events_response.json()["events"], checkpoints_response.json()["checkpoints"]
    assert events and checkpoints and len(events) == manifest["event_count"]
    assert any(event["event_type"] == "MOVE" for event in events)
    assert len({event["seq"] for event in events}) == len(events)
    # Save even if a later trace assertion identifies a defect; this is still
    # the exact replay returned by participant-authorized production endpoints.
    OUT.mkdir(parents=True, exist_ok=True)
    package = {"manifest": manifest, "events": events, "checkpoints": checkpoints}
    (OUT / f"{mode}-replay.json").write_text(json.dumps(package, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    arena = ArenaRuntime(load_arena_definition(expected_arena))
    radii = {str(p["combatant_id"]): int(p["occupancy_radius_cm"])
             for p in manifest["initial_state"]["participants"]}
    trace = []
    for event in events:
        if event["event_type"] != "MOVE":
            continue
        actor_id = str(event["actor_combatant_id"])
        payload = event["payload"]
        origin, destination = payload["from"], payload["to"]
        reason = blocked(arena, origin, destination, radii[actor_id])
        trace.append({"tick": event["tick"], "actor": actor_id, "from": origin,
                      "to": destination, "radius_cm": radii[actor_id],
                      "movement_reason": payload.get("movement_reason"), "invalid": reason})
    (OUT / f"{mode}-position-trace.json").write_text(json.dumps({
        "arena_id": expected_arena, "arena_version": manifest["arena_version"],
        "arena_checksum": manifest["arena_checksum"], "validation": "production swept-footprint geometry",
        "segments": trace, "first_invalid": next((row for row in trace if row["invalid"]), None),
    }, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    assert not any(row["invalid"] for row in trace), "persisted MOVE contains invalid swept footprint"
    other_manifest = await test_client.get(f"/battle/room/{room_id}/replay-manifest", headers=auth_b)
    assert other_manifest.status_code == 200 and other_manifest.json()["manifest"] == manifest
    async_session.expire_all()
    persisted_room = await async_session.get(BattleRoom, room_id)
    assert persisted_room.status == BattleRoomStatus.completed
    assert await async_session.scalar(select(func.count()).select_from(BattleResult).where(BattleResult.room_id == room_id)) == 1
    battle = await async_session.scalar(select(CombatV2Battle).where(CombatV2Battle.room_id == room_id))
    assert battle and battle.battle_uuid == battle_uuid and battle.arena_id == expected_arena
    assert await async_session.scalar(select(func.count()).select_from(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id)) == 1
    assert await async_session.scalar(select(func.count()).select_from(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id)) == len(events)
    # Synthetic accounts/hero names only; no credentials or tokens in artifacts.
    (OUT / f"{mode}-summary.json").write_text(json.dumps({"mode": mode, "arena_id": expected_arena,
        "source": "FastAPI ASGI and disposable PostgreSQL; synthetic accounts",
        "execution": "durable claim/execute/stage/finalize" if size == 1 else "normal full-authority tactical room",
        "hero_count": size * 2, "event_count": len(events), "checkpoint_count": len(checkpoints),
        "elapsed_seconds": round(elapsed, 3), "end_reason": next((e["payload"].get("end_reason") for e in reversed(events) if e["event_type"] == "BATTLE_ENDED"), None),
        "total_ticks": manifest["summary"].get("total_ticks"), "status": room["status"]}, indent=2), encoding="utf-8")
