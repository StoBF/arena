"""Operational reconciliation for incomplete room-facing Combat V2 outcomes.

Policy:
- This module never reruns Combat V2 simulation.
- This module never calls the legacy simulator.
- Room-facing repair is limited to BattleResult/recap/cleanup state.
- Rewards, trust, betting, and broadcasts are not replayed during reconciliation.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Literal

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.battle_room import BattleRoom, BattleRoomStatus, BattleResult, HeroOrder
from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleCheckpoint,
    CombatV2BattleEvent,
    CombatV2ReplayManifest,
)
from app.domain.tactical_recap import build_tactical_recap
from app.schemas.combat_v2_events import BattleEvent, CombatV2EventType
from app.schemas.combat_v2_replay import InitialBattleState, ReplayManifest
from app.services.base_service import BaseService
from app.services.combat_v2.result_projection import project_completed_battle_result
from app.services.combat_v2.simulation_kernel import SimulationResult
from app.services.combat_v2.replay_versioning import evaluate_manifest_compatibility
from app.services.combat_v2.authority_mode import (
    CombatV2AuthorityMode,
    resolve_combat_v2_authority_decision,
)
from app.services.tactical_room_cleanup import cleanup_room_terminal_state


logger = logging.getLogger(__name__)

ReconciliationStatus = Literal["reconciled", "noop", "not_recoverable"]


class CombatV2ReconciliationError(RuntimeError):
    """Raised when persisted Combat V2 authority data cannot be reconciled safely."""


@dataclass(frozen=True, slots=True)
class CombatV2RoomReconciliationResult:
    """Structured outcome for a room reconciliation attempt."""

    room_id: int
    status: ReconciliationStatus
    reason: str
    battle_uuid: str | None = None
    winner_team: str | None = None
    total_ticks: int | None = None
    total_events: int | None = None


@dataclass(frozen=True, slots=True)
class _CompletedCombatV2Package:
    battle: CombatV2Battle
    initial_state: InitialBattleState
    simulation_result: SimulationResult


class CombatV2ReconciliationService(BaseService):
    """Repair room-facing completion state from persisted Combat V2 authority data.

    Side-effect policy is intentionally narrow:
    - `reconcile_room_from_completed_combat_v2()` reconstructs `BattleResult` from
      persisted authoritative Combat V2 rows and writes `rewards={}` as an explicit
      placeholder. Trust, betting, and broadcasts are skipped.
    - `reconcile_room_cleanup_only()` only cleans terminal room state when a
      `BattleResult` already exists but room cleanup did not complete.
    """

    def __init__(self, session: AsyncSession):
        super().__init__(session)
        self.session = session

    async def reconcile_room_from_completed_combat_v2(
        self,
        room_id: int,
    ) -> CombatV2RoomReconciliationResult:
        """Repair a stuck simulating room from completed Combat V2 authoritative rows."""

        room = await self.session.get(BattleRoom, room_id)
        if room is None:
            await self._end_read_phase()
            raise CombatV2ReconciliationError(f"Battle room {room_id} is missing.")

        existing_result = await self._get_battle_result(room_id)
        if room.status == BattleRoomStatus.completed and existing_result is not None:
            await self._end_read_phase()
            return CombatV2RoomReconciliationResult(
                room_id=room_id,
                status="noop",
                reason="already_completed",
            )

        if existing_result is not None:
            await self._end_read_phase()
            return CombatV2RoomReconciliationResult(
                room_id=room_id,
                status="noop",
                reason="battle_result_exists",
            )

        if room.status != BattleRoomStatus.simulating:
            await self._end_read_phase()
            return CombatV2RoomReconciliationResult(
                room_id=room_id,
                status="not_recoverable",
                reason=f"room_not_simulating:{room.status.value}",
            )

        authority_decision = resolve_combat_v2_authority_decision(room_id)
        logger.info(
            "combat_v2.reconciliation_authority room_id=%s effective_mode=%s reason=%s fallback_allowed=%s",
            room_id,
            authority_decision.effective_mode.value,
            authority_decision.reason_code.value,
            authority_decision.fallback_allowed,
        )
        if authority_decision.effective_mode not in (
            CombatV2AuthorityMode.FULL_AUTHORITY,
            CombatV2AuthorityMode.AUTHORITY_WITH_LEGACY_FALLBACK,
        ):
            await self._end_read_phase()
            return CombatV2RoomReconciliationResult(
                room_id=room_id,
                status="not_recoverable",
                reason="authority_mode_not_recoverable",
            )

        try:
            completed_battle = await self._load_completed_battle(room_id)
            if completed_battle is None:
                await self._end_read_phase()
                return CombatV2RoomReconciliationResult(
                    room_id=room_id,
                    status="not_recoverable",
                    reason="completed_combat_v2_missing",
                )

            package = await self._load_completed_package(
                room_id=room_id,
                battle=completed_battle,
            )
        except Exception:
            await self._end_read_phase()
            raise

        await self._end_read_phase()

        async with self.session.begin():
            locked_room = (
                await self.session.execute(
                    select(BattleRoom)
                    .where(BattleRoom.id == room_id)
                    .with_for_update()
                )
            ).scalars().first()
            if locked_room is None:
                raise CombatV2ReconciliationError(
                    f"Battle room {room_id} disappeared during reconciliation."
                )

            existing_result = await self._get_battle_result(room_id)
            if locked_room.status == BattleRoomStatus.completed and existing_result is not None:
                return CombatV2RoomReconciliationResult(
                    room_id=room_id,
                    status="noop",
                    reason="already_completed",
                    battle_uuid=package.initial_state.battle_uuid,
                )

            if existing_result is not None:
                return CombatV2RoomReconciliationResult(
                    room_id=room_id,
                    status="noop",
                    reason="battle_result_exists",
                    battle_uuid=package.initial_state.battle_uuid,
                )

            if locked_room.status != BattleRoomStatus.simulating:
                return CombatV2RoomReconciliationResult(
                    room_id=room_id,
                    status="not_recoverable",
                    reason=f"room_not_simulating:{locked_room.status.value}",
                    battle_uuid=package.initial_state.battle_uuid,
                )

            planning_governance = {
                "team_a_captain_user_id": locked_room.team_a_captain_user_id,
                "team_b_captain_user_id": locked_room.team_b_captain_user_id,
                "team_a_plan_version": int(locked_room.team_a_plan_version or 1),
                "team_b_plan_version": int(locked_room.team_b_plan_version or 1),
            }

            projected = project_completed_battle_result(
                initial_state=package.initial_state,
                completed_result=package.simulation_result,
                hero_names=None,
                hero_team=None,
                team_directives={
                    "a": dict(package.initial_state.team_directives.get("a", {})),
                    "b": dict(package.initial_state.team_directives.get("b", {})),
                },
                planning_governance=planning_governance,
            )

            tactical_recap = build_tactical_recap(
                battle_log=list(projected.battle_log),
                winner_team=projected.winner_team,
                rounds_played=int(projected.rounds_done),
                team_directive_a=dict(projected.team_directive_a),
                team_directive_b=dict(projected.team_directive_b),
                hero_names=dict(projected.hero_names),
                hero_team=dict(projected.hero_team),
                tactical_markers=list(projected.tactical_markers),
                planning_governance=dict(projected.planning_governance),
            )
            placeholder_rewards: dict[str, object] = {}
            self._log_side_effects_skipped(
                room_id=room_id,
                winner_team=projected.winner_team,
            )

            self.session.add(
                BattleResult(
                    room_id=room_id,
                    winner_team=projected.winner_team,
                    battle_log=list(projected.battle_log),
                    tactical_recap=tactical_recap,
                    rewards=placeholder_rewards,
                )
            )
            await cleanup_room_terminal_state(
                self.session,
                locked_room,
                final_status=BattleRoomStatus.completed,
                reason="combat_v2_reconciled_from_completed",
            )

        logger.info(
            "combat_v2.reconciliation room_id=%s status=%s battle_uuid=%s winner_team=%s total_ticks=%s total_events=%s",
            room_id,
            "reconciled",
            package.initial_state.battle_uuid,
            package.simulation_result.winner_team,
            package.simulation_result.total_ticks,
            package.simulation_result.total_events,
        )
        return CombatV2RoomReconciliationResult(
            room_id=room_id,
            status="reconciled",
            reason="reconciled_from_completed_combat_v2",
            battle_uuid=package.initial_state.battle_uuid,
            winner_team=str(package.simulation_result.winner_team),
            total_ticks=int(package.simulation_result.total_ticks),
            total_events=int(package.simulation_result.total_events),
        )

    async def reconcile_room_cleanup_only(
        self,
        room_id: int,
    ) -> CombatV2RoomReconciliationResult:
        """Repair only room terminal cleanup when BattleResult already exists."""

        room = await self.session.get(BattleRoom, room_id)
        if room is None:
            await self._end_read_phase()
            raise CombatV2ReconciliationError(f"Battle room {room_id} is missing.")

        existing_result = await self._get_battle_result(room_id)
        if existing_result is None:
            await self._end_read_phase()
            return CombatV2RoomReconciliationResult(
                room_id=room_id,
                status="not_recoverable",
                reason="battle_result_missing",
            )

        needs_cleanup = await self._room_cleanup_needed(room)
        await self._end_read_phase()
        if not needs_cleanup:
            return CombatV2RoomReconciliationResult(
                room_id=room_id,
                status="noop",
                reason="already_completed",
            )

        async with self.session.begin():
            locked_room = (
                await self.session.execute(
                    select(BattleRoom)
                    .where(BattleRoom.id == room_id)
                    .with_for_update()
                )
            ).scalars().first()
            if locked_room is None:
                raise CombatV2ReconciliationError(
                    f"Battle room {room_id} disappeared during cleanup-only reconciliation."
                )

            existing_result = await self._get_battle_result(room_id)
            if existing_result is None:
                return CombatV2RoomReconciliationResult(
                    room_id=room_id,
                    status="not_recoverable",
                    reason="battle_result_missing",
                )

            if not await self._room_cleanup_needed(locked_room):
                return CombatV2RoomReconciliationResult(
                    room_id=room_id,
                    status="noop",
                    reason="already_completed",
                )

            await cleanup_room_terminal_state(
                self.session,
                locked_room,
                final_status=BattleRoomStatus.completed,
                reason="combat_v2_reconciled_cleanup_only",
            )

        logger.info(
            "combat_v2.reconciliation_cleanup_only room_id=%s status=%s",
            room_id,
            "reconciled",
        )
        return CombatV2RoomReconciliationResult(
            room_id=room_id,
            status="reconciled",
            reason="cleanup_only_reconciled",
        )

    async def _load_completed_battle(self, room_id: int) -> CombatV2Battle | None:
        result = await self.session.execute(
            select(CombatV2Battle)
            .where(
                CombatV2Battle.room_id == room_id,
                CombatV2Battle.status == "completed",
            )
            .order_by(CombatV2Battle.id)
        )
        battles = list(result.scalars().all())
        if not battles:
            return None
        if len(battles) > 1:
            raise CombatV2ReconciliationError(
                f"Room {room_id} has multiple completed Combat V2 battles; reconciliation is ambiguous."
            )
        return battles[0]

    async def _load_completed_package(
        self,
        *,
        room_id: int,
        battle: CombatV2Battle,
    ) -> _CompletedCombatV2Package:
        manifest_row = (
            await self.session.execute(
                select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle.id)
            )
        ).scalars().first()
        if manifest_row is None:
            raise CombatV2ReconciliationError(
                f"Completed Combat V2 battle for room {room_id} is missing its replay manifest."
            )

        try:
            manifest = ReplayManifest.model_validate(manifest_row.manifest_json)
        except ValidationError as exc:
            raise CombatV2ReconciliationError(
                f"Stored Combat V2 replay manifest for room {room_id} is invalid."
            ) from exc

        if manifest.room_id != room_id:
            raise CombatV2ReconciliationError(
                f"Stored Combat V2 replay manifest room_id mismatch for room {room_id}."
            )
        if manifest.summary.status != "completed":
            raise CombatV2ReconciliationError(
                f"Combat V2 replay manifest for room {room_id} is not completed."
            )

        compatibility = evaluate_manifest_compatibility(
            {
                "replay_schema_version": getattr(manifest_row, "replay_schema_version", None),
                "event_schema_version": getattr(manifest_row, "event_schema_version", None),
                "checkpoint_schema_version": getattr(manifest_row, "checkpoint_schema_version", None),
                "arena_schema_version": getattr(manifest_row, "arena_schema_version", None),
                "engine_version": getattr(manifest_row, "engine_version", None),
            },
            allow_legacy=False,
        )
        if not compatibility.ok:
            raise CombatV2ReconciliationError(
                f"Replay compatibility {compatibility.code.value} for room {room_id}: {compatibility.message}"
            )

        event_rows = list(
            (
                await self.session.execute(
                    select(CombatV2BattleEvent)
                    .where(CombatV2BattleEvent.battle_id == battle.id)
                    .order_by(CombatV2BattleEvent.seq)
                )
            ).scalars().all()
        )
        checkpoint_rows = list(
            (
                await self.session.execute(
                    select(CombatV2BattleCheckpoint)
                    .where(CombatV2BattleCheckpoint.battle_id == battle.id)
                    .order_by(CombatV2BattleCheckpoint.tick, CombatV2BattleCheckpoint.seq_after)
                )
            ).scalars().all()
        )
        if not checkpoint_rows:
            raise CombatV2ReconciliationError(
                f"Completed Combat V2 battle for room {room_id} is missing checkpoints."
            )

        simulation_result = self._build_simulation_result(
            battle=battle,
            manifest=manifest,
            event_rows=event_rows,
            checkpoint_rows=checkpoint_rows,
        )
        return _CompletedCombatV2Package(
            battle=battle,
            initial_state=manifest.initial_state,
            simulation_result=simulation_result,
        )

    def _build_simulation_result(
        self,
        *,
        battle: CombatV2Battle,
        manifest: ReplayManifest,
        event_rows: list[CombatV2BattleEvent],
        checkpoint_rows: list[CombatV2BattleCheckpoint],
    ) -> SimulationResult:
        final_checkpoint = checkpoint_rows[-1]
        checkpoint_kind = str((final_checkpoint.metadata_json or {}).get("checkpoint_kind") or "")
        if checkpoint_kind != "final":
            raise CombatV2ReconciliationError(
                f"Combat V2 completed battle {battle.battle_uuid} is missing a final checkpoint."
            )

        events = [self._build_event(manifest.battle_uuid, row) for row in event_rows]
        expected_seqs = list(range(len(events)))
        actual_seqs = [int(event.seq) for event in events]
        if actual_seqs != expected_seqs:
            raise CombatV2ReconciliationError(
                f"Combat V2 event stream for battle_uuid={battle.battle_uuid} is not contiguous."
            )

        total_events = int(manifest.summary.total_events)
        total_ticks = int(manifest.summary.total_ticks)
        battle_total_events = int(battle.total_events or 0)
        battle_total_ticks = int(battle.total_ticks or 0)
        final_tick = int(final_checkpoint.tick or 0)
        final_seq_after = int(final_checkpoint.seq_after or 0)

        if total_events != len(events) or total_events != battle_total_events or total_events != final_seq_after:
            raise CombatV2ReconciliationError(
                f"Combat V2 total_events mismatch for battle_uuid={battle.battle_uuid}."
            )
        if total_ticks != battle_total_ticks or total_ticks != final_tick:
            raise CombatV2ReconciliationError(
                f"Combat V2 total_ticks mismatch for battle_uuid={battle.battle_uuid}."
            )

        final_states = [dict(item) for item in list(final_checkpoint.combatant_states_json or [])]
        ordered_combatant_ids = []
        for state in final_states:
            combatant_id = state.get("combatant_id")
            if not isinstance(combatant_id, str) or not combatant_id:
                raise CombatV2ReconciliationError(
                    f"Combat V2 final checkpoint for battle_uuid={battle.battle_uuid} has an invalid combatant state."
                )
            ordered_combatant_ids.append(combatant_id)

        winner_team = manifest.summary.winner_team or battle.winner_team or (final_checkpoint.arena_state_json or {}).get("winner_team")
        if winner_team is None:
            raise CombatV2ReconciliationError(
                f"Combat V2 completed battle {battle.battle_uuid} is missing winner_team."
            )

        end_reason = self._end_reason(manifest, final_checkpoint)
        phase = str((final_checkpoint.arena_state_json or {}).get("phase") or "ENDED")

        return SimulationResult(
            battle_uuid=manifest.battle_uuid,
            winner_team=str(winner_team),
            end_reason=end_reason,
            total_ticks=total_ticks,
            total_events=total_events,
            phase=phase,
            ordered_combatant_ids=ordered_combatant_ids,
            surviving_combatant_ids={
                "a": list(manifest.summary.team_a_survivor_ids),
                "b": list(manifest.summary.team_b_survivor_ids),
            },
            final_combatant_states=final_states,
            events=events,
        )

    def _build_event(self, battle_uuid: str, row: CombatV2BattleEvent) -> BattleEvent:
        try:
            event_type = CombatV2EventType(str(row.event_type))
        except ValueError as exc:
            raise CombatV2ReconciliationError(
                f"Persisted Combat V2 event_type={row.event_type!r} is invalid for battle_uuid={battle_uuid}."
            ) from exc

        return BattleEvent(
            schema_version=int(getattr(row, "event_schema_version", 1) or 1),
            battle_uuid=battle_uuid,
            seq=int(row.seq),
            tick=int(row.tick),
            time_ms=int(row.time_ms),
            phase=str(row.phase),
            event_type=event_type,
            actor_combatant_id=row.actor_combatant_id,
            target_ids=[str(value) for value in list(row.target_ids_json or [])],
            position_x_cm=row.position_x_cm,
            position_z_cm=row.position_z_cm,
            facing_deg=row.facing_deg,
            importance=int(row.importance or 0),
            cinematic_tags=[str(value) for value in list(row.cinematic_tags_json or [])],
            presentation_hints=dict(row.presentation_hints_json or {}),
            payload=dict(row.payload_json or {}),
        )

    def _end_reason(
        self,
        manifest: ReplayManifest,
        final_checkpoint: CombatV2BattleCheckpoint,
    ) -> str:
        for note in list(manifest.summary.notes or []):
            if isinstance(note, str) and note.startswith("end_reason:"):
                value = note.split(":", 1)[1].strip()
                if value:
                    return value

        metadata = dict(final_checkpoint.metadata_json or {})
        end_reason = metadata.get("end_reason")
        if isinstance(end_reason, str) and end_reason:
            return end_reason

        raise CombatV2ReconciliationError(
            f"Combat V2 completed battle {manifest.battle_uuid} is missing end_reason."
        )

    async def _get_battle_result(self, room_id: int) -> BattleResult | None:
        return (
            await self.session.execute(
                select(BattleResult).where(BattleResult.room_id == room_id)
            )
        ).scalars().first()

    async def _room_cleanup_needed(self, room: BattleRoom) -> bool:
        if room.status != BattleRoomStatus.completed:
            return True
        if list(room.team_a_hero_ids or []) or list(room.team_b_hero_ids or []):
            return True
        if list(room.ready_a or []) or list(room.ready_b or []):
            return True
        if room.planning_ends_at is not None:
            return True
        return await self._room_has_orders(int(room.id))

    async def _room_has_orders(self, room_id: int) -> bool:
        return bool(
            (
                await self.session.execute(
                    select(HeroOrder.id)
                    .where(HeroOrder.room_id == room_id)
                    .limit(1)
                )
            ).scalars().first()
        )

    def _log_side_effects_skipped(
        self,
        *,
        room_id: int,
        winner_team: str,
    ) -> None:
        logger.info(
            "combat_v2.reconciliation_side_effects_skipped room_id=%s winner_team=%s "
            "rewards={} trust=skipped betting=skipped broadcasts=skipped",
            room_id,
            winner_team,
        )

    async def _end_read_phase(self) -> None:
        if self.session.in_transaction():
            await self.session.rollback()


__all__ = [
    "CombatV2ReconciliationError",
    "CombatV2ReconciliationService",
    "CombatV2RoomReconciliationResult",
]
