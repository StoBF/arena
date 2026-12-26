"""Exact-r2 defensive state at the existing damage and event boundaries.

Damage is modified once after ordinary critical/zone/armor processing and
before the existing guard resolver. Phase events follow the damage event that
crossed the threshold. This module never derives a direction for an AoE or
periodic effect and does not control targeting, hit chance, or displacement.
"""
from __future__ import annotations

from fractions import Fraction

from app.schemas.combat_v2_events import CombatV2EventType
from app.services.combat_v2.vault_warden_kit_v2 import (
    CORE_DAMAGE_MULTIPLIER, PLATE_REDUCTION, is_warden_r2, in_frontal_facing_deg,
)


def exposed(target, tick: int) -> bool:
    start, end = target.warden_exposure_start_tick, target.warden_exposure_end_tick
    return start is not None and end is not None and start <= tick < end and target.hp > 0


def scale_damage(amount: int, factor: Fraction, *, precise: bool) -> int:
    """The r2 content constants are exact fractions, not binary64 inputs."""
    if precise:
        from app.services.combat_v2.precision_numeric import bounded, public_integer
        public_integer(amount, "warden.direct.input")
        return public_integer(max(1, round(bounded(Fraction(amount) * factor, "warden.direct"))),
                              "warden.direct.result")
    return max(1, round(amount * factor))


def multiplier(target, tick: int, *, zone: str | None,
               incoming_direction: tuple[int, int] | None) -> tuple[Fraction, str | None]:
    if not is_warden_r2(target.snapshot) or target.hp <= 0:
        return Fraction(1), None
    if exposed(target, tick):
        return (CORE_DAMAGE_MULTIPLIER, "exposed_core") if zone == "TORSO" else (Fraction(1), None)
    if incoming_direction is None or incoming_direction == (0, 0):
        return Fraction(1), None
    if in_frontal_facing_deg(target.facing_deg, incoming_direction):
        return Fraction(1) - PLATE_REDUCTION[target.warden_phase], "stone_plates"
    return Fraction(1), None


def sync_after_damage(context, target) -> None:
    """Emit each crossed live phase in order after its causal damage event."""
    if not is_warden_r2(target.snapshot):
        return
    if target.hp <= 0:
        target.warden_exposure_start_tick = target.warden_exposure_end_tick = None
        return
    maximum = int(target.snapshot.max_hp)
    assert maximum > 0 and 0 <= target.warden_phase <= 2
    for phase, numerator, denominator, threshold in ((1, 3, 5, 60), (2, 3, 10, 30)):
        if target.warden_phase == phase - 1 and int(target.hp) * denominator <= maximum * numerator:
            previous = target.warden_phase
            target.warden_phase = phase
            context.emitter.emit(tick=context.current_tick, phase=context.current_phase,
                event_type=CombatV2EventType.PHASE_CHANGED, actor=target, targets=[target],
                payload={"warden_phase": phase, "previous_warden_phase": previous,
                         "threshold_pct": threshold, "remaining_hp": int(target.hp),
                         "target_id": target.snapshot.combatant_id,
                         "content_revision": "mvp-vault-warden-r2"},
                presentation_hints={"animation_hint": "warden_phase_change"})
