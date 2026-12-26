"""
Tactical market / reputation profile (MVP).

Explainable dimensions derived from battle recaps, trust pairs, and hero metadata.
Not a price engine — no automatic economy balancing.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Set

from app.domain.temperament import (
    AGGRESSIVE,
    CAUTIOUS,
    LOYAL,
    PROTECTIVE,
    STEADFAST,
    UNSTABLE,
    VENGEFUL,
    derive_temperament,
)
from app.domain.tactical_marker_categories import (
    AGGRESSIVE_PRESS,
    BROKEN_WILL,
    DIRECTIVE_FOCUS,
    FATIGUE,
    INTERCEPT,
    PANIC,
    PLAN_BREAK,
    PLAN_FOLLOW,
    PROTECT,
    SUPPORT_HEAL,
    TARGET_SHIFT,
    TRUST_ASSIST,
    category_to_recap_bucket,
)


@dataclass
class HeroBattleRollup:
    """Per-hero aggregates from completed tactical battles (bounded scan)."""

    battles_total: int = 0
    battles_won: int = 0
    plan_follow: int = 0
    plan_break: int = 0
    panic: int = 0
    protect: int = 0
    intercept: int = 0
    support_heal: int = 0
    trust_assist: int = 0
    directive_focus: int = 0
    target_shift: int = 0
    aggressive_press: int = 0
    broken_will: int = 0
    fatigue: int = 0
    emotion: int = 0


# Confidence buckets for player-facing copy
CONF_LOW = "low"
CONF_MEDIUM = "medium"
CONF_HIGH = "high"

# Minimum sample before we trust per-battle ratios heavily
MIN_BATTLES_FOR_RATIO = 3
MIN_MARKER_EVENTS = 8
HIGH_BATTLE_COUNT = 12

# Soft demand tier — not a price
DEMAND_DEVELOPING = "developing"
DEMAND_MODERATE = "moderate"
DEMAND_NOTABLE = "notable"


def _clamp_int(x: float, lo: int = 0, hi: int = 100) -> int:
    return int(max(lo, min(hi, round(x))))


def _confidence_from_samples(battles: int, marker_events: int) -> str:
    if battles < MIN_BATTLES_FOR_RATIO or marker_events < MIN_MARKER_EVENTS:
        return CONF_LOW
    if battles >= HIGH_BATTLE_COUNT and marker_events >= 40:
        return CONF_HIGH
    return CONF_MEDIUM


def _rollup_marker_events(r: HeroBattleRollup) -> int:
    return (
        r.plan_follow
        + r.plan_break
        + r.panic
        + r.protect
        + r.intercept
        + r.support_heal
        + r.trust_assist
        + r.directive_focus
        + r.target_shift
        + r.aggressive_press
        + r.broken_will
        + r.fatigue
        + r.emotion
    )


def _inc_cat(r: HeroBattleRollup, cat: str) -> None:
    c = str(cat or "")
    if c == PLAN_FOLLOW:
        r.plan_follow += 1
    elif c == PLAN_BREAK:
        r.plan_break += 1
    elif c == PANIC:
        r.panic += 1
    elif c == PROTECT:
        r.protect += 1
    elif c == INTERCEPT:
        r.intercept += 1
    elif c == SUPPORT_HEAL:
        r.support_heal += 1
    elif c == TRUST_ASSIST:
        r.trust_assist += 1
    elif c == DIRECTIVE_FOCUS:
        r.directive_focus += 1
    elif c == TARGET_SHIFT:
        r.target_shift += 1
    elif c == AGGRESSIVE_PRESS:
        r.aggressive_press += 1
    elif c == BROKEN_WILL:
        r.broken_will += 1
    elif c == FATIGUE:
        r.fatigue += 1
    else:
        if category_to_recap_bucket(c) == "emotion":
            r.emotion += 1


def _inc_heuristic_tag(r: HeroBattleRollup, tag: str) -> None:
    t = str(tag or "").strip().lower()
    if t == "discipline":
        r.plan_follow += 1
    elif t == "plan_break":
        r.plan_break += 1
    elif t == "panic":
        r.panic += 1
    elif t == "protect":
        r.protect += 1
    elif t == "intercept":
        r.intercept += 1
    elif t == "support":
        r.support_heal += 1
    elif t == "trust":
        r.trust_assist += 1
    elif t == "directive":
        r.directive_focus += 1
    elif t == "fatigue":
        r.fatigue += 1
    elif t == "broken_will":
        r.broken_will += 1


def accumulate_recap_for_hero(
    hero_id: int,
    recap: Optional[Dict[str, Any]],
    battle_log: Optional[List[Dict[str, Any]]],
    rollup: HeroBattleRollup,
    hero_won: bool,
) -> None:
    """Merge one battle's recap / log into rollup for the hero."""
    rollup.battles_total += 1
    if hero_won:
        rollup.battles_won += 1

    recap = recap or {}
    markers = recap.get("structured_events")
    if isinstance(markers, list) and markers:
        for m in markers:
            if not isinstance(m, dict):
                continue
            aid = int(m.get("actor_id") or 0)
            if aid != hero_id:
                continue
            _inc_cat(rollup, str(m.get("category") or ""))
        return

    timeline = recap.get("timeline")
    if isinstance(timeline, list):
        for row in timeline:
            if not isinstance(row, dict):
                continue
            if int(row.get("actor_id") or 0) != hero_id:
                continue
            tc = str(row.get("tactic_category") or "").strip()
            if tc:
                _inc_cat(rollup, tc)
            tags = row.get("tags")
            if isinstance(tags, list):
                for t in tags:
                    if isinstance(t, str):
                        _inc_heuristic_tag(rollup, t)

    # Fallback: scan battle_log notes for this actor (legacy)
    if battle_log:
        for e in battle_log:
            if not isinstance(e, dict):
                continue
            if int(e.get("actor_id") or 0) != hero_id:
                continue
            note = str(e.get("note") or "").lower()
            if "followed plan" in note:
                rollup.plan_follow += 1
            if "broke plan" in note:
                rollup.plan_break += 1
            if "panic" in note:
                rollup.panic += 1
            if "intercept" in note:
                rollup.intercept += 1
            if "protect" in note and "ally" in note:
                rollup.protect += 1
            if "trust" in note or "bond" in note:
                rollup.trust_assist += 1


