"""Capability gate tests: no production DB or pre-existing match is touched."""
from types import SimpleNamespace
from unittest.mock import AsyncMock
import json
import os
from pathlib import Path

import pytest
from fastapi import HTTPException

from app.routers.combat_replays import _require_replay_contract
from app.services.combat_v2.persistence_service import CombatV2ConsistencyError, CombatV2PersistenceService


class _Result:
    def __init__(self, values):
        self.values = values

    def scalars(self):
        return self

    def first(self):
        return self.values[0] if self.values else None

    def all(self):
        return self.values

    def scalar_one(self):
        return self.values[0]


def _battle():
    return SimpleNamespace(id=17, battle_uuid="test-battle", mode="one_v_one",
        arena_id="signal_ring_v1", arena_checksum="sha256:test", replay_schema_version=1,
        event_schema_version=1, checkpoint_schema_version=1, arena_schema_version=1,
        engine_version="combat-v2")


def _db(manifest=None, events=(), checkpoints=()):
    stored = [] if manifest is None else [SimpleNamespace(manifest_json=manifest)]
    marker = any(kind.startswith("TRAVERSAL_") or payload.get("traversal_id") is not None
                 or payload.get("terminal_airborne") is not None for kind, payload in events)
    return SimpleNamespace(execute=AsyncMock(side_effect=[_Result(stored), _Result([marker]),
                                                        _Result(list(checkpoints))]))


def _valid_manifest_and_battle():
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.arena.arena_loader import load_arena_definition
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    initial = json.loads((Path(__file__).parent / "fixtures" / "traversal-initial.json").read_text(encoding="utf8"))
    arena = load_arena_definition("signal_ring_v1")
    initial.update(arena_id=arena.arena_id, arena_version=arena.arena_version,
                   arena_checksum=arena.checksum, required_capabilities=["arena_traversal_v1"])
    manifest = CombatV2RoomBridge(None)._build_prepared_manifest(InitialBattleState.model_validate(initial))
    keys = ("battle_uuid", "mode", "arena_id", "arena_checksum", "replay_schema_version",
            "event_schema_version", "checkpoint_schema_version", "arena_schema_version", "engine_version")
    battle = SimpleNamespace(id=17, **{key: getattr(manifest, key) for key in keys})
    return manifest.model_dump(mode="json"), battle


@pytest.mark.asyncio
async def test_read_gate_keeps_legacy_without_manifest():
    assert (await _require_replay_contract(_db(), _battle())).ok


@pytest.mark.asyncio
@pytest.mark.parametrize("events,checkpoints", [
    ([("TRAVERSAL_START", {})], []),
    ([("MOVE", {"traversal_id": "jump"})], []),
    ([("DEATH", {"terminal_airborne": {}})], []),
    ([], [[{"combatant_id": "a", "active_traversal": {}}]]),
    ([], [[{"combatant_id": "a", "terminal_airborne": {}}]]),
])
async def test_read_gate_rejects_stripped_or_missing_declaration(events, checkpoints):
    # Both outer and inner capability deliberately omitted: equality alone is insufficient.
    manifest = {"initial_state": {}}
    with pytest.raises(HTTPException) as caught:
        await _require_replay_contract(_db(manifest, events, checkpoints), _battle())
    assert caught.value.status_code == 409


@pytest.mark.asyncio
async def test_read_gate_rejects_non_array_capability():
    with pytest.raises(HTTPException) as caught:
        await _require_replay_contract(_db({"required_capabilities": None}), _battle())
    assert caught.value.status_code == 409


@pytest.mark.asyncio
async def test_read_gate_accepts_real_schema_and_rejects_identity_drift():
    manifest, battle = _valid_manifest_and_battle()
    event = [("MOVE", {"traversal_id": "jump"})]
    assert (await _require_replay_contract(_db(manifest, event), battle)).ok
    battle.arena_checksum = "sha256:wrong"
    with pytest.raises(HTTPException) as caught:
        await _require_replay_contract(_db(manifest, event), battle)
    assert caught.value.status_code == 409


