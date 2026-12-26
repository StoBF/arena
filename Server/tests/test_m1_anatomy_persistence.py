"""Real persistence/API contracts, including isolated PostgreSQL and raid paths."""
from uuid import uuid4
import pytest
from sqlalchemy import select
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.anatomy_policy import healthy_state, ZONES, validate_state
from app.services.combat_v2.persistence_service import CombatV2PersistenceService, CombatV2ConsistencyError
from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
from app.services.combat_v2.room_bridge import CombatV2RoomBridge
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
from app.database.models.hero import HeroBodyPart, BodyPartStatus
from app.routers.combat_replays import _serialize_event, _serialize_checkpoint
from tests.test_m0_healing_postgresql import pg
from tests.test_combat_v2_replay_api import _create_room_bundle, _initial_state, _auth
from tests.test_combat_v2_phase1 import _user, _hero_with_stats, _room, BattleRoomMode

async def persisted(db, version):
    bundle = await _create_room_bundle(db, label="M1")
    raw = _initial_state(bundle).model_dump()
    if version == 2:
        for key in ("schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version"):
            raw[key] = 2
        raw["zone_order"] = list(ZONES)
        for actor in raw["participants"]: actor.update(healthy_state())
    state = InitialBattleState.model_validate(raw)
    await CombatV2PersistenceService(db).create_prepared_battle_package(initial_state=state,
        manifest=CombatV2RoomBridge(db)._build_prepared_manifest(state))
    result = await CombatV2SimulationPersistenceService(db).run_and_persist(state, max_ticks=30)
    await db.commit()
    assert result.battle.event_schema_version == version
    assert [_serialize_event(state.battle_uuid, row) for row in result.events] == [e.model_dump(mode="json") for e in result.simulation_result.events]
    for cp in result.checkpoints:
        serialized = _serialize_checkpoint(state.battle_uuid, cp)
        assert serialized["checkpoint_schema_version"] == version
        if version == 2:
            for actor in serialized["combatant_states"]: validate_state(actor)
    return bundle, state, result

@pytest.mark.asyncio
@pytest.mark.parametrize("version", [1, 2])
async def test_pg_versioned_persistence_roundtrip(pg, version):
    _, factory, _ = pg
    async with factory() as db:
        _, state, result = await persisted(db, version)
        stored = await db.scalar(select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_uuid == state.battle_uuid))
        assert stored.manifest_json == result.completed_manifest.model_dump(mode="json")

@pytest.mark.asyncio
@pytest.mark.parametrize("version", [1, 2])
async def test_http_admission_events_and_checkpoints(async_session, test_client, version):
    bundle, state, result = await persisted(async_session, version)
    response = await test_client.get(f"/battle/room/{bundle['room'].id}/replay-manifest", headers=_auth(bundle["token_a"]))
    assert response.status_code == 200, response.text
    manifest = response.json()["manifest"]
    assert manifest["replay_schema_version"] == version
    assert (manifest.get("anatomy_version", 1)) == version
    for suffix in ("events", "checkpoints"):
        response = await test_client.get(f"/combat-replays/{state.battle_uuid}/{suffix}", headers=_auth(bundle["token_a"]))
        assert response.status_code == 200, response.text
        assert response.json()["replay_schema_version"] == version

@pytest.mark.asyncio
async def test_production_builder_starts_healthy_without_mutating_medical_state(async_session):
    a = await _user(async_session, "m1a"); b = await _user(async_session, "m1b")
    ha = await _hero_with_stats(async_session, owner_id=a.id, name="A")
    hb = await _hero_with_stats(async_session, owner_id=b.id, name="B")
    part = HeroBodyPart(hero_id=ha.id, part_name="left_arm", status=BodyPartStatus.INJURED, max_hp=100, current_hp=5)
    async_session.add(part); await async_session.commit()
    room = await _room(async_session, creator_id=a.id, mode=BattleRoomMode.one_v_one, team_a_ids=[a.id], team_b_ids=[b.id], team_a_hero_ids=[ha.id], team_b_hero_ids=[hb.id])
    state = await CombatSnapshotBuilder(async_session).build_room_battle_snapshot(room.id)
    assert state.anatomy_version == state.replay_schema_version == 2
    for actor in state.participants:
        validate_state(actor.model_dump())
        assert actor.injuries == {} and not any(actor.zone_trauma.values())
    await async_session.refresh(part)
    assert part.status == BodyPartStatus.INJURED and part.current_hp == 5

@pytest.mark.asyncio
@pytest.mark.parametrize("version", [1, 2])
async def test_pg_raid_bridge_executes_versioned_package(pg, monkeypatch, version):
    from tests import test_raid_combat_bridge as legacy
    original = legacy._snapshot
    def snapshot(**kw):
        result = original(**kw)
        if version == 2 and kw.get("team", "a") == "a": result.update(healthy_state())
        return result
    monkeypatch.setattr(legacy, "_snapshot", snapshot)
    _, factory, _ = pg
    async with factory() as db:
        user = await _user(db, "m1raid")
        await legacy.test_raid_bridge_executes_one_authoritative_package(db, user, monkeypatch)
        battle = await db.scalar(select(CombatV2Battle))
        assert battle.replay_schema_version == battle.event_schema_version == version
        manifest = await db.scalar(select(CombatV2ReplayManifest))
        assert manifest.manifest_json["initial_state"].get("anatomy_version", 1) == version

@pytest.mark.asyncio
async def test_persistence_rejects_mixed_contract_before_writes():
    from types import SimpleNamespace
    from tests.test_m1_six_zone_foundation import six_state
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    result = CombatV2SimulationKernel(max_ticks=2).run_battle(six_state())
    service = CombatV2PersistenceService(None)
    with pytest.raises(CombatV2ConsistencyError):
        await service.create_events(battle=SimpleNamespace(event_schema_version=1), events=result.events)
    cp = CombatV2SimulationPersistenceService(None)._build_initial_checkpoint(six_state())
    with pytest.raises(CombatV2ConsistencyError):
        await service.create_checkpoints(battle=SimpleNamespace(checkpoint_schema_version=1), checkpoints=[cp])


@pytest.mark.asyncio
async def test_persistence_rejects_partial_checkpoint_roster(async_session):
    from app.schemas.combat_v2_replay import ReplayCheckpoint
    _, state, result = await persisted(async_session, 2)
    checkpoint = _serialize_checkpoint(state.battle_uuid, result.checkpoints[-1])
    checkpoint["combatant_states"].pop()
    with pytest.raises(CombatV2ConsistencyError, match="roster"):
        await CombatV2PersistenceService(async_session).create_checkpoints(
            battle=result.battle, checkpoints=[ReplayCheckpoint.model_validate(checkpoint)])
