"""Version boundary for real Arena decisions. No progression or participant secrets.

Only planning consults the rollout setting. Worker validation is a pure function
of the signed initial state: switching back to legacy cannot reinterpret a job.
"""
from __future__ import annotations

import hashlib
import json

VERSION = "arena_tactics_v1"
LEGACY = "legacy"
MODES = ("one_v_one", "five_v_five")
EXPOSURE_TICKS = 60
COVER_TICKS = 14
PLAN_TICKS = 5


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     ensure_ascii=True, allow_nan=False).encode("ascii")).hexdigest()


_BASE = {"version": VERSION, "orders": {"attack": "pressure", "defense": "protect"},
                "memory_ticks": EXPOSURE_TICKS, "cover_ticks": COVER_TICKS, "plan_ticks": PLAN_TICKS,
                "information": "visible_contacts_v1", "memory": "battle_only_v1",
                "priority": "legal_order_role_v1", "rules": "pvp_legacy_r1_5"}

# First signed jobs retain their precise retargeting behavior. Only new
# admissions use the corrected bounded congestion/alternate-route rule.
PREVIOUS_DIGEST = _hash(_BASE)
DIGEST = _hash(dict(_BASE, team_route_memory="reachable_alternative_v1"))


def descriptor():
    return {"version": VERSION, "digest": DIGEST}


def is_selected():
    from app.core.config import settings
    selection = settings.ARENA_TACTICAL_POLICY
    if selection not in (LEGACY, VERSION):
        raise ValueError("Unsupported ARENA_TACTICAL_POLICY")
    return selection == VERSION


def _binding(initial, mode):
    state = initial.model_dump(mode="json") if hasattr(initial, "model_dump") else initial
    if mode not in MODES or state.get("mode") != mode:
        raise ValueError("Arena policy mode mismatch")
    people = state["participants"]
    if any((p.get("snapshot_diagnostics") or {}).get("actor_type") == "raid_boss" for p in people):
        raise ValueError("Not an Arena roster")
    # Include every accepted order, not just the two presentation presets. IDs
    # and teams are taken from the roster locked by the admission transaction.
    orders = [{k: v for k, v in p.items() if k.startswith("order_") or k in
               ("combatant_id", "hero_id", "user_id", "team_id", "team_directive")} for p in people]
    return dict(descriptor(), mode=mode, battle_uuid=state["battle_uuid"],
                plan_digest=_hash([orders, state.get("team_directives", {})]),
                rules_digest=_hash([state["sim_version"], state["arena_checksum"],
                                    state["snapshot_checksum"], state["tick_rate"]]))


def bind(initial, mode):
    if mode not in MODES or not is_selected():
        return None
    return _binding(initial, mode)


def validate_binding(binding, initial, mode):
    expected = _binding(initial, mode)
    if not isinstance(binding, dict) or binding not in (expected, dict(expected, digest=PREVIOUS_DIGEST)):
        raise ValueError("Unknown or inconsistent Arena tactical policy")
