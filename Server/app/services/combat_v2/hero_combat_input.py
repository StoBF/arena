"""Detached, deeply immutable inputs for legacy hero combat resolution.

Capture is called by the owning service with its already-loaded relationships.
It copies only consumed columns, preserving absent versus None and container
types. In particular, it does not normalize numbers before the R1.5 compiler.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from enum import Enum
from fractions import Fraction
from types import SimpleNamespace
from typing import Any, Literal

from app.services.combat_v2.raid_profile_contract import RAID_FULL
LegacyProfile = Literal['pvp_legacy_r1_5', 'raid_lock_v1_legacy']
CombatProfile = Literal['pvp_legacy_r1_5', 'raid_lock_v1_legacy', 'raid_full_hero_v2', 'raid_full_hero_v2_precision_v1', 'raid_full_hero_v2_precision_v2']
PVP_LEGACY: LegacyProfile = 'pvp_legacy_r1_5'
RAID_LEGACY: LegacyProfile = 'raid_lock_v1_legacy'
PRIMARY_KEYS = ('health', 'stamina', 'defense', 'vision', 'speed', 'agility', 'luck', 'willpower')


@dataclass(frozen=True, slots=True)
class FrozenMap:
    entries: tuple[tuple[Any, Any], ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, 'entries', tuple((freeze(k), freeze(v)) for k, v in self.entries))

    def materialize(self) -> dict:
        return {thaw(key): thaw(value) for key, value in self.entries}


@dataclass(frozen=True, slots=True)
class FrozenList:
    values: tuple[Any, ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, 'values', tuple(freeze(v) for v in self.values))


@dataclass(frozen=True, slots=True)
class FrozenRecord:
    """Named source attributes; no source object or ORM state is retained."""
    attributes: tuple[tuple[str, Any], ...]

    def __post_init__(self) -> None:
        object.__setattr__(self, 'attributes', tuple((k, freeze(v)) for k, v in self.attributes))

    def materialize(self) -> SimpleNamespace:
        return SimpleNamespace(**{key: thaw(value) for key, value in self.attributes})


def freeze(value: Any) -> Any:
    if value is None or isinstance(value, (str, bytes, bool, int, float, Decimal, Fraction, Enum)):
        return value
    if isinstance(value, (FrozenMap, FrozenList, FrozenRecord)):
        return value
    if isinstance(value, dict):
        return FrozenMap(tuple((freeze(k), freeze(v)) for k, v in value.items()))
    if isinstance(value, list):
        return FrozenList(tuple(freeze(v) for v in value))
    if isinstance(value, tuple):
        return tuple(freeze(v) for v in value)
    raise TypeError(f'Unsupported combat input type: {type(value).__name__}')


def thaw(value: Any) -> Any:
    """Each call gives legacy compilers their own mutable working copy."""
    if isinstance(value, (FrozenMap, FrozenRecord)):
        return value.materialize()
    if isinstance(value, FrozenList):
        return [thaw(v) for v in value.values]
    if isinstance(value, tuple):
        return tuple(thaw(v) for v in value)
    return value


def capture_record(source: Any, fields: tuple[str, ...], **relations: Any) -> FrozenRecord | None:
    if source is None:
        return None
    absent = object()
    values = []
    for key in fields:
        value = getattr(source, key, absent)
        if value is not absent:
            values.append((key, freeze(value)))
    values.extend((key, freeze(value)) for key, value in relations.items())
    return FrozenRecord(tuple(values))


_HERO_COMMON = ('id', 'owner_id', 'name', 'primary_role', 'max_hp_override', 'current_hp')
_HERO_PVP = ('secondary_role', 'hero_generation_level', 'affinity_bias', 'control_susceptibility',
             'execution_resonance', 'hero_coherence', 'stability', 'transfer_conductivity')
_ITEM_FIELDS = ('id', 'bonus_strength', 'bonus_intelligence', 'bonus_agility', 'bonus_endurance',
                'bonus_speed', 'bonus_health', 'bonus_defense', 'bonus_luck', 'combat_metadata')
_SKILL_FIELDS = ('id', 'skill_code', 'slot_index', 'is_active', 'source_type', 'payload_json',
                 'power_value', 'cooldown_value', 'stamina_cost_value', 'radius_value', 'duration_value',
                 'generation_level', 'cost_generation_level', 'upgrade_count', 'is_signature')
_CATALOG_FIELDS = ('id', 'skill_code', 'display_name', 'metadata_json', 'skill_family', 'target_type',
                   'target_team', 'cast_type', 'power_base', 'cooldown_base', 'stamina_cost_base',
                   'radius_base', 'duration_base', 'has_kill_trigger', 'requires_vision',
                   'is_interruptible', 'is_redirectable', 'control_tier')
_EFFECT_FIELDS = ('id', 'effect_type', 'effect_target', 'effect_value', 'effect_scaling_json')
ORDER_FIELDS = ('stance', 'primary_action', 'primary_target', 'fallback_rule', 'reactive_trigger')


@dataclass(frozen=True, slots=True)
class HeroCombatInput:
    profile: CombatProfile
    hero: FrozenRecord


def capture_hero_combat_input(hero: Any, *, profile: CombatProfile) -> HeroCombatInput:
    """Copy the legacy mode's inputs without loading omitted Raid capabilities."""
    from app.services.combat_v2.precision_numeric import PROFILE as PRECISION
    from app.services.combat_v2.rational_registry import PROFILE as RATIONAL
    if profile not in (PVP_LEGACY, RAID_LEGACY, RAID_FULL, PRECISION, RATIONAL):
        raise ValueError(f'Unsupported hero combat profile: {profile}')
    stats = capture_record(getattr(hero, 'stats', None), PRIMARY_KEYS)
    relations: dict[str, Any] = {'stats': stats}
    fields = _HERO_COMMON
    if profile in (RAID_FULL, PRECISION, RATIONAL):
        fields += ("is_dead", "is_permadead", "is_deleted", "is_on_auction")
        for name in ("skills", "perks", "equipment_items", "tags"):
            if getattr(hero, name, None) is None:
                from app.services.combat_v2.raid_profile_contract import RaidAdmissionError
                raise RaidAdmissionError("LOADOUT_NOT_LOADED", name)
        for row in hero.skills:
            if getattr(row, "is_active", True) and getattr(row, "effects", None) is None:
                from app.services.combat_v2.raid_profile_contract import RaidAdmissionError
                raise RaidAdmissionError("LOADOUT_NOT_LOADED", "skill.effects")
    if profile in (PVP_LEGACY, RAID_FULL, PRECISION, RATIONAL):
        fields += _HERO_PVP
        # Preserve identity up to the projection boundary. The owner/version
        # evidence is persisted separately in the private execution contract,
        # never in a public opponent replay or the gameplay RNG seed.
        relations['equipment_items'] = [capture_record(eq, ('slot', 'item_instance_id'),
            item=capture_record(getattr(eq, 'item', None), _ITEM_FIELDS))
            for eq in (getattr(hero, 'equipment_items', None) or [])]
        relations['perks'] = [capture_record(row, ('id', 'perk_id', 'level', 'is_active', 'payload_json'),
            perk=capture_record(getattr(row, 'perk', None), ('id', 'modifiers')))
            for row in (getattr(hero, 'perks', None) or [])]
        raw_skills = getattr(hero, 'skills', None)
        relations['skills'] = None if raw_skills is None else [capture_record(row, _SKILL_FIELDS,
            catalog_entry=capture_record(getattr(row, 'catalog_entry', None), _CATALOG_FIELDS),
            effects=[capture_record(effect, _EFFECT_FIELDS) for effect in (getattr(row, 'effects', None) or [])])
            for row in raw_skills]
        relations['tags'] = [capture_record(tag, ('tag_code',)) for tag in (getattr(hero, 'tags', None) or [])]
    record = capture_record(hero, fields, **relations)
    if record is None:
        raise ValueError('Hero combat input requires a hero')
    return HeroCombatInput(profile, record)


@dataclass(frozen=True, slots=True)
class SpawnInput:
    x_cm: int
    z_cm: int
    facing_deg: int


@dataclass(frozen=True, slots=True)
class PvpProjectionContext:
    tick_rate: int
    combatant_id: str
    team_id: str
    slot_index: int
    spawn: SpawnInput
    order: FrozenRecord | None
    team_directive: FrozenMap
    trust_by_ally: FrozenMap


@dataclass(frozen=True, slots=True)
class RaidProjectionContext:
    slot_index: int
    clan_id: int | None
    tick_rate: int = 10
