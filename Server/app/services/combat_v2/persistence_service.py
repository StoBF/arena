"""Combat V2 prepared-state persistence service."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.database.models.combat_v2 import (
    CombatV2Battle,
    CombatV2BattleCheckpoint,
    CombatV2BattleEvent,
    CombatV2BattleParticipant,
    CombatV2ReplayManifest,
)
from app.schemas.combat_v2_events import BattleEvent
from app.schemas.combat_v2_replay import (
    BattleSummary,
    InitialBattleState,
    ReplayCheckpoint,
    ReplayManifest,
)
from app.services.base_service import BaseService
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.arena.arena_loader import validate_arena_identity
from app.services.combat_v2.replay_versioning import (
    CURRENT_CHECKPOINT_SCHEMA_VERSION,
    CURRENT_ENGINE_VERSION,
    CURRENT_EVENT_SCHEMA_VERSION,
    validate_event_payload,
)


class CombatV2PersistenceError(RuntimeError):
    """Base persistence-layer error for Combat V2."""


class CombatV2DuplicateBattleError(CombatV2PersistenceError):
    """Raised when a prepared battle already exists for a battle UUID."""


class CombatV2ConsistencyError(CombatV2PersistenceError):
    """Raised when persisted inputs disagree with each other."""


@dataclass(frozen=True, slots=True)
class PreparedBattlePackageResult:
    """Persisted prepared-state bundle returned by the package writer."""

    battle: CombatV2Battle
    participants: list[CombatV2BattleParticipant]
    replay_manifest: CombatV2ReplayManifest


class CombatV2PersistenceService(BaseService):
    """Persist Combat V2 prepared-state artifacts and future event payloads."""

    def __init__(self, session: AsyncSession):
        super().__init__(session)
        self.session: AsyncSession = session

    async def create_prepared_battle(
        self,
        *,
        initial_state: InitialBattleState,
        summary: BattleSummary | None = None,
    ) -> CombatV2Battle:
        """Write the authoritative prepared battle row and flush it."""

        summary_obj = summary or BattleSummary(
            schema_version=initial_state.replay_schema_version,
            battle_uuid=initial_state.battle_uuid,
            status="prepared",
        )
        self._validate_summary_matches_initial_state(
            initial_state=initial_state,
            summary=summary_obj,
        )

        existing = await self._get_battle_by_uuid(initial_state.battle_uuid)
        if existing is not None:
            raise CombatV2DuplicateBattleError(
                f"Combat V2 battle_uuid={initial_state.battle_uuid} already exists."
            )

        battle = CombatV2Battle(
            battle_uuid=initial_state.battle_uuid,
            room_id=initial_state.room_id,
            mode=initial_state.mode,
            arena_id=initial_state.arena_id,
            status=summary_obj.status,
            sim_version=initial_state.sim_version,
            engine_version=initial_state.engine_version or CURRENT_ENGINE_VERSION,
            event_schema_version=initial_state.event_schema_version,
            replay_schema_version=initial_state.replay_schema_version,
            checkpoint_schema_version=initial_state.checkpoint_schema_version,
            arena_schema_version=initial_state.arena_schema_version,
            arena_checksum=initial_state.arena_checksum,
            tick_rate=initial_state.tick_rate,
            seed_fingerprint=initial_state.seed_fingerprint,
            snapshot_checksum=initial_state.snapshot_checksum,
            winner_team=summary_obj.winner_team,
            total_ticks=summary_obj.total_ticks,
            total_events=summary_obj.total_events,
            summary_json=summary_obj.model_dump(mode="json"),
        )
        self.session.add(battle)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise CombatV2DuplicateBattleError(
                f"Combat V2 battle_uuid={initial_state.battle_uuid} could not be inserted."
            ) from exc
        return battle

    async def create_participants(
        self,
        *,
        battle: CombatV2Battle,
        participants: Sequence[CombatantSnapshot],
    ) -> list[CombatV2BattleParticipant]:
        """Write immutable participant snapshots for a prepared battle."""

        rows: list[CombatV2BattleParticipant] = []
        for snapshot in self._ordered_participants(participants):
            row = CombatV2BattleParticipant(
                battle_id=battle.id,
                combatant_id=snapshot.combatant_id,
                hero_id=snapshot.hero_id,
                user_id=snapshot.user_id,
                team_id=snapshot.team_id,
                slot_index=snapshot.slot_index,
                display_name=snapshot.display_name,
                primary_role=snapshot.primary_role,
                secondary_role=snapshot.secondary_role,
                spawn_x_cm=snapshot.spawn_x_cm,
                spawn_z_cm=snapshot.spawn_z_cm,
                spawn_facing_deg=snapshot.spawn_facing_deg,
                snapshot_json=snapshot.model_dump(mode="json"),
            )
            self.session.add(row)
            rows.append(row)
        if rows:
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise CombatV2PersistenceError(
                    f"Combat V2 participants for battle_uuid={battle.battle_uuid} could not be inserted."
                ) from exc
        return rows

    async def create_replay_manifest(
        self,
        *,
        battle: CombatV2Battle,
        manifest: ReplayManifest,
    ) -> CombatV2ReplayManifest:
        """Write the replay manifest and embedded initial-state payload."""

        self._validate_manifest_matches_battle(
            battle=battle,
            manifest=manifest,
        )

        existing = await self._get_replay_manifest_by_battle_id(int(battle.id))
        if existing is not None:
            raise CombatV2PersistenceError(
                f"Combat V2 replay manifest already exists for battle_uuid={battle.battle_uuid}."
            )

        row = CombatV2ReplayManifest(
            battle_id=battle.id,
            battle_uuid=manifest.battle_uuid,
            room_id=manifest.room_id,
            schema_version=manifest.schema_version,
            replay_schema_version=manifest.replay_schema_version,
            event_schema_version=manifest.event_schema_version,
            checkpoint_schema_version=manifest.checkpoint_schema_version,
            engine_version=manifest.engine_version,
            arena_schema_version=manifest.arena_schema_version,
            arena_checksum=manifest.arena_checksum,
            initial_state_json=manifest.initial_state.model_dump(mode="json"),
            manifest_json=manifest.model_dump(mode="json"),
            presentation_defaults_json=dict(manifest.presentation_defaults),
        )
        self.session.add(row)
        try:
            await self.session.flush()
        except IntegrityError as exc:
            raise CombatV2PersistenceError(
                f"Combat V2 replay manifest for battle_uuid={battle.battle_uuid} could not be inserted."
            ) from exc
        return row

    async def create_prepared_battle_package(
        self,
        *,
        initial_state: InitialBattleState,
        manifest: ReplayManifest,
    ) -> PreparedBattlePackageResult:
        """Persist the Phase 1 prepared-state package in one transaction boundary."""

        self._validate_prepared_manifest(initial_state=initial_state, manifest=manifest)

        validate_arena_identity(
            arena_id=initial_state.arena_id,
            arena_version=initial_state.arena_version,
            arena_checksum=initial_state.arena_checksum,
        )
        async with self._txn():
            battle = await self.create_prepared_battle(
                initial_state=initial_state,
                summary=manifest.summary,
            )
            participants = await self.create_participants(
                battle=battle,
                participants=initial_state.participants,
            )
            replay_manifest = await self.create_replay_manifest(
                battle=battle,
                manifest=manifest,
            )
        return PreparedBattlePackageResult(
            battle=battle,
            participants=participants,
            replay_manifest=replay_manifest,
        )

    async def create_events(
        self,
        *,
        battle: CombatV2Battle,
        events: Sequence[BattleEvent],
    ) -> list[CombatV2BattleEvent]:
        """Persist authoritative battle events for later simulator phases."""

        from app.services.combat_v2.hp_link_runtime import reject_experimental_result
        reject_experimental_result(events)
        from app.services.combat_v2.replay_versioning import validate_traversal_declaration, validate_traversal_manifest_for_battle
        declaration = validate_traversal_declaration({}, events=events)
        if not declaration.ok:
            stored = await self.get_replay_manifest_by_battle_id(int(battle.id))
            declaration = validate_traversal_declaration(
                stored.manifest_json if stored is not None else {}, events=events)
            if not declaration.ok:
                raise CombatV2ConsistencyError(declaration.message)
            identity = validate_traversal_manifest_for_battle(stored.manifest_json, battle)
            if not identity.ok:
                raise CombatV2ConsistencyError(identity.message)
        # Validate the complete batch before writing any row. Do not relabel a
        # legacy event as v2 merely because its battle column says v2.
        for event in events:
            if event.schema_version != battle.event_schema_version:
                raise CombatV2ConsistencyError("Event schema does not match battle contract.")
            if event.schema_version == 2:
                BattleEvent.model_validate(event.model_dump())
        rows: list[CombatV2BattleEvent] = []
        for event in sorted(events, key=lambda item: item.sort_key):
            payload_decision = validate_event_payload(
                str(event.event_type.value if hasattr(event.event_type, "value") else event.event_type),
                event.payload,
            )
            if not payload_decision.ok:
                raise CombatV2ConsistencyError(
                    f"{payload_decision.code.value}: {payload_decision.message}"
                )
            primary_target = event.target_ids[0] if event.target_ids else None
            row = CombatV2BattleEvent(
                battle_id=battle.id,
                seq=event.seq,
                tick=event.tick,
                time_ms=event.time_ms,
                phase=event.phase,
                event_type=event.event_type.value,
                event_schema_version=int(battle.event_schema_version or CURRENT_EVENT_SCHEMA_VERSION),
                actor_combatant_id=event.actor_combatant_id,
                primary_target_combatant_id=primary_target,
                position_x_cm=event.position_x_cm,
                position_z_cm=event.position_z_cm,
                facing_deg=event.facing_deg,
                importance=event.importance,
                target_ids_json=list(event.target_ids),
                cinematic_tags_json=list(event.cinematic_tags),
                presentation_hints_json=dict(event.presentation_hints),
                payload_json=dict(event.payload),
            )
            self.session.add(row)
            rows.append(row)
        if rows:
            max_seq = max(int(event.seq) for event in events)
            max_tick = max(int(event.tick) for event in events)
            battle.total_events = max(int(battle.total_events or 0), max_seq + 1)
            battle.total_ticks = max(int(battle.total_ticks or 0), max_tick)
            if isinstance(battle.summary_json, dict):
                summary_json = dict(battle.summary_json)
                summary_json["total_events"] = int(battle.total_events or 0)
                summary_json["total_ticks"] = int(battle.total_ticks or 0)
                battle.summary_json = summary_json
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise CombatV2PersistenceError(
                    f"Combat V2 events for battle_uuid={battle.battle_uuid} could not be inserted."
                ) from exc
        return rows

    async def create_checkpoints(
        self,
        *,
        battle: CombatV2Battle,
        checkpoints: Sequence[ReplayCheckpoint],
    ) -> list[CombatV2BattleCheckpoint]:
        """Persist replay checkpoints for later simulator phases."""

        from app.services.combat_v2.replay_versioning import validate_traversal_declaration, validate_traversal_manifest_for_battle
        declaration = validate_traversal_declaration({}, checkpoints=checkpoints)
        if not declaration.ok:
            stored = await self.get_replay_manifest_by_battle_id(int(battle.id))
            declaration = validate_traversal_declaration(
                stored.manifest_json if stored is not None else {}, checkpoints=checkpoints)
            if not declaration.ok:
                raise CombatV2ConsistencyError(declaration.message)
            identity = validate_traversal_manifest_for_battle(stored.manifest_json, battle)
            if not identity.ok:
                raise CombatV2ConsistencyError(identity.message)
        for checkpoint in checkpoints:
            if checkpoint.checkpoint_schema_version != battle.checkpoint_schema_version:
                raise CombatV2ConsistencyError("Checkpoint schema does not match battle contract.")
            if checkpoint.checkpoint_schema_version == 2:
                ReplayCheckpoint.model_validate(checkpoint.model_dump())
        if checkpoints and battle.checkpoint_schema_version == 2:
            roster = set((await self.session.scalars(select(CombatV2BattleParticipant.combatant_id).where(
                CombatV2BattleParticipant.battle_id == battle.id))).all())
            for checkpoint in checkpoints:
                ids = [row.get("combatant_id") for row in checkpoint.combatant_states]
                if set(ids) != roster or len(ids) != len(roster):
                    raise CombatV2ConsistencyError("Incomplete or duplicated checkpoint roster.")
        rows: list[CombatV2BattleCheckpoint] = []
        for checkpoint in sorted(checkpoints, key=lambda item: (item.tick, item.seq_after)):
            row = CombatV2BattleCheckpoint(
                battle_id=battle.id,
                tick=checkpoint.tick,
                seq_after=checkpoint.seq_after,
                checkpoint_schema_version=int(
                    checkpoint.checkpoint_schema_version or CURRENT_CHECKPOINT_SCHEMA_VERSION
                ),
                combatant_states_json=list(checkpoint.combatant_states),
                arena_state_json=dict(checkpoint.arena_state),
                metadata_json=dict(checkpoint.metadata),
            )
            self.session.add(row)
            rows.append(row)
        if rows:
            try:
                await self.session.flush()
            except IntegrityError as exc:
                raise CombatV2PersistenceError(
                    f"Combat V2 checkpoints for battle_uuid={battle.battle_uuid} could not be inserted."
                ) from exc
        return rows

    async def get_battle_by_uuid(self, battle_uuid: str) -> CombatV2Battle | None:
        """Return a persisted battle row by UUID."""

        return await self._get_battle_by_uuid(battle_uuid)

    async def get_replay_manifest_by_battle_id(
        self,
        battle_id: int,
    ) -> CombatV2ReplayManifest | None:
        """Return the replay manifest row for a persisted battle."""

        return await self._get_replay_manifest_by_battle_id(battle_id)

    async def update_battle_completion(
        self,
        *,
        battle: CombatV2Battle,
        summary: BattleSummary,
    ) -> CombatV2Battle:
        """Update the authoritative battle row to a completed-state summary."""

        if summary.battle_uuid != battle.battle_uuid:
            raise CombatV2ConsistencyError(
                "BattleSummary.battle_uuid does not match CombatV2Battle.battle_uuid."
            )

        battle.status = summary.status
        battle.winner_team = summary.winner_team
        battle.total_ticks = int(summary.total_ticks)
        battle.total_events = int(summary.total_events)
        battle.summary_json = summary.model_dump(mode="json")
        await self.session.flush()
        return battle

    async def update_replay_manifest(
        self,
        *,
        battle: CombatV2Battle,
        manifest: ReplayManifest,
    ) -> CombatV2ReplayManifest:
        """Replace the persisted replay manifest with a completed-state manifest."""

        self._validate_manifest_matches_battle(
            battle=battle,
            manifest=manifest,
        )

        row = await self._get_replay_manifest_by_battle_id(int(battle.id))
        if row is None:
            raise CombatV2PersistenceError(
                f"Combat V2 replay manifest is missing for battle_uuid={battle.battle_uuid}."
            )

        row.schema_version = int(manifest.schema_version)
        row.replay_schema_version = int(manifest.replay_schema_version)
        row.event_schema_version = int(manifest.event_schema_version)
        row.checkpoint_schema_version = int(manifest.checkpoint_schema_version)
        row.engine_version = str(manifest.engine_version)
        row.arena_schema_version = int(manifest.arena_schema_version)
        row.arena_checksum = str(manifest.arena_checksum)
        row.room_id = manifest.room_id
        row.initial_state_json = manifest.initial_state.model_dump(mode="json")
        row.manifest_json = manifest.model_dump(mode="json")
        row.presentation_defaults_json = dict(manifest.presentation_defaults)
        await self.session.flush()
        return row

    async def _get_battle_by_uuid(self, battle_uuid: str) -> CombatV2Battle | None:
        result = await self.session.execute(
            select(CombatV2Battle).where(CombatV2Battle.battle_uuid == battle_uuid)
        )
        return result.scalars().first()

    async def _get_replay_manifest_by_battle_id(self, battle_id: int) -> CombatV2ReplayManifest | None:
        result = await self.session.execute(
            select(CombatV2ReplayManifest).where(CombatV2ReplayManifest.battle_id == battle_id)
        )
        return result.scalars().first()

    def _validate_summary_matches_initial_state(
        self,
        *,
        initial_state: InitialBattleState,
        summary: BattleSummary,
    ) -> None:
        if summary.battle_uuid != initial_state.battle_uuid:
            raise CombatV2ConsistencyError(
                "BattleSummary.battle_uuid does not match InitialBattleState.battle_uuid."
            )

    def _validate_manifest_matches_battle(
        self,
        *,
        battle: CombatV2Battle,
        manifest: ReplayManifest,
    ) -> None:
        if manifest.battle_uuid != battle.battle_uuid:
            raise CombatV2ConsistencyError(
                "ReplayManifest.battle_uuid does not match CombatV2Battle.battle_uuid."
            )
        if manifest.initial_state.battle_uuid != battle.battle_uuid:
            raise CombatV2ConsistencyError(
                "ReplayManifest.initial_state.battle_uuid does not match CombatV2Battle.battle_uuid."
            )
        if manifest.snapshot_checksum != battle.snapshot_checksum:
            raise CombatV2ConsistencyError(
                "ReplayManifest.snapshot_checksum does not match CombatV2Battle.snapshot_checksum."
            )
        if manifest.seed_fingerprint != battle.seed_fingerprint:
            raise CombatV2ConsistencyError(
                "ReplayManifest.seed_fingerprint does not match CombatV2Battle.seed_fingerprint."
            )
        if manifest.arena_id != battle.arena_id:
            raise CombatV2ConsistencyError(
                "ReplayManifest.arena_id does not match CombatV2Battle.arena_id."
            )
        if manifest.arena_version != manifest.initial_state.arena_version:
            raise CombatV2ConsistencyError(
                "ReplayManifest.arena_version does not match InitialBattleState.arena_version."
            )
        if manifest.arena_checksum != manifest.initial_state.arena_checksum:
            raise CombatV2ConsistencyError(
                "ReplayManifest.arena_checksum does not match InitialBattleState.arena_checksum."
            )
        if manifest.replay_schema_version != battle.replay_schema_version:
            raise CombatV2ConsistencyError(
                "ReplayManifest.replay_schema_version does not match CombatV2Battle.replay_schema_version."
            )
        if manifest.event_schema_version != battle.event_schema_version:
            raise CombatV2ConsistencyError(
                "ReplayManifest.event_schema_version does not match CombatV2Battle.event_schema_version."
            )
        if manifest.checkpoint_schema_version != battle.checkpoint_schema_version:
            raise CombatV2ConsistencyError(
                "ReplayManifest.checkpoint_schema_version does not match CombatV2Battle.checkpoint_schema_version."
            )
        if manifest.arena_schema_version != battle.arena_schema_version:
            raise CombatV2ConsistencyError(
                "ReplayManifest.arena_schema_version does not match CombatV2Battle.arena_schema_version."
            )
        if manifest.engine_version != battle.engine_version:
            raise CombatV2ConsistencyError(
                "ReplayManifest.engine_version does not match CombatV2Battle.engine_version."
            )

    def _validate_prepared_manifest(
        self,
        *,
        initial_state: InitialBattleState,
        manifest: ReplayManifest,
    ) -> None:
        if manifest.battle_uuid != initial_state.battle_uuid:
            raise CombatV2ConsistencyError(
                "ReplayManifest.battle_uuid does not match InitialBattleState.battle_uuid."
            )
        if manifest.initial_state.model_dump(mode="json") != initial_state.model_dump(mode="json"):
            raise CombatV2ConsistencyError(
                "ReplayManifest.initial_state does not exactly match the provided InitialBattleState."
            )
        if manifest.arena_id != initial_state.arena_id:
            raise CombatV2ConsistencyError(
                "ReplayManifest.arena_id does not match InitialBattleState.arena_id."
            )
        if manifest.arena_version != initial_state.arena_version:
            raise CombatV2ConsistencyError(
                "ReplayManifest.arena_version does not match InitialBattleState.arena_version."
            )
        if manifest.arena_checksum != initial_state.arena_checksum:
            raise CombatV2ConsistencyError(
                "ReplayManifest.arena_checksum does not match InitialBattleState.arena_checksum."
            )
        for field in (
            "replay_schema_version",
            "event_schema_version",
            "checkpoint_schema_version",
            "arena_schema_version",
            "engine_version",
        ):
            if getattr(manifest, field) != getattr(initial_state, field):
                raise CombatV2ConsistencyError(
                    f"ReplayManifest.{field} does not match InitialBattleState.{field}."
                )
        if manifest.summary.battle_uuid != initial_state.battle_uuid:
            raise CombatV2ConsistencyError(
                "ReplayManifest.summary.battle_uuid does not match InitialBattleState.battle_uuid."
            )
        if manifest.summary.status != "prepared":
            raise CombatV2ConsistencyError(
                "Phase 1 prepared-state persistence requires ReplayManifest.summary.status='prepared'."
            )
        if manifest.summary.total_ticks != 0 or manifest.summary.total_events != 0:
            raise CombatV2ConsistencyError(
                "Phase 1 prepared-state persistence requires zero ticks and zero events."
            )
        if manifest.event_count != 0:
            raise CombatV2ConsistencyError(
                "Phase 1 prepared-state persistence requires ReplayManifest.event_count=0."
            )
        if manifest.checkpoint_ticks:
            raise CombatV2ConsistencyError(
                "Phase 1 prepared-state persistence requires ReplayManifest.checkpoint_ticks=[]."
            )

    def _ordered_participants(
        self,
        participants: Sequence[CombatantSnapshot],
    ) -> list[CombatantSnapshot]:
        return sorted(
            participants,
            key=lambda item: (
                item.team_id,
                item.slot_index,
                item.combatant_id,
            ),
        )


__all__ = [
    "CombatV2ConsistencyError",
    "CombatV2DuplicateBattleError",
    "CombatV2PersistenceError",
    "CombatV2PersistenceService",
    "PreparedBattlePackageResult",
]
