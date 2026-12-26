"""Combat V2 MVP kernel orchestration with authoritative persistence."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleCheckpoint,
    CombatV2BattleEvent,
    CombatV2ReplayManifest,
)
from app.schemas.combat_v2_replay import (
    BattleSummary,
    InitialBattleState,
    ReplayCheckpoint,
    ReplayManifest,
)
from app.services.base_service import BaseService
from app.services.combat_v2.persistence_service import (
    CombatV2ConsistencyError,
    CombatV2PersistenceError,
    CombatV2PersistenceService,
)
from app.services.combat_v2.simulation_kernel import (
    CombatV2SimulationKernel,
    SimulationResult,
    default_max_ticks_for_initial_state,
)
from app.services.combat_v2.replay_debug_export import write_compact_replay_debug_trace
from app.services.combat_v2.trace_file_export import write_combat_v2_decision_trace_artifacts


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CompletedBattlePersistenceResult:
    """Structured completed-state result for a persisted Combat V2 battle."""

    battle: CombatV2Battle
    replay_manifest: CombatV2ReplayManifest
    events: list[CombatV2BattleEvent]
    checkpoints: list[CombatV2BattleCheckpoint]
    completed_manifest: ReplayManifest
    simulation_result: SimulationResult


class CombatV2SimulationPersistenceService(BaseService):
    """Run the MVP Combat V2 kernel and persist a completed authoritative battle."""

    def __init__(self, session: AsyncSession):
        super().__init__(session)
        self.session = session
        self.persistence = CombatV2PersistenceService(session)

    async def run_and_persist(
        self,
        initial_state: InitialBattleState,
        *,
        max_ticks: int | None = None,
    ) -> CompletedBattlePersistenceResult:
        """Run a prepared Combat V2 battle and persist its completed event stream."""

        from app.services.combat_v2.tactical_contract import active as tactical
        if tactical(initial_state):
            from app.services.combat_v2.tactical_persistence import run_and_persist
            return await run_and_persist(self, initial_state, max_ticks)

        battle, prepared_manifest = await self._load_prepared_package(initial_state)
        effective_max_ticks = int(max_ticks) if max_ticks is not None else default_max_ticks_for_initial_state(initial_state)
        trace_enabled = bool(settings.COMBAT_V2_DECISION_TRACE)
        simulation_result = CombatV2SimulationKernel(max_ticks=effective_max_ticks).run_battle(
            initial_state,
            enable_decision_trace=trace_enabled,
        )
        from app.services.combat_v2.hp_link_runtime import reject_experimental_result
        reject_experimental_result(simulation_result)
        if trace_enabled and simulation_result.decision_trace is not None:
            try:
                paths = write_combat_v2_decision_trace_artifacts(
                    battle_uuid=initial_state.battle_uuid,
                    trace=simulation_result.decision_trace,
                )
                logger.info(
                    "combat_v2.decision_trace_written battle_uuid=%s path_csv=%s path_json=%s path_md=%s",
                    initial_state.battle_uuid,
                    paths.get("csv"),
                    paths.get("json"),
                    paths.get("md"),
                )
            except Exception as exc:
                logger.warning(
                    "combat_v2.decision_trace_write_failed battle_uuid=%s error=%s",
                    initial_state.battle_uuid,
                    exc,
                    exc_info=True,
                )
        if bool(settings.COMBAT_V2_REPLAY_DEBUG_EXPORT):
            try:
                path = write_compact_replay_debug_trace(
                    battle_uuid=initial_state.battle_uuid,
                    initial_state=initial_state,
                    events=simulation_result.events,
                    winner_team=simulation_result.winner_team,
                    end_reason=simulation_result.end_reason,
                )
                logger.info(
                    "combat_v2.replay_debug_export_written battle_uuid=%s path_json=%s",
                    initial_state.battle_uuid,
                    path,
                )
            except Exception as exc:
                logger.warning(
                    "combat_v2.replay_debug_export_failed battle_uuid=%s error=%s",
                    initial_state.battle_uuid,
                    exc,
                    exc_info=True,
                )
        checkpoints = self._build_checkpoints(
            initial_state=initial_state,
            simulation_result=simulation_result,
        )
        completed_manifest = self._build_completed_manifest(
            prepared_manifest=prepared_manifest,
            simulation_result=simulation_result,
            checkpoints=checkpoints,
        )

        from app.services.combat_v2.replay_versioning import validate_traversal_declaration
        declaration = validate_traversal_declaration(completed_manifest, simulation_result.events, checkpoints)
        if not declaration.ok:
            raise CombatV2ConsistencyError(declaration.message)

        async with self._txn():
            event_rows = await self.persistence.create_events(
                battle=battle,
                events=simulation_result.events,
            )
            checkpoint_rows = await self.persistence.create_checkpoints(
                battle=battle,
                checkpoints=checkpoints,
            )
            await self.persistence.update_battle_completion(
                battle=battle,
                summary=completed_manifest.summary,
            )
            replay_manifest_row = await self.persistence.update_replay_manifest(
                battle=battle,
                manifest=completed_manifest,
            )

        return CompletedBattlePersistenceResult(
            battle=battle,
            replay_manifest=replay_manifest_row,
            events=event_rows,
            checkpoints=checkpoint_rows,
            completed_manifest=completed_manifest,
            simulation_result=simulation_result,
        )

    async def _load_prepared_package(
        self,
        initial_state: InitialBattleState,
    ) -> tuple[CombatV2Battle, ReplayManifest]:
        battle = await self.persistence.get_battle_by_uuid(initial_state.battle_uuid)
        if battle is None:
            raise CombatV2PersistenceError(
                f"Combat V2 prepared battle is missing for battle_uuid={initial_state.battle_uuid}."
            )
        manifest_row = await self.persistence.get_replay_manifest_by_battle_id(int(battle.id))
        if manifest_row is None:
            raise CombatV2PersistenceError(
                f"Combat V2 replay manifest is missing for battle_uuid={initial_state.battle_uuid}."
            )

        try:
            manifest = ReplayManifest.model_validate(manifest_row.manifest_json)
        except ValidationError as exc:
            raise CombatV2ConsistencyError(
                f"Stored replay manifest is invalid for battle_uuid={initial_state.battle_uuid}."
            ) from exc

        self._validate_prepared_package(
            battle=battle,
            manifest=manifest,
            initial_state=initial_state,
        )
        return battle, manifest

    def _validate_prepared_package(
        self,
        *,
        battle: CombatV2Battle,
        manifest: ReplayManifest,
        initial_state: InitialBattleState,
    ) -> None:
        if battle.battle_uuid != initial_state.battle_uuid:
            raise CombatV2ConsistencyError(
                "CombatV2Battle.battle_uuid does not match InitialBattleState.battle_uuid."
            )
        if battle.status != "prepared":
            raise CombatV2ConsistencyError(
                f"Combat V2 battle_uuid={battle.battle_uuid} is not in prepared state."
            )
        if battle.snapshot_checksum != initial_state.snapshot_checksum:
            raise CombatV2ConsistencyError(
                "CombatV2Battle.snapshot_checksum does not match InitialBattleState.snapshot_checksum."
            )
        if battle.seed_fingerprint != initial_state.seed_fingerprint:
            raise CombatV2ConsistencyError(
                "CombatV2Battle.seed_fingerprint does not match InitialBattleState.seed_fingerprint."
            )
        for field in (
            "replay_schema_version",
            "event_schema_version",
            "checkpoint_schema_version",
            "arena_schema_version",
        ):
            if int(getattr(battle, field) or 0) != int(getattr(initial_state, field)):
                raise CombatV2ConsistencyError(
                    f"CombatV2Battle.{field} does not match InitialBattleState.{field}."
                )
        if str(getattr(battle, "engine_version", "")) != str(initial_state.engine_version):
            raise CombatV2ConsistencyError(
                "CombatV2Battle.engine_version does not match InitialBattleState.engine_version."
            )
        if int(battle.total_events or 0) != 0 or int(battle.total_ticks or 0) != 0:
            raise CombatV2ConsistencyError(
                f"Combat V2 battle_uuid={battle.battle_uuid} already has persisted runtime progress."
            )
        if manifest.summary.status != "prepared":
            raise CombatV2ConsistencyError(
                f"Replay manifest for battle_uuid={battle.battle_uuid} is not in prepared state."
            )
        if manifest.initial_state.model_dump(mode="json") != initial_state.model_dump(mode="json"):
            raise CombatV2ConsistencyError(
                "ReplayManifest.initial_state does not exactly match the provided InitialBattleState."
            )
        if manifest.event_count != 0 or manifest.checkpoint_ticks:
            raise CombatV2ConsistencyError(
                f"Replay manifest for battle_uuid={battle.battle_uuid} already contains runtime data."
            )

    def _build_completed_manifest(
        self,
        *,
        prepared_manifest: ReplayManifest,
        simulation_result: SimulationResult,
        checkpoints: list[ReplayCheckpoint],
    ) -> ReplayManifest:
        from app.services.combat_v2.hp_link_runtime import reject_experimental_result
        reject_experimental_result(simulation_result)
        summary = BattleSummary(
            schema_version=prepared_manifest.replay_schema_version,
            battle_uuid=prepared_manifest.battle_uuid,
            status="cancelled" if simulation_result.end_reason == "technical_failure" else "completed",
            winner_team=simulation_result.winner_team,
            total_ticks=simulation_result.total_ticks,
            total_events=simulation_result.total_events,
            team_a_survivor_ids=list(simulation_result.surviving_combatant_ids.get("a", [])),
            team_b_survivor_ids=list(simulation_result.surviving_combatant_ids.get("b", [])),
            top_damage_combatant_id=self._top_damage_combatant_id(simulation_result),
            notes=[f"end_reason:{simulation_result.end_reason}"],
        )
        return prepared_manifest.model_copy(
            update={
                **({"terminal_recovery": simulation_result.terminal_recovery} if simulation_result.terminal_recovery is not None else {}),
                "summary": summary,
                "event_count": int(simulation_result.total_events),
                "checkpoint_ticks": [int(checkpoint.tick) for checkpoint in checkpoints],
            }
        )

    def _build_checkpoints(
        self,
        *,
        initial_state: InitialBattleState,
        simulation_result: SimulationResult,
    ) -> list[ReplayCheckpoint]:
        from app.services.combat_v2.hp_link_runtime import reject_experimental_result
        reject_experimental_result(simulation_result)
        if simulation_result.terminal_recovery is not None:
            from app.services.combat_v2.tactical_recovery import read_record
            record = read_record(simulation_result.terminal_recovery, initial_state)
            return [] if record["checkpoint"] is None else [ReplayCheckpoint.model_validate(record["checkpoint"])]
        final_checkpoint = self._build_final_checkpoint(
            initial_state=initial_state,
            simulation_result=simulation_result,
        )
        airborne = []
        if simulation_result.traversal_checkpoints:
            if initial_state.required_capabilities != ["arena_traversal_v1"]:
                raise CombatV2ConsistencyError("Traversal checkpoints require the negotiated capability")
            roster = {participant.combatant_id for participant in initial_state.participants}
            for raw in simulation_result.traversal_checkpoints:
                checkpoint = ReplayCheckpoint.model_validate(raw)
                ids = [state.get("combatant_id") for state in checkpoint.combatant_states]
                expected_seq = sum(event.tick < checkpoint.tick for event in simulation_result.events)
                if (checkpoint.battle_uuid != initial_state.battle_uuid
                        or checkpoint.checkpoint_schema_version != initial_state.checkpoint_schema_version
                        or not 0 < checkpoint.tick < simulation_result.total_ticks
                        or checkpoint.seq_after != expected_seq
                        or set(ids) != roster or len(ids) != len(roster)
                        or checkpoint.metadata.get("checkpoint_kind") != "traversal_in_flight"
                        or not any(state.get("active_traversal") is not None for state in checkpoint.combatant_states)
                        or any(checkpoint.arena_state.get(key) != getattr(initial_state, key)
                               for key in ("arena_id", "arena_version", "arena_checksum", "mode"))):
                    raise CombatV2ConsistencyError("Invalid in-flight traversal checkpoint boundary or identity")
                airborne.append(checkpoint)
            airborne.sort(key=lambda checkpoint: (checkpoint.tick, checkpoint.seq_after))
            if len({checkpoint.tick for checkpoint in airborne}) != len(airborne):
                raise CombatV2ConsistencyError("Duplicate in-flight traversal checkpoint tick")
        if simulation_result.total_ticks <= 0:
            return [final_checkpoint]

        return [
            self._build_initial_checkpoint(initial_state),
            *airborne,
            final_checkpoint,
        ]

    def _build_initial_checkpoint(
        self,
        initial_state: InitialBattleState,
    ) -> ReplayCheckpoint:
        return ReplayCheckpoint(
            schema_version=initial_state.checkpoint_schema_version,
            checkpoint_schema_version=initial_state.checkpoint_schema_version,
            battle_uuid=initial_state.battle_uuid,
            tick=0,
            seq_after=0,
            combatant_states=[
                {
                    **({"anatomy_version": 2, "zone_order": list(snapshot.zone_order),
                        "zone_trauma": dict(snapshot.zone_trauma), "injuries": dict(snapshot.injuries),
                        "anatomical_attack_index": 0} if snapshot.anatomy_version == 2 else {}),
                    "combatant_id": snapshot.combatant_id,
                    "hero_id": int(snapshot.hero_id),
                    "team_id": snapshot.team_id,
                    "hp": int(snapshot.starting_hp),
                    "stamina": int(snapshot.starting_stamina),
                    "state": "active",
                    "position_x_cm": int(snapshot.spawn_x_cm),
                    "position_z_cm": int(snapshot.spawn_z_cm),
                    "facing_deg": int(snapshot.spawn_facing_deg),
                    "current_target_id": None,
                    "desired_x_cm": None,
                    "desired_z_cm": None,
                    "next_basic_attack_tick": 0,
                    "damage_dealt": 0,
                    "damage_taken": 0,
                    "healing_done": 0,
                    "kills": 0,
                    "deaths": 0,
                }
                for snapshot in sorted(
                    list(initial_state.participants),
                    key=lambda participant: (
                        participant.team_id,
                        participant.slot_index,
                        participant.combatant_id,
                    ),
                )
            ],
            arena_state={
                "arena_id": initial_state.arena_id,
                "arena_version": int(initial_state.arena_version),
                "arena_checksum": initial_state.arena_checksum,
                "mode": initial_state.mode,
                "phase": "ENGAGEMENT",
                "tick_rate": int(initial_state.tick_rate),
            },
            metadata={
                "checkpoint_kind": "initial",
                "event_boundary": "pre_simulation",
            },
        )

    def _build_final_checkpoint(
        self,
        *,
        initial_state: InitialBattleState,
        simulation_result: SimulationResult,
    ) -> ReplayCheckpoint:
        from app.services.combat_v2.hp_link_runtime import reject_experimental_result
        reject_experimental_result(simulation_result)
        return ReplayCheckpoint(
            schema_version=initial_state.checkpoint_schema_version,
            checkpoint_schema_version=initial_state.checkpoint_schema_version,
            battle_uuid=simulation_result.battle_uuid,
            tick=int(simulation_result.total_ticks),
            seq_after=int(simulation_result.total_events),
            combatant_states=self._ordered_final_states(simulation_result),
            arena_state={
                "arena_id": initial_state.arena_id,
                "arena_version": int(initial_state.arena_version),
                "arena_checksum": initial_state.arena_checksum,
                "mode": initial_state.mode,
                "phase": simulation_result.phase,
                "winner_team": simulation_result.winner_team,
                "tick_rate": int(initial_state.tick_rate),
            },
            metadata={
                "checkpoint_kind": "final",
                "end_reason": simulation_result.end_reason,
                "collapsed_initial": bool(simulation_result.total_ticks <= 0),
            },
        )

    def _ordered_final_states(
        self,
        simulation_result: SimulationResult,
    ) -> list[dict[str, Any]]:
        states_by_id = {
            str(state["combatant_id"]): dict(state)
            for state in simulation_result.final_combatant_states
        }
        return [
            states_by_id[combatant_id]
            for combatant_id in simulation_result.ordered_combatant_ids
            if combatant_id in states_by_id
        ]

    def _top_damage_combatant_id(
        self,
        simulation_result: SimulationResult,
    ) -> str | None:
        final_states = self._ordered_final_states(simulation_result)
        if not final_states:
            return None
        best = max(
            final_states,
            key=lambda state: (
                int(state.get("damage_dealt", 0) or 0),
                str(state.get("combatant_id", "")),
            ),
        )
        if int(best.get("damage_dealt", 0) or 0) <= 0:
            return None
        return str(best["combatant_id"])


__all__ = [
    "CombatV2SimulationPersistenceService",
    "CompletedBattlePersistenceResult",
]
