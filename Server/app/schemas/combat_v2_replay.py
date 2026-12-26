"""Immutable replay and battle-start schemas for Combat V2."""

from __future__ import annotations

from typing import Any, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, model_validator, model_serializer

from app.schemas.combat_v2_events import COMBAT_V2_EVENT_SCHEMA_VERSION
from app.services.combat_v2.replay_versioning import (
    CURRENT_ARENA_SCHEMA_VERSION,
    CURRENT_CHECKPOINT_SCHEMA_VERSION,
    CURRENT_ENGINE_VERSION,
    CURRENT_REPLAY_SCHEMA_VERSION,
)
from app.services.combat_v2.runtime_models import CombatantSnapshot, TeamId


COMBAT_V2_REPLAY_SCHEMA_VERSION = CURRENT_REPLAY_SCHEMA_VERSION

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

    combat_profile: str | None = None
    required_capabilities: list[str] = Field(default_factory=list)
    anatomy_version: Literal[1, 2] = 1
    zone_order: list[str] = Field(default_factory=lambda: ["HEAD", "TORSO", "ARMS", "LEGS"])

    @model_validator(mode="before")
    @classmethod
    def _validate_anatomy_contract(cls, raw):
        from app.services.combat_v2.anatomy_policy import ZONES, validate_state
        if not isinstance(raw, dict):
            return raw
        from app.services.combat_v2.raid_profile_contract import validate_profile
        new_profile = validate_profile(raw)
        for p in raw.get("participants", []):
            payload = p.model_dump() if isinstance(p, BaseModel) else p
            if new_profile:
                from app.services.combat_v2.raid_profile_contract import validate_stat_contract
                validate_stat_contract(payload)
                if (raw.get('combat_profile') in ('raid_full_hero_v2_precision_v1', 'raid_full_hero_v2_precision_v2')
                    or payload.get('hero_stat_contract',{}).get('profile') in ('raid_full_hero_v2_precision_v1', 'raid_full_hero_v2_precision_v2')):
                    if payload['hero_stat_contract']['profile'] != raw.get('combat_profile'):
                        raise ValueError('Precision snapshot/profile mismatch')
            elif payload.get("hero_stat_contract") is not None:
                raise ValueError("New stat semantics in legacy replay")
        if new_profile:
            teams = [(p.team_id if isinstance(p, BaseModel) else p.get("team_id")) for p in raw.get("participants", [])]
            if teams.count("b") != 1 or not 1 <= teams.count("a") <= 5:
                raise ValueError("New Raid requires one synthetic boss and one to five raiders")
        versions = [raw.get(key, 1) for key in ("schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version")]
        if not new_profile and (any(type(v) is not int or v not in (1, 2) for v in versions) or len(set(versions)) != 1):
            raise ValueError("Inconsistent or unsupported replay/anatomy contract")
        if versions[0] in (2, 3):
            if raw.get("zone_order") != list(ZONES) or not raw.get("participants"):
                raise ValueError("Missing six-zone canonical order")
            for participant in raw.get("participants", []):
                validate_state(participant.model_dump() if isinstance(participant, BaseModel) else participant)
        elif any((p.anatomy_version if isinstance(p, CombatantSnapshot) else p.get("anatomy_version", 1)) != 1 for p in raw.get("participants", [])):
            raise ValueError("Six-zone participant in four-zone replay")
        return raw

    @model_serializer(mode="wrap")
    def _serialize_anatomy(self, handler):
        result = handler(self)
        if self.combat_profile is None:
            result.pop("combat_profile", None)
            if not self.required_capabilities:
                result.pop("required_capabilities", None)
        if self.anatomy_version == 1:
            result.pop("anatomy_version", None)
            result.pop("zone_order", None)
        return result

    schema_version: int = Field(
        default=1,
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
    engine_version: str = Field(
        default=CURRENT_ENGINE_VERSION,
        min_length=1,
        description="Diagnostic engine build family; not a deterministic seed/checksum input.",
    )
    event_schema_version: int = Field(
        default=1,
        ge=1,
    )
    replay_schema_version: int = Field(
        default=1,
        ge=1,
    )
    checkpoint_schema_version: int = Field(
        default=1,
        ge=1,
    )
    arena_schema_version: int = Field(
        default=CURRENT_ARENA_SCHEMA_VERSION,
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
    trace_fixture_name: str | None = Field(
        default=None,
        description="Optional fixture id for developer traces (not authoritative gameplay).",
    )


class BattleSummary(_FrozenReplayModel):
    """Immutable summary projection attached to a replay manifest."""

    schema_version: int = Field(
        default=1,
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
        default=1,
        ge=1,
    )
    checkpoint_schema_version: int = Field(
        default=1,
        ge=1,
    )
    @model_validator(mode="before")
    @classmethod
    def _validate_anatomy_contract(cls, raw):
        from app.services.combat_v2.anatomy_policy import validate_state
        if isinstance(raw, dict):
            version = raw.get("checkpoint_schema_version", 1)
            if type(version) is not int or version not in (1, 2) or type(raw.get("schema_version", 1)) is not int or raw.get("schema_version", 1) != version:
                raise ValueError("Inconsistent checkpoint contract")
            if version == 2:
                if not isinstance(raw.get("combatant_states"), list) or not raw["combatant_states"]:
                    raise ValueError("Missing six-zone checkpoint states")
                for state in raw["combatant_states"]:
                    validate_state(state)
            elif any(state.get("anatomy_version", 1) != 1 or set(state.get("zone_trauma", {})) - {"HEAD", "TORSO", "ARMS", "LEGS"} for state in raw.get("combatant_states", []) if isinstance(state, dict)):
                raise ValueError("Six-zone state in legacy checkpoint")
        return raw

    battle_uuid: str = Field(min_length=1)
    tick: int = Field(ge=0)
    seq_after: int = Field(ge=0)
    combatant_states: list[dict[str, Any]] = Field(default_factory=list)
    arena_state: dict[str, Any] = Field(default_factory=dict)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ReplayManifest(_FrozenReplayModel):
    """Immutable manifest describing the authoritative replay package for a battle."""

    combat_profile: str | None = None
    terminal_recovery: dict[str, Any] | None = None
    required_capabilities: list[str] = Field(default_factory=list)
    anatomy_version: Literal[1, 2] = 1

    @model_validator(mode="before")
    @classmethod
    def _strict_versions(cls, raw):
        if isinstance(raw, dict):
            keys = ("schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version")
            if any(type(raw.get(key, 1)) is not int for key in keys):
                raise ValueError("Contract versions must be integers")
        return raw

    @model_validator(mode="after")
    def _validate_contract(self):
        from app.services.combat_v2.tactical_contract import CAPABILITY as TACTICAL
        from app.services.combat_v2.tactical_recovery import validate_manifest
        if self.terminal_recovery is not None:
            validate_manifest(self.terminal_recovery, self.initial_state, self.summary,
                              self.event_count, self.checkpoint_ticks)
        elif TACTICAL in self.required_capabilities and self.summary.status == "cancelled":
            raise ValueError("T cancellation requires terminal recovery evidence")
        from app.services.combat_v2.raid_profile_contract import validate_profile
        if validate_profile({k: getattr(self, k) for k in ("schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version", "combat_profile", "required_capabilities", "mode")}):
            if self.initial_state.combat_profile != self.combat_profile or self.initial_state.replay_schema_version != 3:
                raise ValueError("Manifest/initial profile mismatch")
            if self.initial_state.required_capabilities != self.required_capabilities:
                raise ValueError("Manifest/initial execution capability mismatch")
            return self
        if self.required_capabilities != self.initial_state.required_capabilities:
            raise ValueError("Manifest/initial PvP capability mismatch")
        if self.required_capabilities and (self.arena_id != "signal_ring_v1" or self.mode != "one_v_one"):
            raise ValueError("PvP traversal capability arena/mode mismatch")
        version = self.initial_state.anatomy_version
        if any(value != version for value in (self.schema_version, self.replay_schema_version,
                self.event_schema_version, self.checkpoint_schema_version, self.anatomy_version)):
            raise ValueError("Manifest does not match initial anatomy contract")
        return self

    @model_serializer(mode="wrap")
    def _serialize_anatomy(self, handler):
        result = handler(self)
        if self.combat_profile is None:
            result.pop("combat_profile", None)
            if not self.required_capabilities:
                result.pop("required_capabilities", None)
        if self.anatomy_version == 1:
            result.pop("anatomy_version", None)
        if self.terminal_recovery is None:
            result.pop("terminal_recovery", None)
        return result

    schema_version: int = Field(
        default=1,
        ge=1,
    )
    replay_schema_version: int = Field(
        default=1,
        ge=1,
    )
    battle_uuid: str = Field(min_length=1)
    room_id: int | None = Field(default=None, ge=1)
    mode: str = Field(min_length=1)
    arena_id: str = Field(min_length=1)
    arena_version: int = Field(default_factory=_default_arena_version, ge=1)
    arena_checksum: str = Field(default_factory=_default_arena_checksum, min_length=1)
    sim_version: str = Field(min_length=1)
    engine_version: str = Field(default=CURRENT_ENGINE_VERSION, min_length=1)
    event_schema_version: int = Field(
        default=1,
        ge=1,
    )
    checkpoint_schema_version: int = Field(
        default=1,
        ge=1,
    )
    arena_schema_version: int = Field(
        default=CURRENT_ARENA_SCHEMA_VERSION,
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


class ReplayManifestResponse(_FrozenReplayModel):
    """Typed room replay manifest envelope returned before bulk payloads."""

    room_id: int
    battle_uuid: str
    manifest: ReplayManifest
    compatibility: dict[str, Any] = Field(default_factory=dict)


class ReplayEventsResponse(_FrozenReplayModel):
    """Typed replay event endpoint response."""

    battle_uuid: str
    room_id: int | None = None
    replay_schema_version: int = Field(ge=0)
    event_schema_version: int = Field(ge=0)
    engine_version: str = ""
    events: list[dict[str, Any]] = Field(default_factory=list)
    event_count: int = Field(default=0, ge=0)
    compatibility: dict[str, Any] = Field(default_factory=dict)


class ReplayCheckpointsResponse(_FrozenReplayModel):
    """Typed replay checkpoint endpoint response."""

    battle_uuid: str
    room_id: int | None = None
    replay_schema_version: int = Field(ge=0)
    checkpoint_schema_version: int = Field(ge=0)
    engine_version: str = ""
    checkpoints: list[dict[str, Any]] = Field(default_factory=list)
    checkpoint_count: int = Field(default=0, ge=0)
    compatibility: dict[str, Any] = Field(default_factory=dict)
