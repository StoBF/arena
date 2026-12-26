"""Authoritative Combat V2 runtime model definitions."""

from __future__ import annotations

from app.services.combat_v2.defense_config import POSTURE_MAX
from app.services.combat_v2.hit_location_config import MIN_ARMOR_MULTIPLIER, MAX_ARMOR_IMPACT_RESISTANCE

from dataclasses import dataclass, field
from typing import Any, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, model_validator, model_serializer


TeamId: TypeAlias = Literal["a", "b"]
CombatantId: TypeAlias = str
HeroOrderStance: TypeAlias = Literal[
    "attack",
    "defense",
    "control",
    "support",
    "intercept",
    "reserve",
]
RuntimeCombatantState: TypeAlias = Literal[
    "active",
    "moving",
    "casting",
    "controlled",
    "dead",
]
CombatantAiState: TypeAlias = Literal[
    "searching",
    "investigating",
    "engaging",
    "attacking",
    "casting",
    "backpedaling",
    "repositioning",
    "controlled",
    "dead",
]
RuntimeControlState: TypeAlias = Literal[
    "none",
    "stun",
    "root",
    "fear",
    "silence",
    "dominate",
]
ActionIntentType: TypeAlias = Literal[
    "hold",
    "move",
    "basic_attack",
    "cast_skill",
    "retreat",
    "reposition",
]
EffectStackPolicy: TypeAlias = Literal[
    "refresh",
    "stack",
    "replace_stronger",
    "unique_source",
]
SupportedStatModifierKey: TypeAlias = Literal[
    "attack_power",
    "move_speed_cm_per_tick",
    "basic_attack_range_cm",
]
ActiveEffectCategory: TypeAlias = Literal["buff", "debuff", "control"]
ProjectileImpactAnchor: TypeAlias = Literal["target", "target_position"]


class _FrozenRuntimeModel(BaseModel):
    """Shared frozen Pydantic base for serializable Combat V2 state."""

    model_config = ConfigDict(frozen=True, extra="forbid")


class CompiledEffect(_FrozenRuntimeModel):
    """Immutable runtime-ready effect definition compiled from hero skill data."""

    effect_row_id: int | None = None
    effect_type: str = Field(min_length=1)
    effect_target: str = Field(min_length=1)
    magnitude: float = 0.0
    duration_ticks: int = Field(default=0, ge=0)
    tick_interval_ticks: int | None = Field(default=None, ge=0)
    max_stacks: int = Field(default=1, ge=1)
    stack_policy: EffectStackPolicy = "refresh"
    payload: dict[str, Any] = Field(default_factory=dict)


class CompiledSkill(_FrozenRuntimeModel):
    """Immutable runtime skill definition compiled for deterministic execution."""

    skill_instance_id: int = Field(ge=1)
    catalog_skill_id: int = Field(ge=1)
    skill_code: str = Field(min_length=1)
    name: str = Field(min_length=1)
    family: str = Field(min_length=1)
    slot_index: int = Field(default=0, ge=0)
    source_type: str = Field(min_length=1)
    target_type: str = Field(min_length=1)
    target_team: str = Field(min_length=1)
    cast_type: str = Field(min_length=1)
    cast_time_ticks: int = Field(default=0, ge=0)
    cooldown_ticks: int = Field(default=0, ge=0)
    stamina_cost: int = Field(default=0, ge=0)
    range_cm: int = Field(default=0, ge=0)
    radius_cm: int = Field(default=0, ge=0)
    requires_vision: bool = True
    interruptible: bool = True
    redirectable: bool = False
    control_tier: int | None = Field(default=None, ge=0)
    base_power: int = 0
    effects: list[CompiledEffect] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ZoneArmorCoverage(_FrozenRuntimeModel):
    """Explicit item coverage; strongest applicable protection wins, never stacks."""
    source: str
    slot: str
    coverage_zones: list[Literal["HEAD", "TORSO", "ARMS", "LEGS", "LEFT_ARM", "RIGHT_ARM", "LEFT_LEG", "RIGHT_LEG"]] = Field(default_factory=list)
    zone_armor_multiplier: float = Field(default=1.0, ge=MIN_ARMOR_MULTIPLIER, le=1.0)
    zone_impact_resistance_multiplier: float = Field(default=1.0, ge=1.0, le=MAX_ARMOR_IMPACT_RESISTANCE)