def dimension_tactical_reliability(r: HeroBattleRollup, battles: int) -> float:
    disc = r.plan_follow + r.plan_break
    if disc <= 0 and battles < MIN_BATTLES_FOR_RATIO:
        return 50.0
    ratio = r.plan_follow / (disc + 1e-6)
    chaos = r.panic + r.plan_break * 0.5
    chaos_norm = chaos / max(1.0, disc + r.panic + 1.0)
    raw = 55.0 + 40.0 * ratio - 35.0 * min(1.0, chaos_norm * 1.5)
    # Blend toward neutral when few discipline-tagged events
    w = min(1.0, battles / float(MIN_BATTLES_FOR_RATIO + 2))
    if disc < 4:
        raw = raw * w + 50.0 * (1.0 - w)
    return max(0.0, min(100.0, raw))


def dimension_team_synergy(
    r: HeroBattleRollup,
    battles: int,
    max_trust: int,
    mean_trust: float,
) -> float:
    coord = r.trust_assist + r.protect + r.intercept + r.support_heal * 0.6
    per_battle = coord / max(1, battles)
    # Saturate ~6 notable events per battle as "high"
    coord_score = min(100.0, per_battle * 16.0)
    trust_score = min(100.0, (max_trust / 50.0) * 100.0)
    bond_score = min(100.0, (mean_trust / 25.0) * 100.0) if mean_trust > 0 else 40.0
    return 0.45 * coord_score + 0.35 * trust_score + 0.2 * bond_score


