"""Combat V2 prepared-state shadow-mode integration boundary."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.schemas.combat_v2_replay import BattleSummary, InitialBattleState, ReplayManifest
from app.services.combat_v2.persistence_service import CombatV2PersistenceService
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder


class CombatV2RoomBridge:
    """Build and persist Combat V2 prepared-state artifacts for a tactical room."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def prepare_room_battle(
        self,
        room_id: int,
        *,
        arena_id: str = "arena_skirmish_v2",
        tick_rate: int = 10,
    ) -> ReplayManifest:
        """Prepare and persist the authoritative Combat V2 initial state."""

        initial_state = await CombatSnapshotBuilder(
            self.session,
            arena_id=arena_id,
            tick_rate=tick_rate,
        ).build_room_battle_snapshot(room_id)
        manifest = self._build_prepared_manifest(initial_state)
        await CombatV2PersistenceService(self.session).create_prepared_battle_package(
            initial_state=initial_state,
            manifest=manifest,
        )
        return manifest

    def _build_prepared_manifest(self, initial_state: InitialBattleState) -> ReplayManifest:
        summary = BattleSummary(
            battle_uuid=initial_state.battle_uuid,
            status="prepared",
            total_ticks=0,
            total_events=0,
        )
        return ReplayManifest(
            battle_uuid=initial_state.battle_uuid,
            room_id=initial_state.room_id,
            mode=initial_state.mode,
            arena_id=initial_state.arena_id,
            arena_version=initial_state.arena_version,
            arena_checksum=initial_state.arena_checksum,
            sim_version=initial_state.sim_version,
            event_schema_version=initial_state.event_schema_version,
            tick_rate=initial_state.tick_rate,
            seed_fingerprint=initial_state.seed_fingerprint,
            snapshot_checksum=initial_state.snapshot_checksum,
            initial_state=initial_state,
            summary=summary,
            event_count=0,
            checkpoint_ticks=[],
            presentation_defaults={},
        )


__all__ = ["CombatV2RoomBridge"]
