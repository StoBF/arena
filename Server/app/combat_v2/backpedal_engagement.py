"""Phase 8C: bounded backpedal bonus, re-engagement pressure, and chase hints (server-side, deterministic)."""

from __future__ import annotations

from app.services.combat_v2.causal_trace import producer as causal_producer

from app.services.combat_v2.effect_runtime import (
    current_basic_attack_range_cm,
    current_move_speed_cm_per_tick,
)
from app.services.combat_v2.runtime_models import CombatantRuntime

# --- Backpedal bonus budget (per combatant, window + cooldown) ---
BACKPEDAL_MAX_BONUS_TICKS = 25
BACKPEDAL_WINDOW_TICKS = 80
BACKPEDAL_COOLDOWN_TICKS = 40
BACKPEDAL_MIN_MOVE_DELTA_CM = 4

# --- Re-engagement after prolonged retreat ---
MAX_CONTINUOUS_RETREAT_TICKS = 35
LOW_HP_DESPERATION_REENGAGE_TICKS = 60
REENGAGE_EXTRA_RANGE_CM = 80

# --- Stalemate detection (both retreating) ---
BOTH_RETREATING_MIN_TICKS = 12

# --- Anti-stall: long stretches without successful damage while target is visible ---
ANTI_STALL_DAMAGE_PRESSURE_TICKS = 90
ANTI_STALL_DAMAGE_REENGAGE_TICKS = 140


def sync_backpedal_window(*, combatant: CombatantRuntime, tick: int) -> None:
    """Roll accounting window forward; reset bonus tick usage when a window ends."""

    if combatant.backpedal_window_started_tick is None:
        combatant.backpedal_window_started_tick = int(tick)
        combatant.backpedal_ticks_used_current_window = 0
        return
    started = int(combatant.backpedal_window_started_tick)
    if int(tick) - started >= BACKPEDAL_WINDOW_TICKS:
        combatant.backpedal_window_started_tick = int(tick)
        combatant.backpedal_ticks_used_current_window = 0


def backpedal_ticks_remaining_in_window(combatant: CombatantRuntime) -> int:
    return max(0, BACKPEDAL_MAX_BONUS_TICKS - int(combatant.backpedal_ticks_used_current_window))


@causal_producer
def evaluate_backpedal_bonus(
    *,
    combatant: CombatantRuntime,
    tick: int,
    moved_away: bool,
    blocked: bool,
    actual_move_delta_cm: int,
) -> tuple[bool, str | None]:
    """
    Return (bonus_active, forced_end_reason).

    Bonus is the x2 defense/evasion profile used by damage_resolution; movement may still be retreat/kite.
    """

    if combatant.state == "dead" or int(combatant.hp) <= 0:
        return False, "dead"
    if combatant.control_state in {"stun", "root"}:
        return False, "control_blocks_backpedal"
    if int(tick) < int(combatant.backpedal_cooldown_until_tick):
        return False, "backpedal_cooldown"
    if int(combatant.backpedal_ticks_used_current_window) >= BACKPEDAL_MAX_BONUS_TICKS:
        return False, "backpedal_budget_exhausted"
    if blocked:
        return False, "backpedal_blocked"
    if not moved_away:
        return False, "not_moving_away"
    if int(actual_move_delta_cm) < BACKPEDAL_MIN_MOVE_DELTA_CM:
        return False, "not_moving_away"
    return True, None


def note_backpedal_bonus_tick(*, combatant: CombatantRuntime, tick: int) -> None:
    """Consume one bonus tick and arm cooldown when the window budget is exhausted."""

    combatant.backpedal_ticks_used_current_window = int(combatant.backpedal_ticks_used_current_window) + 1
    combatant.last_backpedal_bonus_tick = int(tick)
    combatant.backpedal_bonus_ticks_total += 1
    if int(combatant.backpedal_ticks_used_current_window) >= BACKPEDAL_MAX_BONUS_TICKS:
        combatant.backpedal_cooldown_until_tick = int(tick) + BACKPEDAL_COOLDOWN_TICKS
        combatant.backpedal_budget_exhausted_count += 1


def _role_family(combatant: CombatantRuntime) -> str:
    role = str(combatant.snapshot.primary_role or "").strip().lower()
    if role in {"vanguard", "tank", "guardian"}:
        return "vanguard"
    if role in {"controller", "control", "mage", "caster"}:
        return "controller"
    if role in {"support", "healer", "transfer"}:
        return "support"
    if role in {"striker", "assassin", "ranger", "ranged"}:
        return "striker"
    return "other"


