"""Real PostgreSQL/API tactical-room -> Combat V2 -> replay integration."""
from __future__ import annotations

import asyncio
import json
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select

from app.core.config import settings
from app.database.models.battle_room import BattleResult, BattleRoom, BattleRoomStatus, HeroOrder
from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleCheckpoint,
    CombatV2BattleEvent,
    CombatV2BattleParticipant,
    CombatV2ReplayManifest,
)
from app.database.models.hero import Hero, HeroStats
from app.database.models.user import User
from app.services.combat_v2.authority_mode import CombatV2AuthorityMode, resolve_combat_v2_room_mode
from app.services.combat_v2.snapshot_builder import _directive_for_deterministic_checksum
from app.utils.jwt import create_access_token


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_directive_audit_timestamps_do_not_change_combat_seed_material():
    first = {"opening_mode": "focus_fire", "meta": {"updated_by_user_id": 7, "updated_at": "t1"}}
    second = {"opening_mode": "focus_fire", "meta": {"updated_by_user_id": 7, "updated_at": "t2"}}
    assert _directive_for_deterministic_checksum(first) == _directive_for_deterministic_checksum(second)
    assert first["meta"]["updated_at"] == "t1"  # persisted audit payload is not mutated


async def _register_and_login(client: AsyncClient, label: str) -> tuple[dict, str]:
    suffix = uuid4().hex[:10]
    password = "Arena-E2E-Password-42!"
    username = f"e2e_{label}_{suffix}"
    email = f"{username}@example.com"
    registered = await client.post(
        "/auth/register",
        json={"email": email, "nickname": username, "password": password},
    )
    assert registered.status_code == 200, registered.text
    logged_in = await client.post("/auth/login", json={"login": email, "password": password})
    assert logged_in.status_code == 200, logged_in.text
    token = logged_in.json()["access_token"]
    me = await client.get("/auth/me", headers=_auth(token))
    assert me.status_code == 200, me.text
    assert me.json()["email"] == email
    return me.json(), token


async def _persist_valid_hero(session, owner_id: int, label: str) -> int:
    hero = Hero(name=label, owner_id=owner_id, primary_role="STRIKER", locale="en")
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


async def _poll_completed(client: AsyncClient, room_id: int, token: str, timeout: float = 30.0) -> dict:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    last: dict = {}
    while loop.time() < deadline:
        response = await client.get(f"/battle/room/{room_id}", headers=_auth(token))
        assert response.status_code == 200, response.text
        last = response.json()
        if last.get("status") == "completed":
            return last
        await asyncio.sleep(0.05)
    pytest.fail(f"room {room_id} did not complete within {timeout}s; last={last}")