def dimension_temperament_stability(
    temperament_id: str,
    hero_stability: float,
    r: HeroBattleRollup,
    battles: int,
) -> float:
    # Anchor on hero.stability (typically ~0.8–1.2)
    base = (float(hero_stability) - 0.7) / 0.6 * 100.0
    base = max(15.0, min(95.0, base))
    vol_pen = {
        UNSTABLE: -18.0,
        VENGEFUL: -6.0,
        AGGRESSIVE: -4.0,
        CAUTIOUS: 4.0,
        LOYAL: 6.0,
        PROTECTIVE: 5.0,
        STEADFAST: 10.0,
    }.get(temperament_id, 0.0)
    panic_ratio = r.panic / max(1.0, r.plan_follow + r.plan_break + r.panic + 1.0)
    panic_adj = -25.0 * min(1.0, panic_ratio * 3.0)
    if battles < MIN_BATTLES_FOR_RATIO:
        panic_adj *= 0.35
    out = base + vol_pen + panic_adj + (r.broken_will * -1.2)
    return max(0.0, min(100.0, out))


def dimension_battle_experience(battles: int) -> float:
    # Logistic-ish saturation; does not over-reward first fights
    if battles <= 0:
        return 15.0
    return min(100.0, 25.0 + 75.0 * (1.0 - math.exp(-battles / 10.0)))


def dimension_signature_style_role(
    primary_role: Optional[str],
    r: HeroBattleRollup,
    battles: int,
) -> float:
    """How distinct the 'style' is (support / protector / aggression) — not a moral score."""
    agg = r.aggressive_press + r.target_shift + r.directive_focus
    sup = r.support_heal + r.trust_assist * 0.5
    prot = r.protect + r.intercept
    total_style = agg + sup + prot + 1.0
    # Entropy-ish: reward clear lean without requiring huge counts
    peak = max(agg, sup, prot)
    clarity = peak / total_style
    role = (primary_role or "").upper()
    anchor = {"SUPPORT": 8.0, "VANGUARD": 6.0, "STRIKER": 6.0, "CONTROLLER": 4.0, "TRANSFER": 2.0}.get(role, 0.0)
    score = 40.0 + 55.0 * clarity + anchor
    if battles < 2:
        score = score * 0.65 + 35.0 * 0.35
    return max(0.0, min(100.0, score))


def composite_market_profile_score(
    dims: Dict[str, float],
    confidence: str,
) -> int:
    w_rel = 0.28
    w_syn = 0.22
    w_stab = 0.18
    w_exp = 0.17
    w_style = 0.15
    base = (
        w_rel * dims["tactical_reliability"]
        + w_syn * dims["team_synergy_potential"]
        + w_stab * dims["temperament_stability"]
        + w_exp * dims["battle_experience"]
        + w_style * dims["signature_style"]
    )
    damp = {"low": 0.72, "medium": 0.9, "high": 1.0}.get(confidence, 0.85)
    neutral_pull = 48.0
    blended = base * damp + neutral_pull * (1.0 - damp)
    return _clamp_int(blended)


