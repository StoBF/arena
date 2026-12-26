"""Persist production 1v1/5v5 battles and export replay packages for Godot."""

from __future__ import annotations

import json
from pathlib import Path
from uuid import uuid4

import pytest

from app.routers.combat_replays import _serialize_checkpoint, _serialize_event
from app.services.combat_v2.persistence_service import CombatV2PersistenceService
from app.services.combat_v2.phase8d_realistic_fixture import build_phase8d_realistic_1v1_initial_state
from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
from tests.test_combat_v2_phase8d_liveness_matrix import _build_balanced_5v5
from tests.test_combat_v2_replay_api import _create_room_bundle, _prepared_manifest


ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "test-results" / "phase2-arena-contract"


@pytest.mark.asyncio
@pytest.mark.parametrize("team_size", [1, 5])
async def test_real_battle_persists_arena_identity_and_exports_replay(async_session, team_size: int) -> None:
    bundle = await _create_room_bundle(async_session, label=f"phase2_arena_{team_size}v{team_size}")
    battle_uuid = str(uuid4())
    if team_size == 1:
        state = build_phase8d_realistic_1v1_initial_state(
            battle_uuid=battle_uuid,
            seed_fingerprint=f"phase2-arena-1v1-{battle_uuid}",
        )
    else:
        state = _build_balanced_5v5(f"phase2-arena-5v5-{battle_uuid}", battle_uuid)
    state = state.model_copy(update={
        "room_id": int(bundle["room"].id),
        "sim_version": f"phase2_arena_{team_size}v{team_size}",
        "seed_fingerprint": f"p2-{team_size}v{team_size}-{battle_uuid}"[:64],
    })
    manifest = _prepared_manifest(state)

    await CombatV2PersistenceService(async_session).create_prepared_battle_package(
        initial_state=state, manifest=manifest,
    )
    completed = await CombatV2SimulationPersistenceService(async_session).run_and_persist(state)
    await async_session.commit()

    assert completed.simulation_result.end_reason
    assert completed.events and completed.checkpoints
    assert completed.completed_manifest.event_count == len(completed.events)
    assert completed.completed_manifest.arena_id == state.arena_id
    assert completed.completed_manifest.arena_version == state.arena_version
    assert completed.completed_manifest.arena_checksum == state.arena_checksum
    assert completed.replay_manifest.manifest_json["arena_checksum"] == state.arena_checksum
    assert completed.replay_manifest.initial_state_json["arena_checksum"] == state.arena_checksum

    package = {
        "manifest": completed.completed_manifest.model_dump(mode="json"),
        "events": [_serialize_event(battle_uuid, row) for row in completed.events],
        "checkpoints": [_serialize_checkpoint(battle_uuid, row) for row in completed.checkpoints],
    }
    assert len(package["events"]) == package["manifest"]["event_count"]
    ARTIFACT_DIR.mkdir(parents=True, exist_ok=True)
    (ARTIFACT_DIR / f"persisted-{team_size}v{team_size}.json").write_text(
        json.dumps(package, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
        encoding="utf-8",
    )