class CombatantSnapshot(_FrozenRuntimeModel):
    """Immutable authoritative battle-start state for a single combatant."""

    hero_stat_contract: dict[str, Any] | None = None

    # Omitted v1 fields remain omitted on serialization, preserving old hashes.
    anatomy_version: Literal[1, 2] = 1
    zone_order: list[str] = Field(default_factory=lambda: ["HEAD", "TORSO", "ARMS", "LEGS"])
    zone_trauma: dict[str, float] = Field(default_factory=lambda: {z: 0.0 for z in ("HEAD", "TORSO", "ARMS", "LEGS")})
    injuries: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _validate_anatomy(cls, raw):
        from app.services.combat_v2.anatomy_policy import validate_state, LEGACY_ZONES
        if isinstance(raw, dict):
            if raw.get("hero_stat_contract") is not None:
                from app.services.combat_v2.raid_profile_contract import validate_stat_contract
                validate_stat_contract(raw)
            version = raw.get("anatomy_version", 1)
            if type(version) is not int or version not in (1, 2):
                raise ValueError("Unsupported anatomy version")
            if version == 2:
                validate_state(raw)
            elif (raw.get("zone_order", list(LEGACY_ZONES)) != list(LEGACY_ZONES)
                  or set(raw.get("zone_trauma", {})) - set(LEGACY_ZONES)
                  or set(raw.get("injuries", {})) - set(LEGACY_ZONES)):
                raise ValueError("Anatomical state requires version 2")
        return raw

    @model_serializer(mode="wrap")
    def _serialize_anatomy(self, handler):
        result = handler(self)
        if self.hero_stat_contract is None:
            result.pop("hero_stat_contract", None)
        if self.anatomy_version == 1:
            for key in ("anatomy_version", "zone_order", "zone_trauma", "injuries"):
                result.pop(key, None)
        return result

    combatant_id: CombatantId = Field(min_length=1)
    hero_id: int = Field(ge=1)
    user_id: int = Field(ge=1)
    team_id: TeamId
    slot_index: int = Field(ge=0)
    display_name: str = Field(min_length=1)
    primary_role: str = Field(min_length=1)
    secondary_role: str | None = None

    health_base: int = Field(ge=0)
    stamina_base: int = Field(ge=0)
    defense_base: int = Field(ge=0)
    vision_base: int = Field(ge=0)
    speed_base: int = Field(ge=0)
    agility_base: int = Field(ge=0)
    luck_base: int = Field(ge=0)
    willpower_base: int = Field(ge=0)

    equipment_coverage: list[ZoneArmorCoverage] = Field(default_factory=list)
    equipment_bonus: dict[str, int] = Field(default_factory=dict)
    perk_bonus: dict[str, float] = Field(default_factory=dict)

    max_hp: int = Field(ge=1)
    starting_hp: int = Field(ge=0)
    starting_stamina: int = Field(ge=0)
    accuracy: int = Field(ge=0)
    evasion: int = Field(ge=0)
    critical_chance_pct: float = Field(ge=0.0)
    critical_resistance_pct: float = Field(ge=0.0)
    armor_efficiency: float = Field(ge=0.0)
    trauma_resistance_pct: float = Field(ge=0.0)
    recovery_speed: float = Field(ge=0.0)

    initiative: int = Field(default=0, ge=0)
    vision_range_cm: int = Field(default=0, ge=0)

    attack_power: int = Field(default=0, ge=0)
    move_speed_cm_per_tick: int = Field(default=0, ge=0)
    basic_attack_range_cm: int = Field(default=0, ge=0)
    basic_attack_interval_ticks: int = Field(default=0, ge=0)
    preferred_range_cm: int = Field(default=0, ge=0)
    occupancy_radius_cm: int = Field(default=0, ge=0)

    spawn_x_cm: int = 0
    spawn_z_cm: int = 0
    spawn_facing_deg: int = 0

    order_stance: HeroOrderStance
    order_primary_action: str = Field(min_length=1)
    order_primary_target: str | None = None
    order_fallback_rule: str | None = None
    order_reactive_trigger: str | None = None

    team_directive: dict[str, Any] = Field(default_factory=dict)
    trust_by_ally_combatant_id: dict[str, int] = Field(default_factory=dict)
    tag_codes: list[str] = Field(default_factory=list)
    passive_modifiers: dict[str, float] = Field(default_factory=dict)
    skills: list[CompiledSkill] = Field(default_factory=list)
    snapshot_diagnostics: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _default_vision_range_cm(cls, raw: Any) -> Any:
        if not isinstance(raw, dict):
            return raw
        normalized = dict(raw)
        if not normalized.get("vision_range_cm"):
            from app.services.combat_v2.stat_coupling import compute_vision_range_cm

            bonus = normalized.get("equipment_bonus") or {}
            vb = int(normalized.get("vision_base", 0) or 0) + int(bonus.get("vision", 0) or 0)
            normalized["vision_range_cm"] = compute_vision_range_cm(vision_base=vb, vision_bonus=0)
        return normalized

    @model_validator(mode="before")
    @classmethod
    def _apply_starting_resource_defaults(cls, raw: Any) -> Any:
        if not isinstance(raw, dict):
            return raw
        normalized = dict(raw)
        if normalized.get("starting_hp") in (None, "") and normalized.get("max_hp") is not None:
            normalized["starting_hp"] = normalized.get("max_hp")
        if normalized.get("starting_stamina") in (None, "") and normalized.get("stamina_base") is not None:
            normalized["starting_stamina"] = normalized.get("stamina_base")
        return normalized

    @model_validator(mode="after")
    def _validate_starting_resource_bounds(self) -> "CombatantSnapshot":
        if int(self.starting_hp) > int(self.max_hp):
            raise ValueError("CombatantSnapshot.starting_hp cannot exceed max_hp.")
        if int(self.starting_stamina) > int(self.stamina_base):
            raise ValueError("CombatantSnapshot.starting_stamina cannot exceed stamina_base.")
        return self


