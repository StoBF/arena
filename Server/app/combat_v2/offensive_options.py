"""Combat V2 real offensive capability resolution."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from app.services.combat_v2.effect_runtime import can_basic_attack
from app.services.combat_v2.effect_runtime import current_basic_attack_range_cm
from app.services.combat_v2.projectile_runtime import uses_projectile_behavior
from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.skill_runtime import can_cast_skill
from app.services.combat_v2.skill_runtime import classify_skill
from app.services.combat_v2.stat_formulas import MELEE_ENGAGE_DISTANCE_CM


@dataclass(frozen=True, slots=True)
class OffensiveOptions:
    legal_basic_attack: bool
    legal_skill_ids: list[int] = field(default_factory=list)
    legal_projectile_skill_ids: list[int] = field(default_factory=list)
    best_ready_range_cm: int = 0
    nearest_required_range_cm: int = 0
    has_any_ready_ranged_action: bool = False
    has_any_ready_melee_action: bool = False
    reason_if_no_legal_action: str | None = None
    distance_to_target_cm: int = 0
    basic_attack_range_cm: int = 0
    melee_engage_distance_cm: int = MELEE_ENGAGE_DISTANCE_CM
    preferred_range_cm: int = 0

    @property
    def has_legal_attack(self) -> bool:
        return bool(self.legal_basic_attack or self.legal_skill_ids)

    def payload(self) -> dict[str, object]:
        return {
            "distance_to_target": int(self.distance_to_target_cm),
            "basic_attack_range_cm": int(self.basic_attack_range_cm),
            "melee_engage_distance_cm": int(self.melee_engage_distance_cm),
            "preferred_range_cm": int(self.preferred_range_cm),
            "best_ready_range_cm": int(self.best_ready_range_cm),
            "best_ready_skill_range_cm": int(self.best_ready_range_cm),
            "nearest_required_range_cm": int(self.nearest_required_range_cm),
            "has_legal_attack": bool(self.has_legal_attack),
            "has_legal_basic_attack": bool(self.legal_basic_attack),
            "has_legal_ranged_skill": bool(self.has_any_ready_ranged_action),
            "has_legal_ranged_action": bool(self.has_any_ready_ranged_action),
            "has_ready_skill": bool(self.legal_skill_ids),
            "has_ready_ranged_action": bool(self.has_any_ready_ranged_action),
            "legal_skill_ids": [int(skill_id) for skill_id in self.legal_skill_ids],
            "legal_projectile_skill_ids": [int(skill_id) for skill_id in self.legal_projectile_skill_ids],
            "reason_if_no_legal_action": self.reason_if_no_legal_action,
        }


def resolve_available_offensive_options(
    *,
    combatant: CombatantRuntime,
    target: CombatantRuntime,
    context: SimulationContext,
) -> OffensiveOptions:
    """Resolve what the combatant can actually do against this target this tick."""

    distance = _distance_cm(combatant, target)
    basic_range = max(0, int(current_basic_attack_range_cm(combatant)))
    preferred_range = max(0, int(combatant.snapshot.preferred_range_cm))
    line_clear = _basic_line_clear(context=context, combatant=combatant, target=target)
    visible = _target_visible(context=context, combatant=combatant, target=target)
    legal_basic = bool(visible and can_basic_attack(combatant, context.current_tick) and distance <= basic_range and line_clear)

    legal_skill_ids: list[int] = []
    legal_projectile_ids: list[int] = []
    ready_ranges: list[int] = []
    ranged_ready = False
    for skill in combatant.snapshot.skills:
        classification = classify_skill(skill)
        if classification is None:
            continue
        if str(skill.target_team).strip().upper() != "ENEMY":
            continue
        skill_range = max(0, int(skill.range_cm))
        if skill_range > basic_range + 80:
            ranged_ready = True
        if can_cast_skill(context=context, caster=combatant, skill=skill, classification=classification, target=target):
            legal_skill_ids.append(int(skill.skill_instance_id))
            ready_ranges.append(skill_range)
            if uses_projectile_behavior(skill):
                legal_projectile_ids.append(int(skill.skill_instance_id))

    if legal_basic:
        ready_ranges.append(basic_range)

    best_ready = max(ready_ranges, default=0)
    if legal_skill_ids:
        nearest_required = min(max(1, int(skill.range_cm)) for skill in combatant.snapshot.skills if int(skill.skill_instance_id) in legal_skill_ids)
    else:
        nearest_required = basic_range
    if legal_basic:
        nearest_required = min(nearest_required or basic_range, basic_range)
    nearest_required = max(0, int(nearest_required))

    reason = None
    if not legal_basic and not legal_skill_ids:
        if not visible:
            reason = "target_not_visible"
        elif distance > max(nearest_required, basic_range):
            reason = "target_outside_melee_range_no_ranged_action"
        elif not line_clear:
            reason = "melee_blocked_by_obstacle"
        else:
            reason = "no_legal_ready_action"

    return OffensiveOptions(
        legal_basic_attack=legal_basic,
        legal_skill_ids=legal_skill_ids,
        legal_projectile_skill_ids=legal_projectile_ids,
        best_ready_range_cm=best_ready,
        nearest_required_range_cm=nearest_required,
        has_any_ready_ranged_action=bool(ranged_ready and legal_skill_ids),
        has_any_ready_melee_action=bool(legal_basic),
        reason_if_no_legal_action=reason,
        distance_to_target_cm=distance,
        basic_attack_range_cm=basic_range,
        melee_engage_distance_cm=MELEE_ENGAGE_DISTANCE_CM,
        preferred_range_cm=preferred_range,
    )


def _target_visible(*, context: SimulationContext, combatant: CombatantRuntime, target: CombatantRuntime) -> bool:
    if context.perception_runtime is None or not context.perception_runtime.has_evaluated_team(combatant.snapshot.team_id):
        return True
    return context.perception_runtime.is_enemy_visible(actor=combatant, enemy=target)


def _basic_line_clear(*, context: SimulationContext, combatant: CombatantRuntime, target: CombatantRuntime) -> bool:
    if context.arena_runtime is None:
        return True
    return context.arena_runtime.has_melee_line_or_contact(
        {"x": int(combatant.position_x_cm), "z": int(combatant.position_z_cm)},
        {"x": int(target.position_x_cm), "z": int(target.position_z_cm)},
    )


def _distance_cm(source: CombatantRuntime, target: CombatantRuntime) -> int:
    dx = int(target.position_x_cm) - int(source.position_x_cm)
    dz = int(target.position_z_cm) - int(source.position_z_cm)
    return int(round(math.sqrt(float(dx * dx + dz * dz))))


__all__ = ["OffensiveOptions", "resolve_available_offensive_options"]
