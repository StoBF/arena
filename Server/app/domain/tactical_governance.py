"""
Captain assignment and team directive governance for tactical planning rooms (MVP).

- **Team A captain**: room ``creator_id`` if they are in ``team_a_ids``; otherwise the **lowest**
  numeric user id in ``team_a_ids`` (deterministic tie-break).
- **Team B captain**: **first** user id in ``team_b_ids`` list order (first joiner for two-player flow).

Non-captains submit **proposals**; only the captain applies the **active** plan or accepts a proposal.
When the active plan version changes, that team's **ready** list is cleared (ready implies acceptance
of the current active plan).
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from app.database.models.battle_room import BattleRoom
from app.domain.tactical_planning import normalize_ally_directive


def _utcnow_iso_z() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def pick_captain_team_a(room: BattleRoom) -> Optional[int]:
    ids = [int(x) for x in (room.team_a_ids or [])]
    if not ids:
        return None
    c = int(room.creator_id)
    if c in ids:
        return c
    return min(ids)


def pick_captain_team_b(room: BattleRoom) -> Optional[int]:
    ids = [int(x) for x in (room.team_b_ids or [])]
    if not ids:
        return None
    return int(ids[0])


def ensure_captains(room: BattleRoom) -> None:
    """Normalize stored captain ids if missing or no longer on roster (in-place)."""
    ca = pick_captain_team_a(room)
    cb = pick_captain_team_b(room)
    cur_a = getattr(room, "team_a_captain_user_id", None)
    cur_b = getattr(room, "team_b_captain_user_id", None)
    a_ids = {int(x) for x in (room.team_a_ids or [])}
    b_ids = {int(x) for x in (room.team_b_ids or [])}
    if ca is not None and (cur_a is None or int(cur_a) not in a_ids):
        room.team_a_captain_user_id = ca
    if cb is not None and (cur_b is None or int(cur_b) not in b_ids):
        room.team_b_captain_user_id = cb


def captain_user_id_for_team(room: BattleRoom, team: str) -> Optional[int]:
    ensure_captains(room)
    if team == "a":
        return int(room.team_a_captain_user_id) if room.team_a_captain_user_id is not None else None
    if team == "b":
        return int(room.team_b_captain_user_id) if room.team_b_captain_user_id is not None else None
    return None


def is_captain(room: BattleRoom, user_id: int, team: str) -> bool:
    cap = captain_user_id_for_team(room, team)
    return cap is not None and int(cap) == int(user_id)


def merge_directive_payload(
    prev: Dict[str, Any],
    directive: Dict[str, Any],
    user_id: int,
) -> Dict[str, Any]:
    """
    Merge incoming directive fields with previous active directive (same rules as legacy POST /directive).
    """
    directive = dict(directive)
    bm: Dict[str, Any] = {**dict(prev.get("board_markers") or {}), **dict(directive.get("board_markers") or {})}
    for api_key, bm_key in (
        ("priority_target", "primary_target_hero_id"),
        ("protected_ally", "protect_hero_id"),
        ("control_target", "control_target_hero_id"),
    ):
        raw = directive.get(api_key)
        if raw is None:
            continue
        s = str(raw).strip()
        if s in ("", "0"):
            bm.pop(bm_key, None)
        elif s.isdigit():
            bm[bm_key] = int(s)
    directive["board_markers"] = bm
    if directive.get("phase_trigger") == "":
        directive.pop("phase_trigger", None)
    directive = normalize_ally_directive(directive)
    directive["meta"] = {
        "last_edited_by_user_id": user_id,
        "updated_at": _utcnow_iso_z(),
    }
    return directive


def bump_active_plan_version_and_clear_ready(room: BattleRoom, team: str) -> Tuple[int, int]:
    """
    Increment active plan version for ``team`` and clear that team's ready list.
    Returns (new_version, previous_version).
    """
    if team == "a":
        prev = int(room.team_a_plan_version or 1)
        new_v = prev + 1
        room.team_a_plan_version = new_v
        room.ready_a = []
        return new_v, prev
    if team == "b":
        prev = int(room.team_b_plan_version or 1)
        new_v = prev + 1
        room.team_b_plan_version = new_v
        room.ready_b = []
        return new_v, prev
    raise ValueError("team must be 'a' or 'b'")


def team_all_members_ready(team_ids: List[int], ready_ids: List[int]) -> bool:
    if not team_ids:
        return False
    rset = set(int(x) for x in (ready_ids or []))
    return all(int(uid) in rset for uid in team_ids)


def proposal_dict(directive: Dict[str, Any], proposer_id: int) -> Dict[str, Any]:
    return {
        "proposer_id": int(proposer_id),
        "directive": directive,
        "created_at": _utcnow_iso_z(),
    }
