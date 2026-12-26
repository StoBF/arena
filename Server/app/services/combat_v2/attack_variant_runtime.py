"""Deterministic semantic basic-attack variant selection."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

import hashlib
from dataclasses import dataclass

from app.services.combat_v2.runtime_models import CombatantRuntime
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.stamina_runtime import stamina_ratio


@dataclass(frozen=True, slots=True)
class BasicAttackVariant:
    """Semantic attack variant emitted for replay presentation."""

    variant: str
    animation_hint: str


_ANIMATION_HINT_BY_VARIANT: dict[str, str] = {
    "jab": "basic_jab",
    "cross": "basic_cross",
    "hook": "basic_hook",
    "heavy": "basic_heavy",
    "tired_light": "basic_tired_light",
    "counter_punch": "counter_punch",
}


@causal_producer
def select_basic_attack_variant(
    *, context: SimulationContext, attacker: CombatantRuntime, target: CombatantRuntime,
) -> BasicAttackVariant:
    selected = preview_basic_attack_variant(context=context, attacker=attacker, target=target)
    if attacker.injuries:
        from app.services.combat_v2.injury_ai_runtime import comparison
        baseline = preview_basic_attack_variant(context=context, attacker=attacker, target=target, injury_enabled=False)
        context.record_decision_trace(actor=attacker, target=target.snapshot.combatant_id, reason="injury_ai_decision",
            raw_payload=comparison(attacker,"variant",baseline.variant,selected.variant,"injury_light_attack_preference"))
    attacker.last_basic_attack_variant = selected.variant
    return selected


def preview_basic_attack_variant(
    *,
    context: SimulationContext,
    attacker: CombatantRuntime,
    target: CombatantRuntime,
    injury_enabled: bool = True,
) -> BasicAttackVariant:
    """Return a deterministic semantic basic-attack variant.

    The semantic variant also selects impact tuning; damage and hit chance
    remain independent of impact.
    """

    pool = _variant_pool(attacker)
    if not pool:
        pool = ["jab"]
    index = _deterministic_index(
        context=context,
        attacker=attacker,
        target=target,
        pool_size=len(pool),
    )
    variant = str(pool[index])
    previous = str(attacker.last_basic_attack_variant or "")
    unique_variants = sorted(set(pool))
    if variant == previous and len(unique_variants) > 1:
        variant = str(pool[(index + 1) % len(pool)])
    if injury_enabled:
        from app.services.combat_v2.injury_ai_runtime import light_variant
        variant = light_variant(context, attacker, variant, pool)
    return BasicAttackVariant(
        variant=variant,
        animation_hint=_ANIMATION_HINT_BY_VARIANT.get(variant, "basic_attack"),
    )


def _variant_pool(attacker: CombatantRuntime) -> list[str]:
    role = str(attacker.snapshot.primary_role or "").strip().lower()
    ratio = stamina_ratio(attacker)
    if ratio < 0.15:
        return ["tired_light"]
    if ratio < 0.35:
        return ["tired_light", "jab", "tired_light"]
    if ratio < 0.60:
        if role in {"vanguard", "tank", "guardian"}:
            return ["hook", "cross", "jab", "hook"]
        return ["jab", "cross", "hook", "jab"]
    if role in {"vanguard", "tank", "guardian"}:
        return ["hook", "heavy", "cross", "jab", "heavy", "hook"]
    if role in {"controller", "support"}:
        return ["jab", "cross", "jab", "hook"]
    if role in {"striker", "assassin", "duelist", "ranger", "ranged"}:
        return ["jab", "cross", "hook", "jab", "cross", "heavy"]
    return ["jab", "cross", "hook", "jab", "heavy"]

@causal_producer
def _deterministic_index(
    *,
    context: SimulationContext,
    attacker: CombatantRuntime,
    target: CombatantRuntime,
    pool_size: int,
) -> int:
    if pool_size <= 1:
        return 0
    parts = (
        str(context.seed_fingerprint),
        str(context.battle_uuid),
        str(int(context.current_tick)),
        attacker.snapshot.combatant_id,
        target.snapshot.combatant_id,
        str(int(attacker.next_basic_attack_tick)),
        str(attacker.last_basic_attack_variant or ""),
    )
    digest = hashlib.sha256("|".join(parts).encode("utf-8")).digest()
    value = int.from_bytes(digest[:8], byteorder="big", signed=False)
    return int(value % int(pool_size))


__all__ = ["BasicAttackVariant", "select_basic_attack_variant"]
