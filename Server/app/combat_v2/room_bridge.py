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
        arena_id: str | None = None,
        tick_rate: int = 10,
    ) -> ReplayManifest:
        """Prepare and persist the authoritative Combat V2 initial state."""

        from sqlalchemy import select
        from app.database.models.battle_room import BattleRoom
        from app.services.physical_loadout import capture_sources
        from app.services.combat_v2.profile_binding import pin, PVP_LEGACY
        from app.services.item_commands import ItemCommand

        builder = CombatSnapshotBuilder(
            self.session,
            arena_id=arena_id,
            tick_rate=tick_rate,
        )
        # This is the non-queued path. The queued bridge has its own durable
        # job payload. Never attach private custody to a public manifest.
        roster = (await self.session.execute(select(
            BattleRoom.team_a_hero_ids, BattleRoom.team_b_hero_ids
        ).where(BattleRoom.id == room_id).with_for_update())).one_or_none()
        sources = await capture_sources(self.session, [*roster[0], *roster[1]]) if roster else []
        initial_state = await builder.build_room_battle_snapshot(room_id)
        await pin(self.session, sources, builder.profile_heroes, initial_state.participants,
                  initial_state.mode, PVP_LEGACY, binding=initial_state.battle_uuid)
        manifest = self._build_prepared_manifest(initial_state)
        await CombatV2PersistenceService(self.session).create_prepared_battle_package(
            initial_state=initial_state,
            manifest=manifest,
        )
        for source in sources:
            intent = f"{initial_state.battle_uuid}:{source['hero_id']}"
            receipt = ItemCommand(self.session, source["owner_id"], "locked_profile_v1", intent,
                                  [room_id, initial_state.snapshot_checksum, source["owner_epoch"]])
            if await receipt.prior() is None:
                await receipt.save(source, effect=None, notify=False)
        return manifest

    def _build_prepared_manifest(self, initial_state: InitialBattleState) -> ReplayManifest:
        summary = BattleSummary(
            schema_version=initial_state.replay_schema_version,
            battle_uuid=initial_state.battle_uuid,
            status="prepared",
            total_ticks=0,
            total_events=0,
        )
        return ReplayManifest(
            combat_profile=initial_state.combat_profile,
            required_capabilities=initial_state.required_capabilities,
            anatomy_version=initial_state.anatomy_version,
            schema_version=initial_state.replay_schema_version,
            battle_uuid=initial_state.battle_uuid,
            room_id=initial_state.room_id,
            mode=initial_state.mode,
            arena_id=initial_state.arena_id,
            arena_version=initial_state.arena_version,
            arena_checksum=initial_state.arena_checksum,
            sim_version=initial_state.sim_version,
            engine_version=initial_state.engine_version,
            event_schema_version=initial_state.event_schema_version,
            replay_schema_version=initial_state.replay_schema_version,
            checkpoint_schema_version=initial_state.checkpoint_schema_version,
            arena_schema_version=initial_state.arena_schema_version,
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
