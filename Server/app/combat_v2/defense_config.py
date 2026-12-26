"""Canonical tuning for active defense and attack phases (ticks, cm, fractions)."""
POSTURE_MAX = 100.0
POSTURE_RECOVERY_PER_TICK = 6.0
POSTURE_RECOVERY_DELAY_TICKS = 12
POSTURE_PRESSURE = {"jab": 8.0, "cross": 14.0, "hook": 24.0, "heavy": 30.0,
                    "counter_punch": 28.0, "tired_light": 6.0, "skill": 30.0}
GUARD_ENTER_COST = 3.0
GUARD_MIN_STAMINA = 10.0
GUARD_DRAIN_PER_TICK = 1.25
BLOCK_STAMINA_COST = 6.0
PERFECT_BLOCK_STAMINA_COST = 3.0
GUARD_MAX_TICKS = 8
GUARD_REENTER_LOCKOUT_TICKS = 4
GUARD_BREAK_LOCKOUT_TICKS = 12
GUARD_BREAK_REACTION_TICKS = 3
GUARD_MOVE_MULTIPLIER = 0.35
GUARD_FRONT_ARC_DEGREES = 160.0
GUARD_DAMAGE_MULTIPLIER = 0.50
GUARD_IMPACT_MULTIPLIER = 0.65
GUARD_KNOCKBACK_MULTIPLIER = 0.50
GUARD_KNOCKDOWN_RESISTANCE = 1.50
PERFECT_BLOCK_WINDOW_TICKS = 1
PERFECT_DAMAGE_MULTIPLIER = 0.15
PERFECT_IMPACT_MULTIPLIER = 0.25
PERFECT_POSTURE_MULTIPLIER = 0.35
PERFECT_KNOCKBACK_MULTIPLIER = 0.20
PERFECT_KNOCKDOWN_RESISTANCE = 2.0
DODGE_ATTEMPT_COST = 6.0
DODGE_WINDOW_TICKS = 2
DODGE_COOLDOWN_TICKS = 12
DODGE_EVASION_MULTIPLIER = 1.35
ATTACK_STARTUP_TICKS = {"jab": 1, "cross": 2, "hook": 4, "heavy": 4,
                        "tired_light": 2, "counter_punch": 0}
ATTACK_RECOVERY_TICKS = {"jab": 2, "cross": 3, "hook": 4, "heavy": 5,
                         "tired_light": 2, "counter_punch": 2}
ATTACK_ACTIVE_TICKS = 1
# Parry is a reserved outcome; no parry roll or retaliation path is implemented.
DEFENSE_OUTCOMES = ("hit", "dodge", "block", "perfect_block", "parry")
