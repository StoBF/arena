"""
Hero temperament for tactical combat (MVP).

**Source:** Derived at battle load from ``hero_tags.tag_code`` (personality / combat_style groups)
with fallback to ``Hero.primary_role`` when no mapping matches.

**Player visibility:** Broad temperament id + short hint are safe to show; exact roll modifiers stay server-side.
"""
from __future__ import annotations

from typing import Iterable, List, Optional

# Stable ids (snake_case)
AGGRESSIVE = "aggressive"
PROTECTIVE = "protective"
LOYAL = "loyal"
VENGEFUL = "vengeful"
CAUTIOUS = "cautious"
STEADFAST = "steadfast"
UNSTABLE = "unstable"

DEFAULT = STEADFAST

# tag_code (lowercase) -> temperament id (first match wins)
_TAG_TO_TEMPERAMENT = {
    "aggressive": AGGRESSIVE,
    "reckless": AGGRESSIVE,
    "protective": PROTECTIVE,
    "guardian": PROTECTIVE,
    "loyal": LOYAL,
    "devoted": LOYAL,
    "vengeful": VENGEFUL,
    "vindictive": VENGEFUL,
    "cautious": CAUTIOUS,
    "timid": CAUTIOUS,
    "steadfast": STEADFAST,
    "disciplined": STEADFAST,
    "unstable": UNSTABLE,
    "volatile": UNSTABLE,
}

_ROLE_FALLBACK = {
    "VANGUARD": PROTECTIVE,
    "STRIKER": AGGRESSIVE,
    "CONTROLLER": CAUTIOUS,
    "SUPPORT": LOYAL,
    "TRANSFER": STEADFAST,
}


def derive_temperament(tag_codes: Iterable[str], primary_role: Optional[str]) -> str:
    """Pick one temperament from tag codes, else from role string, else steadfast."""
    for raw in tag_codes:
        key = str(raw).strip().lower()
        if key in _TAG_TO_TEMPERAMENT:
            return _TAG_TO_TEMPERAMENT[key]
    role = (primary_role or "").strip().upper()
    if role in _ROLE_FALLBACK:
        return _ROLE_FALLBACK[role]
    return DEFAULT


DISPLAY_HINT = {
    AGGRESSIVE: "Pushes harder when healthy; revenge comes easy under stress.",
    PROTECTIVE: "Favors guarding allies and intercept timing when bonds run deep.",
    LOYAL: "Holds the line when trusted allies are threatened; panic fades with the bond.",
    VENGEFUL: "Gravitates toward whoever last hurt them or their bond partner.",
    CAUTIOUS: "Tightens up in fatigue; may fall back to safer footing when spent.",
    STEADFAST: "Sticks to the plan when cohesion holds; resists chaos a little longer.",
    UNSTABLE: "Shaken harder when allies fall; discipline frays faster.",
}


def temperament_hint(temperament_id: str) -> str:
    return DISPLAY_HINT.get(temperament_id, DISPLAY_HINT[DEFAULT])


def temperament_label(temperament_id: str) -> str:
    return str(temperament_id or DEFAULT).replace("_", " ").title()
