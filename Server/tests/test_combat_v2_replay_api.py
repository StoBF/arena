"""Replay manifest/event/checkpoint API tests for Combat V2."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.database.models.battle_room import BattleRoom, BattleRoomMode, BattleRoomStatus
from app.database.models.hero import Hero
from app.database.models.user import User
from app.schemas.combat_v2_replay import BattleSummary, InitialBattleState, ReplayManifest
from app.services.combat_v2.persistence_service import CombatV2PersistenceService
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
from app.utils.jwt import create_access_token


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _participant(
    *,
    combatant_id: str,
    hero_id: int,
    user_id: int,
    team_id: str,
    slot_index: int,
    display_name: str,
    attack_power: int,
    max_hp: int,
    spawn_x_cm: int,
) -> CombatantSnapshot:
    return CombatantSnapshot(
        combatant_id=combatant_id,
        hero_id=hero_id,
        user_id=user_id,
        team_id=team_id,
        slot_index=slot_index,
        display_name=display_name,
        primary_role="STRIKER",
        secondary_role=None,
        health_base=max_hp,
        stamina_base=20,
        defense_base=0,
        vision_base=10,
        speed_base=10,
        agility_base=10,
        luck_base=0,
        willpower_base=0,
        equipment_bonus={},
        perk_bonus={},
        max_hp=max_hp,
        accuracy=0,
        evasion=0,
        critical_chance_pct=0.0,
        critical_resistance_pct=0.0,
        armor_efficiency=0.0,
        trauma_resistance_pct=0.0,
        recovery_speed=0.0,
        attack_power=attack_power,
        move_speed_cm_per_tick=0,
        basic_attack_range_cm=120,
        basic_attack_interval_ticks=1,
        preferred_range_cm=120,
        occupancy_radius_cm=60,
        spawn_x_cm=spawn_x_cm,
        spawn_z_cm=0,
        spawn_facing_deg=0 if team_id == "a" else 180,
        order_stance="attack",
        order_primary_action="basic_attack",
        order_primary_target=None,
        order_fallback_rule=None,
        order_reactive_trigger=None,
        team_directive={},
        trust_by_ally_combatant_id={},
        tag_codes=[],
        passive_modifiers={},
        skills=[],
    )


def _prepared_manifest(initial_state: InitialBattleState) -> ReplayManifest:
    return ReplayManifest(
        battle_uuid=initial_state.battle_uuid,
        room_id=initial_state.room_id,
        mode=initial_state.mode,
        arena_id=initial_state.arena_id,
        sim_version=initial_state.sim_version,
        event_schema_version=initial_state.event_schema_version,
        tick_rate=initial_state.tick_rate,
        seed_fingerprint=initial_state.seed_fingerprint,
        snapshot_checksum=initial_state.snapshot_checksum,
        initial_state=initial_state,
        summary=BattleSummary(
            battle_uuid=initial_state.battle_uuid,
            status="prepared",
            total_ticks=0,
            total_events=0,
        ),
        event_count=0,
        checkpoint_ticks=[],
        presentation_defaults={},
    )


async def _create_room_bundle(async_session, *, label: str) -> dict[str, object]:
    suffix = uuid4().hex[:10]
    user_a = User(
        username=f"{label}_a_{suffix}",
        email=f"{label}_a_{suffix}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    user_b = User(
        username=f"{label}_b_{suffix}",
        email=f"{label}_b_{suffix}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add_all([user_a, user_b])
    await async_session.flush()

    hero_a = Hero(
        owner_id=user_a.id,
        name=f"{label} Alpha",
        primary_role="STRIKER",
        locale="en",
    )
    hero_b = Hero(
        owner_id=user_b.id,
        name=f"{label} Beta",
        primary_role="STRIKER",
        locale="en",
    )
    async_session.add_all([hero_a, hero_b])
    await async_session.flush()

    room = BattleRoom(
        creator_id=user_a.id,
        mode=BattleRoomMode.one_v_one,
        status=BattleRoomStatus.completed,
        team_a_ids=[user_a.id],
        team_b_ids=[user_b.id],
        team_a_hero_ids=[],
        team_b_hero_ids=[],
        team_a_directives={"priority_target": str(hero_b.id)},
        team_b_directives={"priority_target": str(hero_a.id)},
        team_a_captain_user_id=user_a.id,
        team_b_captain_user_id=user_b.id,
        team_a_plan_version=2,
        team_b_plan_version=2,
        ready_a=[],
        ready_b=[],
        started_at=_utcnow(),
        finished_at=_utcnow(),
    )
    async_session.add(room)
    await async_session.commit()
    await async_session.refresh(room)

    return {
        "room": room,
        "user_a": user_a,
        "user_b": user_b,
        "hero_a": hero_a,
        "hero_b": hero_b,
        "token_a": create_access_token({"sub": str(user_a.id), "role": user_a.role}),
        "token_b": create_access_token({"sub": str(user_b.id), "role": user_b.role}),
    }


def _initial_state(room_bundle: dict[str, object]) -> InitialBattleState:
    room = room_bundle["room"]
    hero_a = room_bundle["hero_a"]
    hero_b = room_bundle["hero_b"]
    user_a = room_bundle["user_a"]
    user_b = room_bundle["user_b"]
    battle_uuid = str(uuid4())
    return InitialBattleState(
        battle_uuid=battle_uuid,
        room_id=room.id,
        mode="one_v_one",
        arena_id="arena_skirmish_v2",
        tick_rate=10,
        sim_version="combat_v2_full_authority",
        snapshot_checksum=f"checksum-{battle_uuid}",
        seed_fingerprint=f"seed-{battle_uuid}",
        team_a_user_ids=[user_a.id],
        team_b_user_ids=[user_b.id],
        team_directives={
            "a": {"priority_target": str(hero_b.id)},
            "b": {"priority_target": str(hero_a.id)},
        },
        participants=[
            _participant(
                combatant_id="a0",
                hero_id=hero_a.id,
                user_id=user_a.id,
                team_id="a",
                slot_index=0,
                display_name=hero_a.name,
                attack_power=20,
                max_hp=30,
                spawn_x_cm=0,
            ),
            _participant(
                combatant_id="b0",
                hero_id=hero_b.id,
                user_id=user_b.id,
                team_id="b",
                slot_index=0,
                display_name=hero_b.name,
                attack_power=1,
                max_hp=10,
                spawn_x_cm=80,
            ),
        ],
        build_warnings=[],
    )


async def _persist_completed_replay(async_session, room_bundle: dict[str, object]) -> InitialBattleState:
    initial_state = _initial_state(room_bundle)
    await CombatV2PersistenceService(async_session).create_prepared_battle_package(
        initial_state=initial_state,
        manifest=_prepared_manifest(initial_state),
    )
    await CombatV2SimulationPersistenceService(async_session).run_and_persist(
        initial_state,
        max_ticks=8,
    )
    await async_session.commit()
    return initial_state


async def _admin_token(async_session) -> str:
    suffix = uuid4().hex[:8]
    admin = User(
        username=f"replay_admin_{suffix}",
        email=f"replay_admin_{suffix}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
        role="admin",
    )
    async_session.add(admin)
    await async_session.commit()
    await async_session.refresh(admin)
    return create_access_token({"sub": str(admin.id), "role": admin.role})


async def _outsider_token(async_session) -> str:
    suffix = uuid4().hex[:8]
    outsider = User(
        username=f"replay_out_{suffix}",
        email=f"replay_out_{suffix}@example.com",
        balance=Decimal("1000"),
        reserved=Decimal("0"),
    )
    async_session.add(outsider)
    await async_session.commit()
    await async_session.refresh(outsider)
    return create_access_token({"sub": str(outsider.id), "role": outsider.role})


@pytest.mark.asyncio
async def test_room_replay_manifest_lookup_by_room_id_returns_manifest_for_participant(
    test_client: AsyncClient,
    async_session,
):
    room_bundle = await _create_room_bundle(async_session, label="ReplayManifestParticipant")
    initial_state = await _persist_completed_replay(async_session, room_bundle)
    room = room_bundle["room"]

    response = await test_client.get(
        f"/battle/room/{room.id}/replay-manifest",
        headers=_auth(room_bundle["token_a"]),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["room_id"] == room.id
    assert payload["battle_uuid"] == initial_state.battle_uuid
    assert payload["manifest"]["battle_uuid"] == initial_state.battle_uuid
    assert payload["manifest"]["summary"]["status"] == "completed"
    assert int(payload["manifest"]["event_count"]) > 0


@pytest.mark.asyncio
async def test_room_replay_manifest_forbidden_for_outsider(
    test_client: AsyncClient,
    async_session,
):
    room_bundle = await _create_room_bundle(async_session, label="ReplayManifestOutsider")
    await _persist_completed_replay(async_session, room_bundle)
    outsider_token = await _outsider_token(async_session)
    room = room_bundle["room"]

    response = await test_client.get(
        f"/battle/room/{room.id}/replay-manifest",
        headers=_auth(outsider_token),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_room_replay_manifest_allows_admin_access(
    test_client: AsyncClient,
    async_session,
):
    room_bundle = await _create_room_bundle(async_session, label="ReplayManifestAdmin")
    initial_state = await _persist_completed_replay(async_session, room_bundle)
    admin_token = await _admin_token(async_session)
    room = room_bundle["room"]

    response = await test_client.get(
        f"/battle/room/{room.id}/replay-manifest",
        headers=_auth(admin_token),
    )

    assert response.status_code == 200
    assert response.json()["battle_uuid"] == initial_state.battle_uuid


@pytest.mark.asyncio
async def test_room_replay_manifest_missing_explains_unavailable_replay(
    test_client: AsyncClient,
    async_session,
    monkeypatch,
):
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "disabled")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", True)
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", "")
    room_bundle = await _create_room_bundle(async_session, label="ReplayManifestMissing")
    room = room_bundle["room"]

    response = await test_client.get(
        f"/battle/room/{room.id}/replay-manifest",
        headers=_auth(room_bundle["token_a"]),
    )

    assert response.status_code == 404
    detail = response.json()["detail"]
    assert detail["message"] == "Combat V2 replay not available for this room."
    assert detail["reason"] == "combat_v2_battle_not_found"
    assert detail["effective_combat_v2_mode"] == "disabled"
    assert "legacy engine" in detail["likely_reason"]


@pytest.mark.asyncio
async def test_room_replay_manifest_missing_in_full_authority_logs_inconsistency(
    test_client: AsyncClient,
    async_session,
    monkeypatch,
    caplog,
):
    monkeypatch.setattr(settings, "COMBAT_V2_AUTHORITY_MODE", "full_authority")
    monkeypatch.setattr(settings, "COMBAT_V2_REQUIRE_ALLOWLIST_FOR_AUTHORITY", False)
    monkeypatch.setattr(settings, "COMBAT_V2_ROOM_ALLOWLIST", "")
    room_bundle = await _create_room_bundle(async_session, label="ReplayManifestFullAuthorityMissing")
    room = room_bundle["room"]
    caplog.set_level("ERROR", logger="app.routers.battle_room")

    response = await test_client.get(
        f"/battle/room/{room.id}/replay-manifest",
        headers=_auth(room_bundle["token_a"]),
    )

    assert response.status_code == 404
    detail = response.json()["detail"]
    assert detail["effective_combat_v2_mode"] == "full_authority"
    assert "Combat V2 replay not available" in detail["message"]
    assert f"combat_v2.room_replay_manifest_missing room_id={room.id}" in caplog.text
    assert "mode=full_authority" in caplog.text


@pytest.mark.asyncio
async def test_combat_replay_events_retrieval_by_battle_uuid_returns_ordered_events(
    test_client: AsyncClient,
    async_session,
):
    room_bundle = await _create_room_bundle(async_session, label="ReplayEvents")
    initial_state = await _persist_completed_replay(async_session, room_bundle)

    response = await test_client.get(
        f"/combat-replays/{initial_state.battle_uuid}/events",
        headers=_auth(room_bundle["token_b"]),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["battle_uuid"] == initial_state.battle_uuid
    events = payload["events"]
    assert len(events) > 0
    assert [int(event["seq"]) for event in events] == list(range(len(events)))
    assert int(payload["event_count"]) == len(events)


@pytest.mark.asyncio
async def test_combat_replay_events_forbidden_for_outsider(
    test_client: AsyncClient,
    async_session,
):
    room_bundle = await _create_room_bundle(async_session, label="ReplayEventsOutsider")
    initial_state = await _persist_completed_replay(async_session, room_bundle)
    outsider_token = await _outsider_token(async_session)

    response = await test_client.get(
        f"/combat-replays/{initial_state.battle_uuid}/events",
        headers=_auth(outsider_token),
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_combat_replay_checkpoints_return_persisted_checkpoints(
    test_client: AsyncClient,
    async_session,
):
    room_bundle = await _create_room_bundle(async_session, label="ReplayCheckpoints")
    initial_state = await _persist_completed_replay(async_session, room_bundle)

    response = await test_client.get(
        f"/combat-replays/{initial_state.battle_uuid}/checkpoints",
        headers=_auth(room_bundle["token_a"]),
    )

    assert response.status_code == 200
    payload = response.json()
    assert payload["battle_uuid"] == initial_state.battle_uuid
    checkpoints = payload["checkpoints"]
    assert len(checkpoints) > 0
    assert int(payload["checkpoint_count"]) == len(checkpoints)
    assert checkpoints[-1]["metadata"]["checkpoint_kind"] == "final"
