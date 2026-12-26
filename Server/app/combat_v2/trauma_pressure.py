"""Pure, RNG-free evaluator shared by the frozen shadow audit and live runtime."""
from __future__ import annotations

import math
from app.services.combat_v2 import trauma_config as C
from app.services.combat_v2.anatomy_policy import FAMILIES


def pressure(*, damage: float, max_hp: int, zone: str, impact_ratio: float = 0,
             knockdown: bool = False, outcome: str = "hit", armor: float = 1,
             armor_impact: float = 1, dealt: float = 1, received: float = 1,
             resistance: float = 0) -> dict:
    """Damage already includes crit/coverage/block; impact enters exactly once.

    Additional coverage and defense factors describe reduced tissue exposure.
    Crit, chains, counters and punish receive no additional hidden bonus.
    """
    zone = FAMILIES.get(zone, zone)
    eligible = damage > 0 and zone in C.ZONES and outcome in C.DEFENSE_MODIFIERS
    damage_part = C.DAMAGE_FRACTION_SCALE * max(0, damage) / max(1, max_hp) if eligible else 0.0
    impact_part = min(C.IMPACT_CAP, C.IMPACT_SCALE * max(0, impact_ratio)
                      + C.KNOCKDOWN_PRESSURE * bool(knockdown)) if eligible else 0.0
    armor_factor = math.sqrt(max(0.5, min(1, armor)) / max(1, min(2, armor_impact)))
    defense_factor = C.DEFENSE_MODIFIERS.get(outcome, 0.0)
    zone_factor = C.ZONE_MULTIPLIERS.get(zone, 0.0)
    perk_factor = max(0, min(2, dealt)) * max(0, min(2, received)) * (1 - max(0, min(1, resistance)))
    added = min(C.SINGLE_HIT_CAP, (damage_part + impact_part) * armor_factor * defense_factor * zone_factor * perk_factor)
    return dict(trauma_added=round(added, 6), trauma_damage_component=round(damage_part, 6),
                trauma_impact_component=round(impact_part, 6), trauma_zone_multiplier=zone_factor,
                trauma_armor_modifier=round(armor_factor, 6), trauma_defense_modifier=defense_factor,
                trauma_perk_modifier=round(perk_factor, 6))
