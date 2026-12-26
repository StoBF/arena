"""Deterministic terrain utility scoring for Combat V2 tactical movement."""

from __future__ import annotations
from fractions import Fraction as F
from app.services.combat_v2.tactical_contract import active as tactical
from app.services.combat_v2.rational_math import source

from dataclasses import dataclass, field
from typing import Any, Mapping

from app.services.combat_v2.arena.terrain_runtime import zones_containing_point
from app.services.combat_v2.runtime_models import CombatantRuntime


@dataclass(frozen=True, slots=True)
class TerrainUtilityProfile:
    hazard_avoidance_weight: float = 120.0
    water_penalty_weight: float = 16.0
    cover_preference_weight: float = 18.0
    elevation_preference_weight: float = 12.0
    beneficial_tag_weights: dict[str, float] = field(default_factory=dict)
    harmful_tag_weights: dict[str, float] = field(default_factory=dict)
    immunity_tags: set[str] = field(default_factory=set)
    affinity_tags: set[str] = field(default_factory=set)


@dataclass(frozen=True, slots=True)
class TerrainUtilityScore:
    score: float
    avoided_zone_ids: tuple[str, ...] = ()
    preferred_zone_ids: tuple[str, ...] = ()
    reason: str = "neutral"


def profile_for_combatant(combatant: CombatantRuntime) -> TerrainUtilityProfile:
    tags = _tags(combatant)
    return TerrainUtilityProfile(
        beneficial_tag_weights={
            "cover.light": 18.0,
            "elevation.high": 12.0,
            "water": 14.0 if tags.intersection({"water_regen", "water_walking"}) else 0.0,
            "fire": 35.0 if "fire_healing" in tags else 0.0,
        },
        harmful_tag_weights={
            "hazard.fire": 90.0,
            "fire": 70.0,
            "area_damage": 80.0,
            "water": 14.0,
        },
        immunity_tags={tag for tag in tags if tag in {"fire_immune", "hazard_immune", "environment_immune", "flying"}},
        affinity_tags={tag for tag in tags if tag in {"fire_healing", "water_regen", "water_walking"}},
    )


def evaluate_position_terrain_utility(
    combatant: CombatantRuntime,
    position: Mapping[str, Any],
    arena_runtime: Any,
) -> TerrainUtilityScore:
    profile = profile_for_combatant(combatant)
    number=source if tactical() else float
    memberships = zones_containing_point(arena_runtime.arena_definition, position)
    tags: set[str] = set()
    for zones in memberships.values():
        for zone in zones:
            tags.update(str(tag).strip().lower() for tag in zone.tags)

    score = F(0) if tactical() else 0.0
    avoided: list[str] = []
    preferred: list[str] = []

    for hazard in memberships["hazard_zones"]:
        hazard_tags = {str(tag).strip().lower() for tag in hazard.tags}
        if _hazard_is_beneficial(combatant, hazard_tags):
            bonus = 28.0 if int(combatant.hp) < int(combatant.snapshot.max_hp) else 8.0
            score += number(bonus)
            preferred.append(hazard.id)
            continue
        if not _hazard_is_immune(profile, hazard_tags):
            penalty = max(number(1), number(getattr(hazard, "damage", 0) or 0)) * number(profile.hazard_avoidance_weight)
            score -= penalty
            avoided.append(hazard.id)

    for water in memberships["water_zones"]:
        water_tags = {str(tag).strip().lower() for tag in water.tags}
        if _has_any_tag(combatant, {"water_regen"}) and int(combatant.hp) < int(combatant.snapshot.max_hp):
            score += number(18)
            preferred.append(water.id)
        elif _has_any_tag(combatant, {"water_walking", "flying"}):
            score += number(2)
        else:
            score -= max(number(0), number(getattr(water, "movement_cost_multiplier", 1.0) or 1.0) - number(1)) * number(profile.water_penalty_weight)
            avoided.append(water.id)

    for cover in memberships["cover_zones"]:
        score += number(profile.cover_preference_weight)
        preferred.append(cover.id)
    for elevation in memberships["elevation_zones"]:
        score += number(profile.elevation_preference_weight)
        preferred.append(elevation.id)

    reason = "neutral"
    if avoided and preferred:
        reason = "mixed_terrain"
    elif avoided:
        reason = "avoid_harmful_terrain"
    elif preferred:
        reason = "prefer_beneficial_terrain"
    return TerrainUtilityScore(
        score=round(score, 4),
        avoided_zone_ids=tuple(sorted(set(avoided))),
        preferred_zone_ids=tuple(sorted(set(preferred))),
        reason=reason,
    )


def evaluate_path_terrain_utility(
    combatant: CombatantRuntime,
    path: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...],
    arena_runtime: Any,
) -> TerrainUtilityScore:
    if not path:
        return TerrainUtilityScore(score=0.0)
    total = F(0) if tactical() else 0.0
    avoided: set[str] = set()
    preferred: set[str] = set()
    reasons: set[str] = set()
    for point in path:
        score = evaluate_position_terrain_utility(combatant, point, arena_runtime)
        total += score.score
        avoided.update(score.avoided_zone_ids)
        preferred.update(score.preferred_zone_ids)
        reasons.add(score.reason)
    reason = "neutral" if reasons == {"neutral"} else "path_terrain_utility"
    return TerrainUtilityScore(
        score=round(total / (len(path) if tactical() else float(len(path))), 4),
        avoided_zone_ids=tuple(sorted(avoided)),
        preferred_zone_ids=tuple(sorted(preferred)),
        reason=reason,
    )


def _tags(combatant: CombatantRuntime) -> set[str]:
    return {str(tag).strip().lower() for tag in combatant.snapshot.tag_codes if str(tag).strip()}


def _has_any_tag(combatant: CombatantRuntime, candidates: set[str]) -> bool:
    return bool(_tags(combatant).intersection(candidates))


def _hazard_is_immune(profile: TerrainUtilityProfile, hazard_tags: set[str]) -> bool:
    if profile.immunity_tags.intersection({"hazard_immune", "environment_immune", "flying"}):
        return True
    return bool(hazard_tags.intersection({"fire", "hazard.fire"}) and "fire_immune" in profile.immunity_tags)


def _hazard_is_beneficial(combatant: CombatantRuntime, hazard_tags: set[str]) -> bool:
    return bool(hazard_tags.intersection({"fire", "hazard.fire"}) and _has_any_tag(combatant, {"fire_healing"}))


__all__ = [
    "TerrainUtilityProfile",
    "TerrainUtilityScore",
    "evaluate_path_terrain_utility",
    "evaluate_position_terrain_utility",
    "profile_for_combatant",
]
