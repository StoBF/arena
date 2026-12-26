"""Authoritative Combat V2 runtime model definitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, model_validator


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


class CombatantSnapshot(_FrozenRuntimeModel):
    """Immutable authoritative battle-start state for a single combatant."""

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
    stamina: int
    position_x_cm: int
    position_z_cm: int
    facing_deg: int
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
    current_path_id: str | None = None
    current_path_waypoints: list[dict[str, int]] = field(default_factory=list)
    current_path_index: int = 0
    path_goal_cm: dict[str, int] | None = None
    perception_state: dict[str, Any] = field(default_factory=dict)
    current_search_waypoint_cm: dict[str, int] | None = None
    search_waypoint_index: int | None = None
    last_known_target_position_cm: dict[str, int] | None = None
    target_visible: bool = False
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
