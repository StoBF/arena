"""Canonical conservative hit-location policy; no changes to global combat tuning."""
ZONES = ("HEAD", "TORSO", "ARMS", "LEGS")
# Weights are relative; the guarded-state adjustment is normalized with them.
WEIGHTS = {
    "jab": (25, 55, 10, 10), "cross": (25, 50, 15, 10),
    "hook": (35, 45, 10, 10), "heavy": (20, 50, 15, 15),
    "tired_light": (5, 60, 25, 10), "counter_punch": (20, 50, 15, 15),
}
DEFAULT_WEIGHTS = (20, 50, 15, 15)
GUARDED_TORSO_WEIGHT_BONUS = 5
# Damage, impact, posture pressure, knockdown pressure.
MODIFIERS = {"HEAD": (1.10, 1.20, 1.0, 1.05), "TORSO": (1.0, 1.0, 1.0, 1.0),
             "ARMS": (.95, .95, 1.10, 1.0), "LEGS": (.95, 1.0, 1.0, 1.10)}
SLOT_COVERAGE = {"helmet": ("HEAD",), "visor": ("HEAD",), "spacesuit": ("TORSO",), "boots": ("LEGS",)}
MIN_ARMOR_MULTIPLIER = .5
MAX_ARMOR_IMPACT_RESISTANCE = 2.0
LOCALIZED_DURATION_TICKS = 4
LOCALIZED_COOLDOWN_TICKS = 12
LOCALIZED_MAGNITUDE = .05
LOCALIZED_EFFECTS = {"HEAD": "HEAD_HIT", "ARMS": "ARM_HIT", "LEGS": "LEG_HIT"}

# Reserved metadata/perk names: ordinary AI never supplies or consumes targeting.
# The snapshot perk map already transports these without production perk IDs.
RESERVED_TARGETING_FIELDS = ("target_zone", "preferred_zone", "called_shot")
PERK_HOOKS = ("head_damage_multiplier", "head_impact_multiplier", "arm_resistance",
              "leg_resistance", "zone_armor_bonus", "called_shot_accuracy",
              "localized_effect_resistance")
# called_shot_accuracy is intentionally inactive until called shots are implemented.

MIN_HEAD_PERK_MULTIPLIER = 0.5
MAX_HEAD_PERK_MULTIPLIER = 2.0
MAX_LIMB_RESISTANCE = 0.25
MAX_ZONE_ARMOR_BONUS = 0.25
PROTECTED_DAMAGE_MULTIPLIER = 0.9
PROTECTED_IMPACT_RESISTANCE = 1.1
