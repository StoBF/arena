"""
Rule-based tactical biography / history copy (MVP).

Complements tactical_market_profile (numbers + tags) with readable narrative sections.
No unconstrained prose generation — templates and thresholds only.
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.domain.tactical_market_profile import (
    CONF_HIGH,
    CONF_LOW,
    HeroBattleRollup,
)
from app.domain.temperament import temperament_hint


def _battles_n(rollup: HeroBattleRollup) -> int:
    return max(0, int(rollup.battles_total))


def maturity_line(rollup: HeroBattleRollup, confidence: str) -> str:
    battles = _battles_n(rollup)
    if battles <= 0:
        return "No tactical battles recorded yet — their story is still unwritten."
    if battles < 3 or confidence == CONF_LOW:
        return "Still establishing a tactical record; early habits are just forming."
    if battles < 10 or confidence != CONF_HIGH:
        return "Developing a recognizable combat history and recurring tendencies."
    return "A seasoned veteran of many tactical engagements, with a well-worn fighting identity."


def career_summary(
    *,
    primary_role: str,
    signature_identity: str,
    battles: int,
    wins: int,
    filter_tags: Sequence[str],
) -> str:
    if battles <= 0:
        return (
            f"{signature_identity}. This hero has not yet stepped into recorded tactical combat."
        )
    wr = wins / max(1, battles)
    role_s = (primary_role or "combatant").replace("_", " ").title()
    tail = ""
    if wr >= 0.55:
        tail = " Recent results lean toward victory when plans hold."
    elif wr <= 0.35:
        tail = " Recent outings have been bruising — a hero still searching for rhythm."
    else:
        tail = " Wins and losses both show up in the record — a balanced arc so far."
    tag_bits = ", ".join(filter_tags[:4]) if filter_tags else "generalist tendencies"
    return (
        f"A {role_s} known as: {signature_identity}. "
        f"Across {battles} recorded tactical battle(s), allies tag their style as {tag_bits}.{tail}"
    )


def combat_pattern_headline(filter_tags: Sequence[str], rollup: HeroBattleRollup) -> str:
    tags = list(filter_tags or [])
    if "volatile" in tags:
        return "High-pressure, volatile execution"
    if "reliable" in tags and "bonded" in tags:
        return "Bonded teammate with reliable discipline"
    if "protector" in tags:
        return "Protector-first, intercept-aware play"
    if "support" in tags:
        return "Support-leaning, sustain-focused role"
    if "aggressive" in tags:
        return "Aggressive finisher tendencies"
    if rollup.plan_follow > rollup.plan_break + 2:
        return "Plan-following, formation-conscious fighter"
    if rollup.plan_break > rollup.plan_follow + 1:
        return "Stress-sensitive — plans break when pressure spikes"
    return "Balanced tactical approach"


def combat_pattern_bullets(rollup: HeroBattleRollup, filter_tags: Sequence[str]) -> List[str]:
    tags = set(filter_tags or [])
    out: List[str] = []
    n = _battles_n(rollup)
    if n <= 0:
        return ["Awaiting first recorded tactical fight to profile habits."]

    disc = rollup.plan_follow + rollup.plan_break
    if disc > 0:
        if rollup.plan_follow >= rollup.plan_break:
            out.append("Tends to follow team plans when discipline checks appear in the log.")
        else:
            out.append("Shows more plan breaks than clean follows when stress rises.")

    if rollup.protect + rollup.intercept >= max(3, n):
        out.append("Often steps in to protect or intercept for allies.")

    if rollup.support_heal + rollup.trust_assist >= max(2, n // 2):
        out.append("Frequently contributes heals, trust assists, or bond-driven coordination.")

    if rollup.panic >= max(3, disc // 3) and disc > 0:
        out.append("Panic or fatigue-phase wobble shows up in several fights.")

    if "bonded" in tags or rollup.trust_assist >= 2:
        out.append("Performs best when fighting alongside trusted partners.")

    if not out:
        out.append("Still building a distinct pattern — keep them in more recorded fights.")
    return out[:5]


def notable_moments(rollup: HeroBattleRollup, temperament_id: str) -> List[str]:
    """Short memorable lines; capped list."""
    n = _battles_n(rollup)
    moments: List[str] = []
    if n == 0:
        return []

    disc = rollup.plan_follow + rollup.plan_break
    if disc >= 4 and rollup.plan_follow > rollup.plan_break * 1.2:
        moments.append("Repeatedly held focus under pressure when plans were logged.")

    if rollup.protect + rollup.intercept >= max(4, n):
        moments.append("Often protects or intercepts for allies when bonds run deep.")

    if rollup.plan_break >= 3 and rollup.plan_break >= rollup.plan_follow:
        moments.append("Has broken plan under stress several times in the record.")

    if temperament_id == "vengeful" and rollup.emotion >= 2:
        moments.append("Emotional surges tied to payback moments show in debrief beats.")

    if temperament_id == "loyal" and rollup.trust_assist >= 2:
        moments.append("Known for loyalty-driven assists when partners are threatened.")

    if rollup.fatigue + rollup.panic >= max(4, n) and n >= 3:
        moments.append("Fatigue or panic phases have shaped late-fight outcomes more than once.")

    if rollup.broken_will >= 2:
        moments.append("Broken-will pressure left a mark in multiple engagements.")

    if not moments and n >= 2:
        moments.append("Building a personal rhythm — more data will sharpen standout moments.")

    return moments[:6]


def tactical_reputation_line(profile_tags: Sequence[str], rollup: HeroBattleRollup) -> str:
    tags = list(profile_tags or [])
    bits: List[str] = []
    if "reliable" in tags:
        bits.append("seen as dependable in the clutch")
    if "bonded" in tags:
        bits.append("valued for partnership play")
    if "experienced" in tags:
        bits.append("battle-worn")
    if "volatile" in tags:
        bits.append("unpredictable when stressed")
    if "protector" in tags:
        bits.append("guardian-minded")
    if "support" in tags:
        bits.append("sustain-focused")
    if "aggressive" in tags:
        bits.append("finish-oriented")
    if not bits:
        bits.append("still defining their reputation")
    w = rollup.battles_won
    b = _battles_n(rollup)
    rec = f"{w}/{b} recorded wins" if b else "no record yet"
    return f"Among allies: {', '.join(bits)} — {rec}."


def biography_teaser(
    signature_identity: str,
    career_summary: str,
    max_len: int = 140,
) -> str:
    """
    Compact hook for cards — prefer first sentence of career summary over raw signature
    so it does not duplicate the market identity line verbatim.
    """
    cs = (career_summary or "").strip()
    if cs:
        sent = cs.split(". ")[0].strip()
        if len(sent) > max_len:
            return sent[: max_len - 1].rstrip() + "…"
        return sent
    s = (signature_identity or "").strip()
    if len(s) > max_len:
        return s[: max_len - 1].rstrip() + "…"
    return s


def compose_biography_sections(
    *,
    primary_role: str,
    temperament_id: str,
    profile_dict: Dict[str, Any],
    rollup: HeroBattleRollup,
) -> Tuple[Dict[str, Any], str]:
    """
    Build nested dict for HeroTacticalBiographyOut plus teaser string.
    profile_dict is market profile model_dump or compatible.
    """
    sig = str(profile_dict.get("signature_identity") or "A capable combatant")
    battles = int(profile_dict.get("tactical_battles") or 0)
    conf = str(profile_dict.get("confidence") or "low")
    tags = list(profile_dict.get("filter_tags") or [])
    wins = int(rollup.battles_won)

    overview = {
        "identity_line": sig,
        "experience_line": maturity_line(rollup, conf),
        "career_summary": career_summary(
            primary_role=primary_role,
            signature_identity=sig,
            battles=battles,
            wins=wins,
            filter_tags=tags,
        ),
    }
    combat = {
        "headline": combat_pattern_headline(tags, rollup),
        "tendencies": combat_pattern_bullets(rollup, tags),
    }
    rep_line = tactical_reputation_line(tags, rollup)
    temp_note = temperament_hint(temperament_id)

    payload = {
        "overview": overview,
        "combat_pattern": combat,
        "bonds": [],  # filled in service
        "notable_moments": notable_moments(rollup, temperament_id),
        "recent_battles": [],  # filled in service
        "tactical_reputation_line": rep_line,
        "temperament_note": temp_note,
    }
    teaser = biography_teaser(sig, overview["career_summary"])
    return payload, teaser