@pytest.mark.asyncio
async def test_low_level_persistence_cannot_bypass_declaration():
    class _Event:
        def model_dump(self, mode="json"):
            return {"event_type": "TRAVERSAL_START", "payload": {}}

    service = CombatV2PersistenceService(SimpleNamespace())
    service.get_replay_manifest_by_battle_id = AsyncMock(return_value=None)
    with pytest.raises(CombatV2ConsistencyError):
        await service.create_events(battle=_battle(), events=[_Event()])


@pytest.mark.asyncio
async def test_low_level_persistence_accepts_declared_event_and_rejects_battle_mismatch():
    from app.schemas.combat_v2_events import BattleEvent
    manifest, battle = _valid_manifest_and_battle()
    battle.total_events = battle.total_ticks = 0
    battle.summary_json = {}
    event = BattleEvent(schema_version=battle.event_schema_version, battle_uuid=battle.battle_uuid,
        seq=0, tick=0, time_ms=0, phase="COMBAT", event_type="TRAVERSAL_START",
        payload={"traversal_id": "jump", "link_id": "link", "from": {"x": 0, "z": 0},
                 "landing": {"x": 1, "z": 1}, "start_tick": 0, "landing_tick": 8, "arc_height_cm": 80})
    session = SimpleNamespace(add=lambda row: None, flush=AsyncMock())
    service = CombatV2PersistenceService(session)
    service.get_replay_manifest_by_battle_id = AsyncMock(return_value=SimpleNamespace(manifest_json=manifest))
    assert len(await service.create_events(battle=battle, events=[event])) == 1
    battle.arena_checksum = "sha256:wrong"
    with pytest.raises(CombatV2ConsistencyError):
        await service.create_events(battle=battle, events=[event])


@pytest.mark.asyncio
async def test_sqlite_round_trip_detects_stripped_declaration():
    """Exercise real SQLAlchemy persistence and replay-read queries in memory."""
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from app.database.models.combat_v2 import (CombatV2Battle, CombatV2BattleParticipant,
        CombatV2BattleEvent, CombatV2BattleCheckpoint, CombatV2ReplayManifest)
    from app.schemas.combat_v2_events import BattleEvent
    from app.schemas.combat_v2_replay import ReplayManifest
    manifest_json, _ = _valid_manifest_and_battle()
    manifest = ReplayManifest.model_validate(manifest_json)
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            for model in (CombatV2Battle, CombatV2BattleParticipant, CombatV2ReplayManifest,
                          CombatV2BattleEvent, CombatV2BattleCheckpoint):
                await connection.run_sync(model.__table__.create)
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            service = CombatV2PersistenceService(session)
            package = await service.create_prepared_battle_package(initial_state=manifest.initial_state, manifest=manifest)
            battle = package.battle
            event = BattleEvent(schema_version=battle.event_schema_version, battle_uuid=battle.battle_uuid,
                seq=0, tick=0, time_ms=0, phase="COMBAT", event_type="TRAVERSAL_START",
                payload={"traversal_id": "jump", "link_id": "link", "from": {"x": 0, "z": 0},
                         "landing": {"x": 1, "z": 1}, "start_tick": 0, "landing_tick": 8, "arc_height_cm": 80})
            await service.create_events(battle=battle, events=[event])
            assert (await _require_replay_contract(session, battle)).ok
            damaged = dict(package.replay_manifest.manifest_json)
            damaged.pop("required_capabilities")
            damaged["initial_state"] = dict(damaged["initial_state"])
            damaged["initial_state"].pop("required_capabilities")
            package.replay_manifest.manifest_json = damaged
            await session.flush()
            with pytest.raises(HTTPException) as caught:
                await _require_replay_contract(session, battle)
            assert caught.value.status_code == 409
    finally:
        await engine.dispose()


