"""
Hero pair trust — tiers, labels, and planning API summaries.

Trust is stored as integer ``trust_points`` per unordered hero pair (0–TRUST_MAX).
Bonuses in battle use **tiers** (0–3) derived from points; simulation does **not**
apply raw damage multipliers from trust (coordination-only hooks).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

TRUST_MAX: int = 100
MIN_ROUNDS_FOR_TRUST_GAIN: int = 3

TIER_THRESHOLDS: Tuple[int, ...] = (0, 26, 52, 78)


def normalize_pair(hero_a_id: int, hero_b_id: int) -> Tuple[int, int]:
    x, y = int(hero_a_id), int(hero_b_id)
    if x == y:
        raise ValueError("trust pair requires two distinct heroes")
    return (x, y) if x < y else (y, x)


def tier_from_points(points: int) -> int:
    p = max(0, min(TRUST_MAX, int(points)))
    if p >= TIER_THRESHOLDS[3]:
        return 3
    if p >= TIER_THRESHOLDS[2]:
        return 2
    if p >= TIER_THRESHOLDS[1]:
        return 1
    return 0


def synergy_badge_text(tier: int) -> str:
    if tier <= 0:
        return ""
    return ("Bond I", "Bond II", "Bond III")[min(tier - 1, 2)]


def trust_gain_increment(current_points: int) -> int:
    if current_points >= TRUST_MAX:
        return 0
    headroom = TRUST_MAX - current_points
    raw = max(1, min(4, 8 - current_points // 15))
    return min(raw, headroom)


def build_ally_synergy_entries(
    ally_hero_ids: List[int],
    trust_lookup: Dict[Tuple[int, int], int],
) -> List[Dict[str, Any]]:
    ids = [int(x) for x in ally_hero_ids if int(x) > 0]
    out: List[Dict[str, Any]] = []
    for h in ids:
        best = 0
        best_partner: Optional[int] = None
        for o in ids:
            if o == h:
                continue
            a, b = normalize_pair(h, o)
            pts = int(trust_lookup.get((a, b), 0))
            if pts > best:
                best = pts
                best_partner = o
            elif pts == best and pts > 0 and best_partner is not None and o < best_partner:
                best_partner = o
        tier = tier_from_points(best)
        row: Dict[str, Any] = {
            "hero_id": h,
            "bond_points": best,
            "tier": tier,
            "badge": synergy_badge_text(tier),
        }
        if best_partner is not None:
            row["best_partner_id"] = int(best_partner)
        out.append(row)
    return out


def build_ally_pair_bonds(
    ally_hero_ids: List[int],
    trust_lookup: Dict[Tuple[int, int], int],
) -> List[Dict[str, Any]]:
    """
    Compact pair list for planning UIs (Protect Ally picker, tooltips).
    One row per unordered pair on the ally roster; small n keeps payload tiny.
    """
    ids = sorted({int(x) for x in ally_hero_ids if int(x) > 0})
    out: List[Dict[str, Any]] = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            lo, hi = ids[i], ids[j]
            a, b = normalize_pair(lo, hi)
            pts = int(trust_lookup.get((a, b), 0))
            tier = tier_from_points(pts)
            out.append(
                {
                    "hero_low_id": lo,
                    "hero_high_id": hi,
                    "bond_points": pts,
                    "tier": tier,
                    "badge": synergy_badge_text(tier),
                }
            )
    return out