@dataclass(slots=True)
class ActiveEffectRuntime:
    """Mutable active-effect instance tracked during simulation ticks."""

    effect_instance_id: str
    source_combatant_id: CombatantId
    target_combatant_id: CombatantId
    source_skill_instance_id: int | None
    effect_type: str
    effect_target: str
    effect_category: ActiveEffectCategory
    magnitude: float
    stack_count: int
    applied_at_tick: int
    expires_at_tick: int
    stack_policy: EffectStackPolicy = "refresh"
    stat_key: SupportedStatModifierKey | None = None
    control_state: RuntimeControlState | None = None
    next_tick_at: int | None = None
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class CombatantRuntime:
    """Mutable per-combatant runtime state derived from an immutable snapshot."""

    snapshot: CombatantSnapshot
    hp: int
    stamina: float
    position_x_cm: int
    position_z_cm: int
    facing_deg: int
    numeric_execution: str | None = None
    state: RuntimeCombatantState = "active"
    current_target_id: CombatantId | None = None
    desired_x_cm: int | None = None
    desired_z_cm: int | None = None
    cooldowns_until_tick: dict[int, int] = field(default_factory=dict)
    global_cooldown_until_tick: int = 0
    current_cast_skill_id: int | None = None
    cast_started_tick: int | None = None
    cast_commit_tick: int | None = None
    cast_end_tick: int | None = None
    cast_target_ids: list[CombatantId] = field(default_factory=list)
    active_cast_duration_ticks: int | None = None
    active_effects: list[ActiveEffectRuntime] = field(default_factory=list)
    control_state: RuntimeControlState = "none"
    control_ends_at_tick: int | None = None
    last_attacker_id: CombatantId | None = None
    last_target_id: CombatantId | None = None
    threat_from_combatant_id: dict[CombatantId, int] = field(default_factory=dict)
    next_decision_tick: int = 0
    next_basic_attack_tick: int = 0
    last_stamina_spend_tick: int | None = None
    last_attack_tick: int | None = None
    last_move_tick: int | None = None
    last_guard_tick: int | None = None
    stamina_regen_blocked_until_tick: int = 0
    stamina_exhausted: bool = False
    current_path_id: str | None = None
    active_traversal: dict[str, Any] | None = None
    terminal_airborne: dict[str, Any] | None = None
    traversal_recovery_until_tick: int = 0
    current_path_waypoints: list[dict[str, int]] = field(default_factory=list)
    current_path_index: int = 0
    path_goal_cm: dict[str, int] | None = None
    perception_state: dict[str, Any] = field(default_factory=dict)
    current_search_waypoint_cm: dict[str, int] | None = None
    search_waypoint_index: int | None = None
    ai_state: CombatantAiState = "searching"
    current_search_point_cm: dict[str, int] | None = None
    current_search_point_radius_cm: int = 90
    search_point_id: str | None = None
    search_started_tick: int | None = None
    search_arrived_tick: int | None = None
    last_search_point_cm: dict[str, int] | None = None
    search_sequence_index: int = 0
    recent_search_point_ids: list[str] = field(default_factory=list)
    recent_search_points_cm: list[dict[str, int]] = field(default_factory=list)
    search_points_reached: int = 0
    search_candidate_rejected: int = 0
    search_path_failed: int = 0
    idle_ticks_without_reason: int = 0
    visible_target_ids: list[CombatantId] = field(default_factory=list)
    primary_target_id: CombatantId | None = None
    last_known_target_position_cm: dict[str, int] | None = None
    last_seen_target_tick: int | None = None
    target_visible: bool = False
    is_backpedaling: bool = False
    backpedal_target_id: CombatantId | None = None
    backpedal_started_tick: int | None = None
    backpedal_blocked: bool = False
    backpedal_bonus_active: bool = False
    backpedal_direction: dict[str, int] | None = None
    # Phase 8C: bounded defensive bonus + engagement counters
    backpedal_ticks_used_current_window: int = 0
    backpedal_window_started_tick: int | None = None
    backpedal_cooldown_until_tick: int = 0
    last_backpedal_bonus_tick: int | None = None
    backpedal_forced_end_reason: str | None = None
    backpedal_bonus_ticks_total: int = 0
    backpedal_budget_exhausted_count: int = 0
    continuous_retreat_ticks: int = 0
    reengage_count: int = 0
    pressure_count: int = 0
    retreat_mode_active: bool = False
    retreat_entered_tick: int | None = None
    retreat_budget_ticks_remaining: int = 0
    retreat_budget_ticks_total: int = 0
    retreat_cooldown_until_tick: int = 0
    retreat_reason: str | None = None
    retreat_safe_anchor: dict[str, int] | None = None
    retreat_distance_gain_cm: int = 0
    retreat_entry_distance_cm: int | None = None
    retreat_last_distance_cm: int | None = None
    retreat_stuck_counter: int = 0
    retreat_recent_cells: list[dict[str, int]] = field(default_factory=list)
    retreat_recent_hazard_zone_ids: list[str] = field(default_factory=list)
    retreat_exit_reason: str | None = None
    hazard_oscillation_detected: bool = False
    forced_reengage_until_tick: int = 0
    counter_window_active: bool = False
    counter_window_expires_tick: int = 0
    counter_target_id: CombatantId | None = None
    counter_trigger_reason: str | None = None
    counter_reaction_to_seq: int | None = None
    counter_cooldown_until_tick: int = 0
    counter_last_rejected_reason: str | None = None
    counter_last_executed_tick: int | None = None
    revealed_by_damage_from: dict[CombatantId, int] = field(default_factory=dict)
    ambush_cooldowns_until_tick: dict[CombatantId, int] = field(default_factory=dict)
    last_movement_intent: str | None = None
    movement_intent_lock_until_tick: int = 0
    current_terrain_zone_ids: list[str] = field(default_factory=list)
    current_water_zone_ids: list[str] = field(default_factory=list)
    current_hazard_zone_ids: list[str] = field(default_factory=list)
    current_elevation_zone_ids: list[str] = field(default_factory=list)
    current_cover_zone_ids: list[str] = field(default_factory=list)
    hazard_next_tick_by_zone_id: dict[str, int] = field(default_factory=dict)
    damage_dealt: int = 0
    damage_taken: int = 0
    healing_done: int = 0
    kills: int = 0
    deaths: int = 0
    ticks_without_damage: int = 0
    last_damage_tick: int | None = None
    search_points_selected: int = 0
    blocked_attack_attempts: int = 0
    reposition_attempts: int = 0
    idle_ticks: int = 0
    ticks_since_last_event: int = 0
    ticks_since_last_move: int = 0
    ticks_since_last_attack: int = 0
    engaging_silent_ticks: int = 0
    guard_active: bool = False
    guard_started_tick: int = -1
    guard_until_tick: int = 0
    guard_lockout_until_tick: int = 0
    perfect_block_consumed: bool = False
    posture_current: float = POSTURE_MAX
    posture_max: float = POSTURE_MAX
    last_posture_pressure_tick: int | None = None
    dodge_until_tick: int = 0
    dodge_cooldown_until_tick: int = 0
    attack_phase: str = "idle"
    attack_started_tick: int = 0
    attack_active_tick: int = 0
    attack_recovery_until_tick: int = 0
    pending_basic_attack: dict[str, Any] | None = None
    # Encounter-local Vault Warden r2 state. Other actors retain the defaults.
    warden_phase: int = 0
    warden_exposure_start_tick: int | None = None
    warden_exposure_end_tick: int | None = None
    warden_action_state: dict[str, Any] = field(default_factory=dict)
    incoming_attack_observed: dict[str, int] = field(default_factory=dict)
    recovery_observed: dict[str, int] = field(default_factory=dict)
    last_basic_attack_outcome: str | None = None
    last_defense_outcome: str | None = None
    last_defense_tick: int = -1000
    last_defense_source_id: str | None = None
    punish_commit: dict[str, Any] | None = None
    initiative_target_id: str | None = None
    initiative_until_tick: int = 0
    initiative_reason: str | None = None
    injury_movement_hold_tick: int = -1000
    last_hit_zone: str | None = None
    zone_trauma: dict[str, float] = field(default_factory=dict)
    injuries: dict[str, str] = field(default_factory=dict)
    localized_effect_cooldowns: dict[str, int] = field(default_factory=dict)
    chain_depth: int = 0
    chain_target_id: str | None = None
    chain_window_opened_tick: int = 0
    chain_window_until_tick: int = 0
    chain_previous_variant: str | None = None
    chain_previous_outcome: str | None = None
    chain_rejected_reason: str | None = None
    anatomical_attack_index: int = 0
    attack_start_seq: int = -1
    cast_attack_seq: int = -1
    parry_observed: dict[str, int] = field(default_factory=dict)
    parry_start_tick: int = -1
    parry_active_until_tick: int = 0
    parry_recovery_until_tick: int = 0
    parry_cooldown_until_tick: int = 0
    parry_target_id: str | None = None
    parry_reaction_to_attack_seq: int = -1
    parry_reaction_delay_ticks: int = 0
    parry_stamina_before: float = 0.0
    parry_stamina_after: float = 0.0
    last_parried_tick: int = -1000
    last_parry_outcome: str | None = None
    is_downed: bool = False
    downed_until_tick: int = 0
    knockdown_recovery_until_tick: int = 0
    knockdown_immunity_until_tick: int = 0
    last_knockdown_source_id: str | None = None
    knockdown_get_up_started: bool = False
    hit_stagger_until_tick: int = 0
    hit_reaction_immunity_until_tick: int = 0
    last_basic_attack_variant: str | None = None

    def __post_init__(self):
        if not self.zone_trauma:
            self.zone_trauma = dict(self.snapshot.zone_trauma)
        if not self.injuries:
            self.injuries = dict(self.snapshot.injuries)


@dataclass(slots=True)
class ProjectileRuntime:
    """Mutable projectile instance tracked between skill commit and impact."""

    projectile_id: str
    source_combatant_id: CombatantId
    source_skill_instance_id: int
    source_skill_code: str
    target_combatant_id: CombatantId
    skill_kind: str
    spawned_at_tick: int
    impact_tick: int
    spawn_x_cm: int
    spawn_z_cm: int
    impact_x_cm: int
    impact_z_cm: int
    speed_cm_per_tick: int
    impact_anchor: ProjectileImpactAnchor = "target_position"
    blocked_by_obstacle_id: str | None = None
    target_x_cm: int | None = None
    target_z_cm: int | None = None


@dataclass(slots=True)
class ActionIntent:
    """Mutable combat action decision emitted by future AI/decision layers."""

    combatant_id: CombatantId
    issued_at_tick: int
    intent_type: ActionIntentType
    target_ids: list[CombatantId] = field(default_factory=list)
    skill_instance_id: int | None = None
    destination_x_cm: int | None = None
    destination_z_cm: int | None = None
    priority_score: int = 0
    reason_tags: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