async def _assert_marker_sql(connection, json_type):
    from sqlalchemy import text
    from app.routers.combat_replays import _traversal_event_marker_query
    await connection.execute(text("CREATE TEMPORARY TABLE combat_v2_battle_events "
                                  f"(battle_id BIGINT, event_type VARCHAR(40), payload_json {json_type})"))
    values = [
        (1, "MOVE", {}, False),
        (2, "TRAVERSAL_START", {}, True),
        (3, "TRAVERSAL_INTERRUPTED", {}, True),
        (4, "MOVE", {"traversal_id": "jump"}, True),
        (5, "DEATH", {"terminal_airborne": {"position": {"x": 1, "z": 2}}}, True),
        (6, "MOVE", {"traversal_id": None, "terminal_airborne": None}, False),
        (7, "TRAVERSALXSTART", {}, False),
        (8, "OTHER", {"traversal_id": "jump"}, True),
        (9, "OTHER", {"terminal_airborne": {}}, True),
        (10, "MOVE", {"nested": {"traversal_id": "other"}}, False),
    ]
    cast = "CAST(:payload AS JSONB)" if json_type == "JSONB" else ":payload"
    statement = text("INSERT INTO combat_v2_battle_events(battle_id,event_type,payload_json) "
                     f"VALUES (:id,:kind,{cast})")
    for identifier, kind, payload, expected in values:
        await connection.execute(statement, {"id": identifier, "kind": kind, "payload": json.dumps(payload)})
        assert (await connection.execute(_traversal_event_marker_query(identifier))).scalar_one() is expected
    assert (await connection.execute(_traversal_event_marker_query(999))).scalar_one() is False


@pytest.mark.asyncio
async def test_marker_sql_on_sqlite():
    from sqlalchemy.ext.asyncio import create_async_engine
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    try:
        async with engine.begin() as connection:
            await _assert_marker_sql(connection, "JSON")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("TRAVERSAL_TEST_OWNED_POSTGRES") != "1", reason="owned test database only")
async def test_marker_sql_on_owned_postgres():
    from sqlalchemy.ext.asyncio import create_async_engine
    engine = create_async_engine(os.environ["ARENA_TEST_DATABASE_URL"])
    try:
        async with engine.begin() as connection:
            await _assert_marker_sql(connection, "JSONB")
            await connection.rollback()  # only a connection-local TEMP table was touched
    finally:
        await engine.dispose()


