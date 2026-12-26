"""Battle-local trauma policy; shadow candidates precede gameplay activation."""
ZONES = ("HEAD", "TORSO", "ARMS", "LEGS")
SEVERITIES = ("MINOR", "MODERATE", "SEVERE")
CANDIDATE_THRESHOLDS = {
    "sensitive": (18.0, 35.0, 65.0),
    "bounded": (25.0, 45.0, 75.0),
    "conservative": (30.0, 55.0, 85.0),
}
TRAUMA_CAP = 100.0
SINGLE_HIT_CAP = 30.0
DAMAGE_FRACTION_SCALE = 100.0
IMPACT_SCALE = 2.0
IMPACT_CAP = 6.0
KNOCKDOWN_PRESSURE = 2.0
ZONE_MULTIPLIERS = {zone: 1.0 for zone in ZONES}
DEFENSE_MODIFIERS = {"hit": 1.0, "block": 0.5, "perfect_block": 0.2}
THRESHOLDS = CANDIDATE_THRESHOLDS["conservative"]
INJURY_PENALTIES = {"MINOR": 0.04, "MODERATE": 0.08, "SEVERE": 0.12}
MAX_INJURY_PENALTY = 0.12
PERK_HOOKS = ("trauma_dealt_multiplier", "trauma_received_multiplier",
              "head_trauma_resistance", "torso_trauma_resistance",
              "arm_trauma_resistance", "leg_trauma_resistance",
              "injury_threshold_multiplier", "injury_effect_resistance")

