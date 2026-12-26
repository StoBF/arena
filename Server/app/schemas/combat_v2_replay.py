"""Immutable replay and battle-start schemas for Combat V2."""

from __future__ import annotations

from typing import Any, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.combat_v2_events import COMBAT_V2_EVENT_SCHEMA_VERSION
from app.services.combat_v2.runtime_models import CombatantSnapshot, TeamId


COMBAT_V2_REPLAY_SCHEMA_VERSION = 1

BattleSummaryStatus: TypeAlias = Literal["prepared", "completed", "cancelled"]
WinnerTeamValue: TypeAlias = TeamId | Literal["draw"]


def _default_arena_version() -> int:
    from app.services.combat_v2.arena.arena_loader import load_default_arena_definition

    return int(load_default_arena_definition().arena_version)


def _default_arena_checksum() -> str:
    from app.services.combat_v2.arena.arena_loader import load_default_arena_definition

    return str(load_default_arena_definition().checksum)


class _FrozenReplayModel(BaseModel):
    """Shared frozen Pydantic base for replay-facing Combat V2 artifacts."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class InitialBattleState(_FrozenReplayModel):
    """Immutable authoritative battle-start payload for replay and persistence."""

    schema_version: int = Field(
        default=COMBAT_V2_REPLAY_SCHEMA_VERSION,
        ge=1,
    )
    battle_uuid: str = Field(min_length=1)
    room_id: int | None = Field(default=None, ge=1)
    mode: str = Field(min_length=1)
    arena_id: str = Field(min_length=1)
    arena_version: int = Field(default_factory=_default_arena_version, ge=1)
    arena_checksum: str = Field(default_factory=_default_arena_checksum, min_length=1)
    tick_rate: int = Field(ge=1)
    sim_version: str = Field(min_length=1)
    event_schema_version: int = Field(
        default=COMBAT_V2_EVENT_SCHEMA_VERSION,
        ge=1,
    )
    replay_schema_version: int = Field(
        default=COMBAT_V2_REPLAY_SCHEMA_VERSION,
        ge=1,
    )
    snapshot_checksum: str = Field(min_length=1)
    seed_fingerprint: str = Field(min_length=1)
    team_a_user_ids: list[int] = Field(default_factory=list)
    team_b_user_ids: list[int] = Field(default_factory=list)
    team_directives: dict[TeamId, dict[str, Any]] = Field(default_factory=dict)
    participants: list[CombatantSnapshot] = Field(default_factory=list)
    build_warnings: list[str] = Field(default_factory=list)
    emit_effective_combat_stats: bool = Field(
        default=False,
        description="When true, kernel emits EFFECTIVE_COMBAT_STATS after spawns (debug/telemetry only).",
    )


class BattleSummary(_FrozenReplayModel):
    """Immutable summary projection attached to a replay manifest."""

    schema_version: int = Field(
        default=COMBAT_V2_REPLAY_SCHEMA_VERSION,
        ge=1,
    )
    battle_uuid: str = Field(min_length=1)
    status: BattleSummaryStatus
    winner_team: WinnerTeamValue | None = None
    total_ticks: int = Field(default=0, ge=0)
    total_events: int = Field(default=0, ge=0)
    team_a_survivor_ids: list[str] = Field(default_factory=list)
    team_b_survivor_ids: list[str] = Field(default_factory=list)
    top_damage_combatant_id: str | None = None
    notes: list[str] = Field(default_factory=list)


class ReplayCheckpoint(_FrozenReplayModel):
    """Immutable checkpoint payload for deterministic replay seeking and resume."""

    schema_version: int = Field(
        default=COMBAT_V2_REPLAY_SCHEMA_VERSION,
        ge=1,
    )
    battle_uuid: str = Field(min_length=1)
    tick: int = Field(ge=0)
    seq_after: int = Field(ge=0)
    combatant_states: list[dict[str, Any]] = Field(default_factory=list)
    arena_state: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReplayManifest(_FrozenReplayModel):
    """Immutable manifest describing the authoritative replay package for a battle."""

    schema_version: int = Field(
        default=COMBAT_V2_REPLAY_SCHEMA_VERSION,
        ge=1,
    )
    battle_uuid: str = Field(min_length=1)
    room_id: int | None = Field(default=None, ge=1)
    mode: str = Field(min_length=1)
    arena_id: str = Field(min_length=1)
    arena_version: int = Field(default_factory=_default_arena_version, ge=1)
    arena_checksum: str = Field(default_factory=_default_arena_checksum, min_length=1)
    sim_version: str = Field(min_length=1)
    event_schema_version: int = Field(
        default=COMBAT_V2_EVENT_SCHEMA_VERSION,
        ge=1,
    )
    tick_rate: int = Field(ge=1)
    seed_fingerprint: str = Field(min_length=1)
    snapshot_checksum: str = Field(min_length=1)
    initial_state: InitialBattleState
    summary: BattleSummary
    event_count: int = Field(default=0, ge=0)
    checkpoint_ticks: list[int] = Field(default_factory=list)
    presentation_defaults: dict[str, Any] = Field(default_factory=dict)