def _reengage_rank(combatant: CombatantRuntime) -> tuple[int, int, int, str]:
    role = _role_family(combatant)
    role_rank = {"vanguard": 0, "striker": 1, "other": 2, "controller": 4, "support": 5}.get(role, 3)
    return (
        role_rank,
        -int(combatant.snapshot.initiative),
        -int(combatant.damage_dealt),
        str(combatant.snapshot.combatant_id),
    )


def _distance_cm(combatant: CombatantRuntime, target: CombatantRuntime) -> int:
    from app.services.combat_v2.qualified_contract import active
    if active(combatant):
        from app.services.combat_v2.qualified_geometry import distance
        return distance(combatant.position_x_cm, combatant.position_z_cm, target.position_x_cm, target.position_z_cm)
    dx = int(target.position_x_cm) - int(combatant.position_x_cm)
    dz = int(target.position_z_cm) - int(combatant.position_z_cm)
    return int(round(float(dx * dx + dz * dz) ** 0.5))


def _has_long_range_enemy_skill(*, combatant: CombatantRuntime, distance_cm: int) -> bool:
    """True if an enemy-targeting skill could plausibly apply pressure without closing to melee."""

    melee = max(0, int(current_basic_attack_range_cm(combatant)))
    for skill in combatant.snapshot.skills:
        if str(skill.target_team).strip().upper() != "ENEMY":
            continue
        r = int(skill.range_cm)
        if r <= 0:
            continue
        if r >= max(distance_cm - 40, melee + 120):
            return True
    return False


@causal_producer
def should_force_reengage_approach(
    *,
    combatant: CombatantRuntime,
    target: CombatantRuntime,
) -> tuple[bool, str | None]:
    """
    If True, tactical movement should prefer approach/engage over retreat/kite for this tick.

    Deterministic: uses continuous retreat ticks, HP, ranks, and combatant ids.
    """

    if not bool(combatant.target_visible):
        return False, None
    if target.state == "dead" or int(target.hp) <= 0:
        return False, None

    distance_cm = _distance_cm(combatant, target)
    melee = max(0, int(current_basic_attack_range_cm(combatant)))
    reengage_line = max(int(combatant.snapshot.preferred_range_cm or 0), melee) + REENGAGE_EXTRA_RANGE_CM
    if distance_cm <= reengage_line and distance_cm <= melee + 40:
        # Already close enough to threaten; do not force approach based on retreat timers.
        return False, None

    if _has_long_range_enemy_skill(combatant=combatant, distance_cm=distance_cm):
        return False, None

    max_hp = max(1, int(combatant.snapshot.max_hp))
    hp_pct = float(combatant.hp) / float(max_hp)
    from app.services.combat_v2.tactical_contract import active as tactical
    if tactical():
        from app.services.combat_v2.qualified_ai import hp_ratio
        hp_pct = hp_ratio(combatant)

    both_retreating = int(combatant.continuous_retreat_ticks) >= BOTH_RETREATING_MIN_TICKS and int(
        target.continuous_retreat_ticks
    ) >= BOTH_RETREATING_MIN_TICKS
    if both_retreating:
        rc = _reengage_rank(combatant)
        rt = _reengage_rank(target)
        if rc < rt or (rc == rt and str(combatant.snapshot.combatant_id) < str(target.snapshot.combatant_id)):
            return True, "reengage_both_retreating"
        return False, None

    if int(combatant.continuous_retreat_ticks) >= MAX_CONTINUOUS_RETREAT_TICKS:
        return True, "reengage_after_retreat_budget"

    from fractions import Fraction
    if hp_pct <= (Fraction('.18') if tactical() else 0.18) and int(combatant.continuous_retreat_ticks) >= LOW_HP_DESPERATION_REENGAGE_TICKS:
        return True, "reengage_desperation"

    if int(combatant.ticks_without_damage) >= ANTI_STALL_DAMAGE_REENGAGE_TICKS and distance_cm > melee + 55:
        return True, "reengage_anti_stall_no_damage"

    return False, None


@causal_producer
def should_pressure_chase_target(*, combatant: CombatantRuntime, target: CombatantRuntime) -> bool:
    """True when attacker should use pressure/chase framing against a retreating target."""

    if target.state == "dead" or int(target.hp) <= 0:
        return False

    if bool(target.is_backpedaling):
        my_speed = int(current_move_speed_cm_per_tick(combatant))
        their_speed = int(current_move_speed_cm_per_tick(target))
        return my_speed + 3 >= their_speed

    if not bool(combatant.target_visible):
        return False

    distance_cm = _distance_cm(combatant, target)
    melee = max(0, int(current_basic_attack_range_cm(combatant)))
    if int(combatant.ticks_without_damage) >= ANTI_STALL_DAMAGE_PRESSURE_TICKS and distance_cm > melee + 15:
        return True

    return False
