"""
Stable tactical marker categories emitted by ``BattleSimulator`` for recap / debrief.

Presentation strings (battle log ``note``) may change; these IDs should stay stable.
"""
from __future__ import annotations

from typing import FrozenSet

# First-class categories (MVP)
DIRECTIVE_FOCUS = "directive_focus"
TRUST_ASSIST = "trust_assist"
PROTECT = "protect"
INTERCEPT = "intercept"
REACTION_TRIGGER = "reaction_trigger"
PANIC = "panic"
BROKEN_WILL = "broken_will"
FATIGUE = "fatigue"
PLAN_FOLLOW = "plan_follow"
PLAN_BREAK = "plan_break"
SUPPORT_HEAL = "support_heal"
TARGET_SHIFT = "target_shift"

# Temperament / loyalty emotional beats (MVP storytelling for debrief)
LOYALTY_STEADY = "loyalty_steady"
VENGEANCE_SURGE = "vengeance_surge"
ALLY_DEATH_SHOCK = "ally_death_shock"
CAUTIOUS_REGROUP = "cautious_regroup"
PROTECTIVE_INSTINCT = "protective_instinct"
AGGRESSIVE_PRESS = "aggressive_press"

ALL_CATEGORIES: FrozenSet[str] = frozenset(
    {
        DIRECTIVE_FOCUS,
        TRUST_ASSIST,
        PROTECT,
        INTERCEPT,
        REACTION_TRIGGER,
        PANIC,
        BROKEN_WILL,
        FATIGUE,
        PLAN_FOLLOW,
        PLAN_BREAK,
        SUPPORT_HEAL,
        TARGET_SHIFT,
        LOYALTY_STEADY,
        VENGEANCE_SURGE,
        ALLY_DEATH_SHOCK,
        CAUTIOUS_REGROUP,
        PROTECTIVE_INSTINCT,
        AGGRESSIVE_PRESS,
    }
)


def category_to_recap_bucket(category: str) -> str:
    """Map marker category to recap phase-stat buckets (legacy tag names)."""
    if category == DIRECTIVE_FOCUS:
        return "directive"
    if category == TRUST_ASSIST:
        return "trust"
    if category == PROTECT:
        return "protect"
    if category == INTERCEPT:
        return "intercept"
    if category == REACTION_TRIGGER:
        return "reaction"
    if category == PANIC:
        return "panic"
    if category == BROKEN_WILL:
        return "broken_will"
    if category == FATIGUE:
        return "fatigue"
    if category == PLAN_BREAK:
        return "plan_break"
    if category == PLAN_FOLLOW:
        return "discipline"
    if category == SUPPORT_HEAL:
        return "support"
    if category == TARGET_SHIFT:
        return "target_shift"
    if category in (
        LOYALTY_STEADY,
        VENGEANCE_SURGE,
        ALLY_DEATH_SHOCK,
        CAUTIOUS_REGROUP,
        PROTECTIVE_INSTINCT,
        AGGRESSIVE_PRESS,
    ):
        return "emotion"
    return "other"
