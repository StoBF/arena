"""Canonical bounded basic-attack continuation and tactical initiative."""
CHAIN_ALLOWED_TRANSITIONS = {"jab": ("jab", "cross", "hook"), "cross": ("hook",)}
CHAIN_BLOCK_TRANSITIONS = {"jab": ("jab", "cross")}
CHAIN_WINDOW_TICKS = 3
CHAIN_MIN_RECOVERY_TICKS = 1
MAX_CHAIN_DEPTH = 2
CHAIN_STAMINA_MODIFIER = 1.0
CHAIN_WILLINGNESS_MODIFIER = 0.0
INITIATIVE_TICKS = {"successful_hit": 4, "perfect_block": 5, "parry": 6, "successful_dodge": 4, "guard_break": 5}
