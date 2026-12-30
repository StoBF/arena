"""HP that survives a battle and returns with time. Pure arithmetic, no I/O.

HP is carried as a share of the maximum (parts per million), because the
maximum in the hero list and the maximum in a battle differ by equipment and
perks. Every rounding goes down, so an unhealed hero is never shown as full.
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import math

from app.domain.management_health import ManagementHealthError, health_reference

FULL = 1_000_000


@dataclass(frozen=True)
class HpRules:
    full_recovery_seconds: int
    full_restore_gold: int
    min_after_battle_ppm: int

    def __post_init__(self):
        if (type(self.full_recovery_seconds) is not int or self.full_recovery_seconds < 1
                or type(self.full_restore_gold) is not int or self.full_restore_gold < 1
                or type(self.min_after_battle_ppm) is not int
                or not 0 < self.min_after_battle_ppm <= FULL):
            raise ValueError("Invalid hero HP rules")


def share(hp, maximum):
    """hp/maximum in parts per million, rounded down."""
    if maximum <= 0:
        raise ValueError("Maximum HP must be positive")
    return max(0, min(FULL, int(hp) * FULL // int(maximum)))


def after_battle(final_hp, maximum, rules):
    return max(rules.min_after_battle_ppm, share(final_hp, maximum))


def points(ppm, maximum):
    """Whole HP for a living hero; equals the maximum only at a full share."""
    if ppm >= FULL:
        return maximum
    return max(1, min(maximum - 1, ppm * maximum // FULL))


def recovered(start_ppm, marked_at, now, rules):
    if start_ppm >= FULL or marked_at is None:
        return min(FULL, start_ppm)
    if marked_at.tzinfo is None:
        marked_at = marked_at.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    elapsed = now - marked_at
    micros = max(0, (elapsed.days * 86400 + elapsed.seconds) * 1_000_000 + elapsed.microseconds)
    return min(FULL, start_ppm + micros // rules.full_recovery_seconds)


def current_share(hero, now: datetime, rules):
    """HP share of a Hero-like row at a moment of server time."""
    if bool(getattr(hero, "is_dead", False)) or bool(getattr(hero, "is_permadead", False)):
        return 0
    start = getattr(hero, "battle_hp_ppm", None)
    if start is None:
        try:
            health = health_reference(hero)
        except ManagementHealthError:
            # Such a hero has always entered PvP with full HP. Its broken
            # record must not become a reason to weaken it.
            return FULL
        start = share(health.current_hp, health.max_hp)
    return recovered(max(rules.min_after_battle_ppm, start), getattr(hero, "hp_marked_at", None), now, rules)


def seconds_to_full(ppm, rules):
    return math.ceil((FULL - min(FULL, ppm)) * rules.full_recovery_seconds / FULL)


def restore_price(ppm, rules):
    """Whole gold for the missing share, rounded up; nothing at full HP."""
    missing = FULL - min(FULL, ppm)
    return -(-missing * rules.full_restore_gold // FULL)