def derive_filter_tags(
    dims: Dict[str, float],
    r: HeroBattleRollup,
    max_trust: int,
    temperament_id: str,
) -> List[str]:
    tags: List[str] = []
    if dims["tactical_reliability"] >= 62 and r.plan_break <= r.plan_follow + 2:
        tags.append("reliable")
    if max_trust >= 15 or (r.trust_assist >= 4 and r.battles_total >= 2):
        tags.append("bonded")
    if r.battles_total >= 8 or dims["battle_experience"] >= 70:
        tags.append("experienced")
    if dims["tactical_reliability"] < 48 or temperament_id == UNSTABLE or r.panic >= max(3, r.plan_follow // 2):
        tags.append("volatile")
    if r.support_heal >= max(3, r.battles_total) or dims.get("_support_ratio", 0) > 0.25:
        tags.append("support")
    if r.protect + r.intercept >= max(4, r.battles_total):
        tags.append("protector")
    if r.aggressive_press + r.target_shift >= max(4, r.battles_total // 2) or temperament_id == AGGRESSIVE:
        tags.append("aggressive")
    # Stable order for tests / UI
    order = ["reliable", "bonded", "experienced", "volatile", "support", "protector", "aggressive"]
    return [t for t in order if t in tags]


def _soft_demand_tier(composite: int, confidence: str) -> str:
    if confidence == CONF_LOW:
        return DEMAND_DEVELOPING
    if composite >= 68 and confidence != CONF_LOW:
        return DEMAND_NOTABLE
    if composite >= 52:
        return DEMAND_MODERATE
    return DEMAND_DEVELOPING


def _role_label(primary_role: Optional[str]) -> str:
    m = {
        "VANGUARD": "frontline protector",
        "STRIKER": "attacker",
        "CONTROLLER": "controller",
        "SUPPORT": "support specialist",
        "TRANSFER": "transfer specialist",
    }
    return m.get((primary_role or "").upper(), "combatant")


def derive_signature_identity(
    temperament_id: str,
    primary_role: Optional[str],
    dims: Dict[str, float],
    tags: List[str],
) -> str:
    """Single readable line; rule-based, not hand-authored."""
    role = _role_label(primary_role)
    # Prefer strongest tags
    if "volatile" in tags and dims["tactical_reliability"] < 55:
        adj = "Volatile high-pressure"
    elif "reliable" in tags and "bonded" in tags:
        adj = "Bonded reliable"
    elif "bonded" in tags:
        adj = "Bonded"
    elif "reliable" in tags:
        adj = "Reliable"
    elif "experienced" in tags:
        adj = "Battle-tested"
    elif temperament_id == PROTECTIVE or "protector" in tags:
        adj = "Protective"
    elif "support" in tags:
        adj = "Support-focused"
    elif "aggressive" in tags or temperament_id == AGGRESSIVE:
        adj = "Aggressive"
    elif temperament_id == STEADFAST:
        adj = "Steadfast"
    elif temperament_id == UNSTABLE:
        adj = "Volatile"
    else:
        adj = "Capable"
    mod = ""
    if dims.get("team_synergy_potential", 50) >= 65 and "bonded" not in tags:
        mod = " with coordination upside"
    return f"{adj} {role}{mod}".strip()


def build_tactical_market_profile_dict(
    *,
    hero_id: int,
    primary_role: Optional[str],
    tag_codes: Iterable[str],
    hero_stability: float,
    rollup: HeroBattleRollup,
    max_trust: int,
    mean_trust: float,
) -> Dict[str, Any]:
    """Pure dict for Pydantic TacticalMarketProfileOut."""
    temperament_id = derive_temperament(tag_codes, primary_role)
    battles = max(0, rollup.battles_total)
    marker_ev = _rollup_marker_events(rollup)
    conf = _confidence_from_samples(battles, marker_ev)

    sup_ratio = rollup.support_heal / max(1.0, marker_ev + 1.0)

    dims = {
        "tactical_reliability": dimension_tactical_reliability(rollup, battles),
        "team_synergy_potential": dimension_team_synergy(rollup, battles, max_trust, mean_trust),
        "temperament_stability": dimension_temperament_stability(
            temperament_id, hero_stability, rollup, battles
        ),
        "battle_experience": dimension_battle_experience(battles),
        "signature_style": dimension_signature_style_role(primary_role, rollup, battles),
        "_support_ratio": sup_ratio,
    }

    tags = derive_filter_tags(dims, rollup, max_trust, temperament_id)
    composite = composite_market_profile_score(
        {k: v for k, v in dims.items() if not k.startswith("_")},
        conf,
    )

    return {
        "hero_id": hero_id,
        "temperament_id": temperament_id,
        "tactical_battles": battles,
        "confidence": conf,
        "tactical_reliability": _clamp_int(dims["tactical_reliability"]),
        "team_synergy_potential": _clamp_int(dims["team_synergy_potential"]),
        "temperament_stability": _clamp_int(dims["temperament_stability"]),
        "battle_experience": _clamp_int(dims["battle_experience"]),
        "signature_style": _clamp_int(dims["signature_style"]),
        "market_profile_score": composite,
        "signature_identity": derive_signature_identity(temperament_id, primary_role, dims, tags),
        "filter_tags": tags,
        "demand_tier_hint": _soft_demand_tier(composite, conf),
        "explain": {
            "plan_follow": rollup.plan_follow,
            "plan_break": rollup.plan_break,
            "panic": rollup.panic,
            "protect": rollup.protect,
            "intercept": rollup.intercept,
            "support_heal": rollup.support_heal,
            "trust_assist": rollup.trust_assist,
            "max_trust_partner": max_trust,
            "mean_trust_partner": round(mean_trust, 2),
        },
    }