def test_build_checkpoints_uses_actual_kernel_flight_and_rejects_bad_boundary():
    from copy import deepcopy
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.arena.arena_loader import load_arena_definition
    from app.services.combat_v2.simulation_kernel import run_battle
    from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
    source = json.loads((Path(__file__).parent / "fixtures" / "traversal-initial.json").read_text(encoding="utf8"))
    arena = load_arena_definition("signal_ring_v1")
    source.update(arena_id=arena.arena_id, arena_version=arena.arena_version, arena_checksum=arena.checksum,
                  required_capabilities=["arena_traversal_v1"], seed_fingerprint="synthetic-link-seed-0")
    source["participants"][0].update(spawn_x_cm=-250, spawn_z_cm=-520, vision_range_cm=5000)
    source["participants"][1].update(spawn_x_cm=-250, spawn_z_cm=-50, vision_range_cm=5000)
    initial = InitialBattleState.model_validate(source)
    result = run_battle(initial, max_ticks=80)
    service = CombatV2SimulationPersistenceService(None)
    checkpoints = service._build_checkpoints(initial_state=initial, simulation_result=result)
    assert [checkpoint.metadata["checkpoint_kind"] for checkpoint in checkpoints] == ["initial", "traversal_in_flight", "final"]
    flight = checkpoints[1]
    assert flight.seq_after == sum(event.tick < flight.tick for event in result.events)
    assert any(state.get("active_traversal", {}).get("progress") == 1 for state in flight.combatant_states)
    corrupted = deepcopy(result.traversal_checkpoints)
    corrupted[0]["seq_after"] += 1
    with pytest.raises(CombatV2ConsistencyError):
        service._build_checkpoints(initial_state=initial, simulation_result=result.model_copy(update={"traversal_checkpoints": corrupted}))


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("TRAVERSAL_TEST_OWNED_POSTGRES") != "1", reason="owned test database only")
async def test_full_round_trip_on_owned_postgres_temp_tables():
    """Exercise kernel/writer/read on temporary tables, never persistent rows/sequences."""
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.arena.arena_loader import load_arena_definition
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
    source = json.loads((Path(__file__).parent / "fixtures" / "traversal-initial.json").read_text(encoding="utf8"))
    arena = load_arena_definition("signal_ring_v1")
    source.update(arena_id=arena.arena_id, arena_version=arena.arena_version, arena_checksum=arena.checksum,
                  required_capabilities=["arena_traversal_v1"], seed_fingerprint="synthetic-link-seed-0")
    source["participants"][0].update(spawn_x_cm=-250, spawn_z_cm=-520, vision_range_cm=5000)
    source["participants"][1].update(spawn_x_cm=-250, spawn_z_cm=-50, vision_range_cm=5000)
    initial = InitialBattleState.model_validate(source)
    manifest = CombatV2RoomBridge(None)._build_prepared_manifest(initial)
    engine = create_async_engine(os.environ["ARENA_TEST_DATABASE_URL"])
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                for table in ("combat_v2_battles", "combat_v2_battle_participants", "combat_v2_replay_manifests",
                              "combat_v2_battle_events", "combat_v2_battle_checkpoints"):
                    await connection.execute(text(f"CREATE TEMPORARY TABLE {table} "
                                                  f"(LIKE public.{table} INCLUDING DEFAULTS) ON COMMIT DROP"))
                    sequence = "tmp_seq_" + table
                    await connection.execute(text(f"CREATE TEMPORARY SEQUENCE {sequence}"))
                    await connection.execute(text(f"ALTER TABLE {table} ALTER COLUMN id SET DEFAULT nextval('pg_temp.{sequence}')"))
                async with AsyncSession(bind=connection, expire_on_commit=False) as session:
                    package = await CombatV2PersistenceService(session).create_prepared_battle_package(
                        initial_state=initial, manifest=manifest)
                    result = await CombatV2SimulationPersistenceService(session).run_and_persist(initial, max_ticks=80)
                    assert any(row.event_type == "TRAVERSAL_START" for row in result.events)
                    assert any(row.metadata_json.get("checkpoint_kind") == "traversal_in_flight" for row in result.checkpoints)
                    assert (await _require_replay_contract(session, package.battle)).ok
                    broken = dict(result.replay_manifest.manifest_json)
                    broken.pop("required_capabilities")
                    broken["initial_state"] = dict(broken["initial_state"])
                    broken["initial_state"].pop("required_capabilities")
                    result.replay_manifest.manifest_json = broken
                    await session.flush()
                    with pytest.raises(HTTPException) as caught:
                        await _require_replay_contract(session, package.battle)
                    assert caught.value.status_code == 409
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.skipif(os.getenv("TRAVERSAL_TEST_OWNED_POSTGRES") != "1", reason="owned test database only")
async def test_marker_probe_20k_on_owned_postgres():
    from statistics import median
    from time import perf_counter
    from sqlalchemy import text
    from sqlalchemy.ext.asyncio import create_async_engine
    from app.routers.combat_replays import _traversal_event_marker_query
    engine = create_async_engine(os.environ["ARENA_TEST_DATABASE_URL"])
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            try:
                await connection.execute(text("CREATE TEMPORARY TABLE combat_v2_battle_events "
                    "(battle_id BIGINT, event_type VARCHAR(40), payload_json JSONB) ON COMMIT DROP"))
                await connection.execute(text("CREATE INDEX ON combat_v2_battle_events (battle_id, event_type)"))
                await connection.execute(text("INSERT INTO combat_v2_battle_events "
                    "SELECT 42, 'MOVE', jsonb_build_object('filler', repeat('x', 512)) FROM generate_series(1, 20000)"))
                await connection.execute(text("ANALYZE combat_v2_battle_events"))
                samples = []
                for _ in range(5):
                    start = perf_counter()
                    assert (await connection.execute(_traversal_event_marker_query(42))).scalar_one() is False
                    samples.append((perf_counter() - start) * 1000)
                print(f"20k unmarked temp events, median EXISTS {median(samples):.2f} ms, max {max(samples):.2f} ms")
            finally:
                await transaction.rollback()
    finally:
        await engine.dispose()