@pytest.mark.asyncio
async def test_real_tactical_room_combat_v2_replay_e2e(
    test_client: AsyncClient,
    async_session,
):
    assert settings.APP_ENV == "testing"
    assert settings.COMBAT_V2_AUTHORITY_MODE == "full_authority"

    user_a, token_a = await _register_and_login(test_client, "a")
    user_b, token_b = await _register_and_login(test_client, "b")
    assert token_a != token_b

    outsider = User(
        username=f"e2e_out_{uuid4().hex[:10]}",
        email=f"e2e_out_{uuid4().hex[:10]}@example.com",
        nickname=f"e2e_out_{uuid4().hex[:10]}",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add(outsider)
    await async_session.commit()
    outsider_id = int(outsider.id)
    outsider_token = create_access_token({"sub": str(outsider_id), "role": outsider.role})

    hero_a_id = await _persist_valid_hero(async_session, int(user_a["id"]), "Phase1 Alpha")
    hero_b_id = await _persist_valid_hero(async_session, int(user_b["id"]), "Phase1 Beta")

    created = await test_client.post(
        "/battle/room/create",
        json={"mode": "one_v_one", "hero_ids": [hero_a_id]},
        headers=_auth(token_a),
    )
    assert created.status_code == 200, created.text
    room_id = int(created.json()["id"])
    assert resolve_combat_v2_room_mode(room_id) is CombatV2AuthorityMode.FULL_AUTHORITY

    joined = await test_client.post(
        f"/battle/room/{room_id}/join",
        json={"hero_ids": [hero_b_id]},
        headers=_auth(token_b),
    )
    assert joined.status_code == 200, joined.text
    assert joined.json()["status"] == "planning"
    assert (await test_client.get(f"/battle/room/{room_id}", headers=_auth(token_a))).status_code == 200
    assert (await test_client.get(f"/battle/room/{room_id}", headers=_auth(token_b))).status_code == 200
    # The lobby room snapshot is public by contract; planning data is participant-only.
    assert (await test_client.get(f"/battle/room/{room_id}", headers=_auth(outsider_token))).status_code == 200
    assert (await test_client.get(f"/battle/room/{room_id}/planning", headers=_auth(outsider_token))).status_code == 403

    # Ownership and room-size invariants are enforced through the public roster API.
    foreign = await test_client.post(
        f"/battle/room/{room_id}/heroes", json={"hero_ids": [hero_b_id]}, headers=_auth(token_a)
    )
    assert foreign.status_code == 400
    oversized = await test_client.post(
        f"/battle/room/{room_id}/heroes",
        json={"hero_ids": [hero_a_id, hero_a_id]},
        headers=_auth(token_a),
    )
    assert oversized.status_code == 400

    for token, hero_id, target_id in (
        (token_a, hero_a_id, hero_b_id),
        (token_b, hero_b_id, hero_a_id),
    ):
        directive = await test_client.post(
            f"/battle/room/{room_id}/directive",
            json={"opening_mode": "focus_fire", "priority_target": str(target_id)},
            headers=_auth(token),
        )
        assert directive.status_code == 200, directive.text
        order = await test_client.post(
            f"/battle/room/{room_id}/order",
            json={
                "hero_id": hero_id,
                "stance": "attack",
                "primary_action": "basic_attack",
                "primary_target": str(target_id),
                "fallback_rule": "nearest_enemy",
            },
            headers=_auth(token),
        )
        assert order.status_code == 200, order.text
        assert order.json()["stance"] == "attack"

    planning = await test_client.get(f"/battle/room/{room_id}/planning", headers=_auth(token_a))
    assert planning.status_code == 200
    assert len(planning.json()["orders"]) == 2

    ready_a = await test_client.post(f"/battle/room/{room_id}/ready", headers=_auth(token_a))
    assert ready_a.status_code == 200
    room_after_a = await test_client.get(f"/battle/room/{room_id}", headers=_auth(token_a))
    assert room_after_a.json()["status"] == "planning"
    ready_b = await test_client.post(f"/battle/room/{room_id}/ready", headers=_auth(token_b))
    assert ready_b.status_code == 200
    completed_room = await _poll_completed(test_client, room_id, token_a)
    assert completed_room["status"] == "completed"

    # Repeated ready cannot create another simulation after the terminal transition.
    repeated_ready = await test_client.post(f"/battle/room/{room_id}/ready", headers=_auth(token_b))
    assert repeated_ready.status_code == 400

    result_a = await test_client.get(f"/battle/room/{room_id}/result", headers=_auth(token_a))
    result_b = await test_client.get(f"/battle/room/{room_id}/result", headers=_auth(token_b))
    assert result_a.status_code == result_b.status_code == 200
    result_a_payload, result_b_payload = result_a.json(), result_b.json()
    for key in ("room_id", "winner_team", "battle_log", "rewards", "tactical_recap"):
        assert result_a_payload[key] == result_b_payload[key]
    assert result_a_payload["viewer_team"] == "a"
    assert result_b_payload["viewer_team"] == "b"
    assert (await test_client.get(f"/battle/room/{room_id}/result", headers=_auth(outsider_token))).status_code == 403

    manifest_a = await test_client.get(f"/battle/room/{room_id}/replay-manifest", headers=_auth(token_a))
    manifest_b = await test_client.get(f"/battle/room/{room_id}/replay-manifest", headers=_auth(token_b))
    assert manifest_a.status_code == manifest_b.status_code == 200
    assert manifest_a.json() == manifest_b.json()
    manifest_payload = manifest_a.json()
    battle_uuid = manifest_payload["battle_uuid"]
    manifest = manifest_payload["manifest"]
    assert manifest["sim_version"].startswith("combat_v2")
    assert manifest["arena_id"]
    assert manifest.get("arena_checksum")
    assert manifest["summary"]["status"] == "completed"

    events_a = await test_client.get(f"/combat-replays/{battle_uuid}/events", headers=_auth(token_a))
    events_b = await test_client.get(f"/combat-replays/{battle_uuid}/events", headers=_auth(token_b))
    checkpoints_a = await test_client.get(f"/combat-replays/{battle_uuid}/checkpoints", headers=_auth(token_a))
    checkpoints_b = await test_client.get(f"/combat-replays/{battle_uuid}/checkpoints", headers=_auth(token_b))
    assert events_a.status_code == events_b.status_code == 200
    assert checkpoints_a.status_code == checkpoints_b.status_code == 200
    assert events_a.json() == events_b.json()
    assert checkpoints_a.json() == checkpoints_b.json()
    events = events_a.json()["events"]
    checkpoints = checkpoints_a.json()["checkpoints"]
    assert events and checkpoints
    seqs = [int(event["seq"]) for event in events]
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs))
    assert [int(event["tick"]) for event in events] == sorted(int(event["tick"]) for event in events)
    assert int(manifest["event_count"]) == len(events)
    assert len(manifest["checkpoint_ticks"]) == len(checkpoints)

    for path in (
        f"/battle/room/{room_id}/replay-manifest",
        f"/combat-replays/{battle_uuid}/events",
        f"/combat-replays/{battle_uuid}/checkpoints",
    ):
        assert (await test_client.get(path, headers=_auth(outsider_token))).status_code == 403
    assert (await test_client.get("/combat-replays/not-a-real-uuid/events", headers=_auth(token_a))).status_code == 404

    async_session.expire_all()
    room = await async_session.get(BattleRoom, room_id)
    assert room is not None and room.status == BattleRoomStatus.completed
    battles = list((await async_session.execute(select(CombatV2Battle).where(CombatV2Battle.room_id == room_id))).scalars())
    assert len(battles) == 1
    battle = battles[0]
    assert battle.battle_uuid == battle_uuid and battle.status == "completed"
    assert battle.seed_fingerprint and battle.snapshot_checksum and battle.winner_team
    assert (await async_session.scalar(select(func.count()).select_from(BattleResult).where(BattleResult.room_id == room_id))) == 1
    assert (await async_session.scalar(select(func.count()).select_from(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id))) == 1
    assert (await async_session.scalar(select(func.count()).select_from(CombatV2BattleParticipant).where(CombatV2BattleParticipant.battle_id == battle.id))) == 2
    assert (await async_session.scalar(select(func.count()).select_from(CombatV2BattleEvent).where(CombatV2BattleEvent.battle_id == battle.id))) == len(events)
    assert (await async_session.scalar(select(func.count()).select_from(CombatV2BattleCheckpoint).where(CombatV2BattleCheckpoint.battle_id == battle.id))) == len(checkpoints)
    # Terminal cleanup removes transient planning orders after they were snapshotted.
    assert (await async_session.scalar(select(func.count()).select_from(HeroOrder).where(HeroOrder.room_id == room_id))) == 0

    artifacts = Path(__file__).resolve().parents[1] / "test-results" / "phase1-e2e"
    artifacts.mkdir(parents=True, exist_ok=True)
    payloads = {
        "room.json": completed_room,
        "result.json": result_a_payload,
        "replay-manifest.json": manifest_payload,
        "replay-events.json": events_a.json(),
        "replay-checkpoints.json": checkpoints_a.json(),
        "replay-package.json": {
            "manifest": manifest,
            "events": events,
            "checkpoints": checkpoints,
        },
        "database-invariants.json": {
            "room_id": room_id,
            "battle_uuid": battle_uuid,
            "user_ids": [int(user_a["id"]), int(user_b["id"]), outsider_id],
            "hero_ids": [hero_a_id, hero_b_id],
            "winner_team": battle.winner_team,
            "seed_fingerprint": battle.seed_fingerprint,
            "snapshot_checksum": battle.snapshot_checksum,
            "event_count": len(events),
            "checkpoint_count": len(checkpoints),
            "battle_count": 1,
            "result_count": 1,
            "manifest_count": 1,
        },
        "deterministic-retrieval.json": {
            "participant_event_payloads_identical": events_a.json() == events_b.json(),
            "participant_checkpoint_payloads_identical": checkpoints_a.json() == checkpoints_b.json(),
            "participant_manifest_payloads_identical": manifest_a.json() == manifest_b.json(),
            "event_sequence_strict_and_unique": seqs == sorted(seqs) and len(seqs) == len(set(seqs)),
        },
    }
    for filename, payload in payloads.items():
        (artifacts / filename).write_text(
            json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8"
        )
