"""Combat V2 shadow dual-run comparison helper."""

from __future__ import annotations

from dataclasses import dataclass
import logging

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.database.models.combat_v2 import CombatV2Battle, CombatV2ReplayManifest
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.simulation_kernel import (
    CombatV2SimulationKernel,
    SimulationResult,
)
from app.services.combat_v2.simulation_persistence import (
    CombatV2SimulationPersistenceService,
)


logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class LegacyBattleCompareSummary:
    """Minimal legacy-authoritative summary used for dual-run comparison."""

    winner_team: str | None
    battle_log_length: int = 0


@dataclass(frozen=True, slots=True)
class CombatV2DualRunCompareResult:
    """Structured dual-run outcome returned to the room router."""

    room_id: int
    battle_uuid: str | None
    attempted: bool
    persisted_completed: bool
    compare_match: bool | None
    mismatch_fields: list[str]
    legacy_winner_team: str | None
    combat_v2_winner_team: str | None
    combat_v2_total_ticks: int | None
    combat_v2_total_events: int | None
    legacy_battle_log_length: int
    error: str | None = None


class CombatV2DualRunCompareService:
    """Run a shadow Combat V2 comparison without affecting room authority."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def run_for_room(
        self,
        *,
        room_id: int,
        legacy_winner_team: str | None,
        legacy_battle_log_length: int,
    ) -> CombatV2DualRunCompareResult:
        """Run Combat V2 shadow comparison for a room and never raise to the caller."""

        legacy_summary = LegacyBattleCompareSummary(
            winner_team=str(legacy_winner_team) if legacy_winner_team is not None else None,
            battle_log_length=max(0, int(legacy_battle_log_length or 0)),
        )
        battle_uuid: str | None = None
        attempted = False
        try:
            prepared = await self._load_prepared_initial_state(room_id)
            if prepared is None:
                return self._error_result(
                    room_id=room_id,
                    battle_uuid=None,
                    attempted=False,
                    persisted_completed=False,
                    legacy_summary=legacy_summary,
                    error="prepared_manifest_missing",
                )

            battle_uuid, initial_state = prepared
            attempted = True
            simulation_result, persisted_completed = await self._run_shadow_battle(initial_state)
            return self._compare(
                room_id=room_id,
                battle_uuid=battle_uuid,
                legacy_summary=legacy_summary,
                simulation_result=simulation_result,
                persisted_completed=persisted_completed,
            )
        except Exception as exc:
            logger.exception("combat_v2.dual_run_compare_failed room_id=%s", room_id)
            return self._error_result(
                room_id=room_id,
                battle_uuid=battle_uuid,
                attempted=attempted,
                persisted_completed=False,
                legacy_summary=legacy_summary,
                error=f"{type(exc).__name__}:{exc}",
            )

    async def _load_prepared_initial_state(
        self,
        room_id: int,
    ) -> tuple[str, InitialBattleState] | None:
        result = await self.session.execute(
            select(CombatV2ReplayManifest)
            .join(CombatV2Battle, CombatV2Battle.id == CombatV2ReplayManifest.battle_id)
            .where(CombatV2Battle.room_id == room_id)
            .order_by(CombatV2ReplayManifest.id.desc())
        )
        row = result.scalars().first()
        if row is None:
            return None
        try:
            initial_state = InitialBattleState.model_validate(row.initial_state_json)
        except ValidationError as exc:
            raise RuntimeError("invalid_initial_state_json") from exc
        return row.battle_uuid, initial_state

    async def _run_shadow_battle(
        self,
        initial_state: InitialBattleState,
    ) -> tuple[SimulationResult, bool]:
        if settings.COMBAT_V2_DUAL_RUN_PERSIST_COMPLETED:
            completed_result = await CombatV2SimulationPersistenceService(self.session).run_and_persist(
                initial_state,
            )
            return completed_result.simulation_result, True
        return CombatV2SimulationKernel().run_battle(initial_state), False

    def _compare(
        self,
        *,
        room_id: int,
        battle_uuid: str,
        legacy_summary: LegacyBattleCompareSummary,
        simulation_result: SimulationResult,
        persisted_completed: bool,
    ) -> CombatV2DualRunCompareResult:
        mismatch_fields: list[str] = []
        if legacy_summary.winner_team != str(simulation_result.winner_team):
            mismatch_fields.append("winner_team")

        return CombatV2DualRunCompareResult(
            room_id=room_id,
            battle_uuid=battle_uuid,
            attempted=True,
            persisted_completed=persisted_completed,
            compare_match=(len(mismatch_fields) == 0),
            mismatch_fields=mismatch_fields,
            legacy_winner_team=legacy_summary.winner_team,
            combat_v2_winner_team=str(simulation_result.winner_team),
            combat_v2_total_ticks=int(simulation_result.total_ticks),
            combat_v2_total_events=int(simulation_result.total_events),
            legacy_battle_log_length=legacy_summary.battle_log_length,
        )

    def _error_result(
        self,
        *,
        room_id: int,
        battle_uuid: str | None,
        attempted: bool,
        persisted_completed: bool,
        legacy_summary: LegacyBattleCompareSummary,
        error: str,
    ) -> CombatV2DualRunCompareResult:
        return CombatV2DualRunCompareResult(
            room_id=room_id,
            battle_uuid=battle_uuid,
            attempted=attempted,
            persisted_completed=persisted_completed,
            compare_match=None,
            mismatch_fields=[],
            legacy_winner_team=legacy_summary.winner_team,
            combat_v2_winner_team=None,
            combat_v2_total_ticks=None,
            combat_v2_total_events=None,
            legacy_battle_log_length=legacy_summary.battle_log_length,
            error=error,
        )


__all__ = [
    "CombatV2DualRunCompareResult",
    "CombatV2DualRunCompareService",
    "LegacyBattleCompareSummary",
]
