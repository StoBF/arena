"""Selected fixed-seed persistence determinism gate for Phase 8d."""

from __future__ import annotations

import pytest

from app.services.combat_v2.persistence_service import CombatV2PersistenceService
from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
from tests.test_combat_v2_replay_api import (
    _create_room_bundle,
    _initial_state,
    _prepared_manifest,
)


@pytest.mark.asyncio
async def test_fixed_seed_persisted_events_and_checkpoints_are_semantically_deterministic(async_session) -> None:
    room_bundle = await _create_room_bundle(async_session, label="Phase8dPersistenceDeterminism")
    state = _initial_state(room_bundle).model_copy(update={"seed_fingerprint": "phase8d-persistence-fixed-seed"})

    persisted_semantics = []
    for run_index in range(2):
        await CombatV2PersistenceService(async_session).create_prepared_battle_package(
            initial_state=state,
            manifest=_prepared_manifest(state),
        )
        output = await CombatV2SimulationPersistenceService(async_session).run_and_persist(state, max_ticks=80)
        await async_session.commit()
        sequences = [int(row.seq) for row in output.events]
        ticks = [int(row.tick) for row in output.events]
        manifest = output.completed_manifest
        assert sequences == list(range(sequences[0], sequences[0] + len(sequences)))
        assert ticks == sorted(ticks)
        assert int(manifest.event_count) == len(output.events)
        assert list(manifest.checkpoint_ticks) == [int(row.tick) for row in output.checkpoints]
        assert manifest.summary.status == "completed"
        assert manifest.summary.winner_team == output.simulation_result.winner_team
        assert manifest.summary.total_ticks == output.simulation_result.total_ticks
        assert manifest.summary.total_events == output.simulation_result.total_events
        persisted_semantics.append(
            {
                "events": _event_semantics(output.events),
                "checkpoints": _checkpoint_semantics(output.checkpoints),
                "winner": output.simulation_result.winner_team,
                "end_reason": output.simulation_result.end_reason,
            }
        )
        if run_index == 0:
            # Isolate the second persistence run while retaining exactly the
            # same battle UUID, seed, snapshot and arena identity.
            await async_session.delete(output.battle)
            await async_session.commit()

    assert persisted_semantics[0] == persisted_semantics[1]


def _event_semantics(rows) -> list[tuple[object, ...]]:
    return [
        (
            int(row.seq), int(row.tick), int(row.time_ms), str(row.phase), str(row.event_type),
            row.actor_combatant_id, row.primary_target_combatant_id, row.position_x_cm,
            row.position_z_cm, row.facing_deg, int(row.importance), row.target_ids_json,
            row.cinematic_tags_json, row.presentation_hints_json, row.payload_json,
        )
        for row in rows
    ]


def _checkpoint_semantics(rows) -> list[tuple[object, ...]]:
    return [
        (
            int(row.tick), int(row.seq_after), row.combatant_states_json,
            row.arena_state_json, row.metadata_json,
        )
        for row in rows
    ]
