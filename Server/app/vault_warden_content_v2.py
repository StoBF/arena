"""Unpublished local Vault Warden r2 candidate.

This builds a detached definition for verification only. The canonical
installer and existing boss identity remain on r1 until the complete r2
combat, replay, balance and lifecycle gates have passed.
"""
from __future__ import annotations

import copy

from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.vault_warden_kit_v2 import (
    ATTACKS, EXPOSURE_SECONDS, PHASE_WEIGHTS, PLATE_REDUCTION, REVISION,
    SPECIAL_INTERVAL_SECONDS, build_boss_combatant, prototype_warden_specials,
)
from app.services.mvp_raid_input import boss_definition, digest


def _ratio(value):
    return {"numerator": value.numerator, "denominator": value.denominator}


def candidate_definition(material_snapshot: dict) -> dict:
    """Build the exact proposed r2 while retaining r1 reward/identity policy."""
    definition = copy.deepcopy(boss_definition(material_snapshot))
    snapshot = CombatantSnapshot.model_validate(build_boss_combatant())
    snapshot = prototype_warden_specials(snapshot)
    # model_copy is used by the experimental builder; validate the full wire
    # representation before it can enter any test or future frozen policy.
    raw = CombatantSnapshot.model_validate(snapshot.model_dump(mode="json")).model_dump(mode="json")
    policy = definition["policy_snapshot"]
    policy.pop("content_sha256", None)
    policy.update(content_revision=REVISION, presentation_boss_key="raid_boss.vault_warden_v2",
        boss_combatant=raw,
        description="Experimental Vault Warden with punches, specials and changing armor. Nonfatal local raid.",
        description_localized={
            "en": "Experimental Vault Warden with punches, specials and changing armor. Nonfatal local raid.",
            "uk": "Експериментальний Вартовий Сховища з ударами, особливими атаками та змінним захистом. Локальний рейд без остаточної смерті.",
            "pl": "Eksperymentalny Strażnik Skarbca z ciosami, atakami specjalnymi i zmiennym pancerzem. Lokalny rajd bez trwałej śmierci.",
        },
        experimental_kit={
            "revision": REVISION,
            "attacks": {key: {"damage_multiplier": _ratio(attack.damage_multiplier),
                "windup_seconds": _ratio(attack.windup_seconds), "active_seconds": _ratio(attack.active_seconds),
                "recovery_seconds": _ratio(attack.recovery_seconds), "cooldown_seconds": _ratio(attack.cooldown_seconds),
                "stamina_fraction": _ratio(attack.stamina_fraction), "reach_multiplier": _ratio(attack.reach_multiplier),
                "shape": attack.shape} for key, attack in ATTACKS.items()},
            "phase_weights": [list(weights) for weights in PHASE_WEIGHTS],
            "frontal_reduction": [_ratio(value) for value in PLATE_REDUCTION],
            "exposure_seconds": [_ratio(value) for value in EXPOSURE_SECONDS],
            "shared_special_interval_seconds": _ratio(SPECIAL_INTERVAL_SECONDS),
            "publication": "NOT_APPROVED_EXPERIMENTAL",
        })
    policy["content_sha256"] = digest(policy)
    definition["balance_policy_version"] = REVISION
    return definition
