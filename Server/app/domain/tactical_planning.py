"""
Tactical planning room — stable REST payload shape, event names, and redaction rules.

Used by ``app.routers.battle_room``. Does not perform I/O except through passed-in callables.

Client mirror: canonical HTTP + WS usage is documented in ``arena/client/scripts/network/ApiClient.gd``
(Tactical battle room section) and ``WebSocketManager.gd`` (tactical_room_packet_received).

Example planning view (GET /battle/room/{id}/planning)::

    {
      "schema_version": 1,
      "room": {"id": 1, "status": "planning", ...},
      "flags": {"planning_open": true, "simulation_started": false, "orders_editable": true},
      "timer": {"planning_ends_at": "...", "planning_seconds_remaining": 120},
      "viewer_team": "a",
      "allied_heroes": [ { "id", "name", "owner_id", "stats", "skill_codes", ... } ],
      "enemy_heroes": [ { "id", "name", "primary_role", "hero_generation_level", "current_hp" } ],
      "ally_directive": { ... },
      "enemy_directive": null,
      "readiness": { "ready_user_ids_team_a": [], "ready_user_ids_team_b": [], "viewer_ready": false },
      "orders": [ { "hero_id", "stance", ... full for allies | redacted for enemies } ],
      "ally_synergy": [ { "hero_id", "bond_points", "tier", "badge", "best_partner_id?" } ],
      "ally_pair_bonds": [ { "hero_low_id", "hero_high_id", "bond_points", "tier", "badge" } ]
    }

Permission rules (enforced in router):
- Only participants (team_a_ids ∪ team_b_ids) may call planning read, chat, order, directive, ready.
- Team planning chat history and WS team messages: same team only.
- Order options: hero must be on viewer's roster and owned by viewer.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.database.models.battle_room import BattleRoom, BattleRoomMode, BattleRoomStatus, HeroOrder

# ---------------------------------------------------------------------------
# WebSocket / push event names (snake_case, stable)
# ---------------------------------------------------------------------------


class TacticalPlanningEvent:
    """Server → client event strings on ``WS /battle/room/ws/{room_id}``."""

    PLANNING_STARTED = "planning_started"
    """Both teams locked in; planning timer active (queue match or join)."""

    PLANNING_SYNC = "planning_sync"
    """Sent once after WS accept — snapshot fields for UI bootstrap."""

    ORDER_UPDATED = "order_updated"
    DIRECTIVE_UPDATED = "directive_updated"
    PLAYER_READY = "player_ready"
    PLAYER_UNREADY = "player_unready"
    PLANNING_TIMER = "planning_timer"
    """Optional tick carrying ``planning_seconds_remaining`` (e.g. on connect)."""

    SIMULATION_STARTED = "simulation_started"
    PLANNING_LOCKED = "planning_locked"
    """Planning edits no longer accepted (status left ``planning`` but deadline passed — rare)."""

    TEAM_PLANNING_CHAT = "team_planning_chat"
    """Team-scoped message; not broadcast to opponents."""

    ROOM_CHAT = "room_chat"
    """Legacy: whole-room chat (all participants)."""

    PLAYER_JOINED = "player_joined"
    PLAYER_LEFT = "player_left"
    """A guest left before the battle; the room is open again for another one."""
    ROSTER_UPDATED = "roster_updated"
    BATTLE_COMPLETE = "battle_complete"
    ROOM_CANCELLED = "room_cancelled"

    CAPTAIN_ASSIGNED = "captain_assigned"
    DIRECTIVE_PROPOSED = "directive_proposed"
    DIRECTIVE_PROPOSAL_ACCEPTED = "directive_proposal_accepted"
    DIRECTIVE_PROPOSAL_REJECTED = "directive_proposal_rejected"
    PLAN_VERSION_CHANGED = "plan_version_changed"
    READY_STALE = "ready_stale"


# Presets for GET .../order-options (MVP; expand with skill DB later)
DEFAULT_STANCES = ["attack", "defense", "control", "support", "intercept", "reserve"]

DEFAULT_PRIMARY_ACTIONS = [
    {"id": "basic_attack", "label": "Basic attack"},
    {"id": "heavy_strike", "label": "Heavy strike"},
    {"id": "guard", "label": "Guard"},
    {"id": "rest", "label": "Rest"},
]

TARGET_RULE_PRESETS = [
    {"id": "nearest_enemy", "label": "Nearest enemy"},
    {"id": "lowest_hp_enemy", "label": "Lowest HP enemy"},
    {"id": "focus_marked", "label": "Focus marked target"},
]

REACTIVE_PRESETS = [
    {"id": "hp_below:30=rest", "label": "If HP ≤ 30%, rest"},
]


def _utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _parse_user_id(val: Any) -> Optional[int]:
    # BattleRoom.team_*_ids are JSON and may contain ints or numeric strings (older data).
    return _parse_hero_id_str(val)


def _normalize_user_id_list(values: Any) -> set[int]:
    out: set[int] = set()
    if not values:
        return out
    if not isinstance(values, list):
        values = [values]
    for v in values:
        uid = _parse_user_id(v)
        if uid:
            out.add(uid)
    return out


def viewer_match_outcome(viewer_team: Optional[str], winner_team: Optional[str]) -> str:
    """
    Map authoritative ``winner_team`` (``a`` | ``b`` | draw-ish) to a viewer-facing outcome.
    Used by GET /battle/room/{id}/result.
    """
    v = (viewer_team or "").strip().lower()
    w = (winner_team or "").strip().lower() if winner_team is not None else ""
    if not v:
        return "unknown"
    if w in ("", "draw", "none"):
        return "draw"
    if w == v:
        return "victory"
    return "defeat"


def viewer_team(room: BattleRoom, user_id: int) -> Optional[str]:
    uid: int = int(user_id)
    if uid in _normalize_user_id_list(room.team_a_ids):
        return "a"
    if uid in _normalize_user_id_list(room.team_b_ids):
        return "b"
    return None


def _parse_hero_id_str(val: Any) -> Optional[int]:
    if val is None:
        return None
    if isinstance(val, int) and val > 0:
        return val
    s = str(val).strip()
    if s.isdigit():
        i = int(s)
        return i if i > 0 else None
    return None


def normalize_ally_directive(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Single source of truth for team directive shape sent on GET /planning.

    Merges API fields into ``board_markers`` so the tactical board always has
    ``primary_target_hero_id``, ``protect_hero_id``, ``control_target_hero_id`` when set.

    Top-level keys (POST body / DirectiveIn):
      - priority_target, protected_ally, control_target — hero id as string or int
      - phase_trigger — optional phase-shift rule id (string)
      - board_markers — optional extra visual hints (arrows, etc.)
    """
    if not raw:
        return {}
    out: Dict[str, Any] = dict(raw)
    bm: Dict[str, Any] = dict(out.get("board_markers") or {})

    def _fill(from_key: str, to_bm_key: str) -> None:
        if bm.get(to_bm_key) not in (None, "", 0):
            return
        hid = _parse_hero_id_str(out.get(from_key))
        if hid is not None:
            bm[to_bm_key] = hid

    _fill("priority_target", "primary_target_hero_id")
    _fill("protected_ally", "protect_hero_id")
    _fill("control_target", "control_target_hero_id")

    out["board_markers"] = bm
    return out


def hero_team(room: BattleRoom, hero_id: int) -> Optional[str]:
    hid = int(hero_id)
    a_ids = [int(x) for x in (room.team_a_hero_ids or [])]
    if hid in a_ids:
        return "a"
    b_ids = [int(x) for x in (room.team_b_hero_ids or [])]
    if hid in b_ids:
        return "b"
    return None


def planning_seconds_remaining(room: BattleRoom) -> Optional[int]:
    if room.status != BattleRoomStatus.planning or not room.planning_ends_at:
        return None
    delta = room.planning_ends_at - _utcnow_naive()
    return max(0, int(delta.total_seconds()))


def serialize_enemy_hero_limited(hero_preview: Dict[str, Any]) -> Dict[str, Any]:
    """
    Strip sensitive fields from a full planning hero preview for opponent visibility.
    Removes stats, skill_codes, owner_id.
    """
    limited = {
        "id": hero_preview.get("id"),
        "name": hero_preview.get("name"),
        "primary_role": hero_preview.get("primary_role"),
        "hero_generation_level": hero_preview.get("hero_generation_level"),
        "current_hp": hero_preview.get("current_hp"),
    }
    recovery = hero_preview.get("hp_recovery")
    if recovery is not None:
        # Only while lost HP is kept: both sides see how healthy the others
        # are, but not another owner's healing price or timer.
        limited["hp_recovery"] = {key: recovery[key] for key in ("current_hp", "max_hp", "percent", "full")}
    return limited


def redact_enemy_order(order: Dict[str, Any]) -> Dict[str, Any]:
    """Opponent orders: stance only (no targets / fallback / reactive)."""
    return {
        "hero_id": order.get("hero_id"),
        "stance": order.get("stance"),
    }


def build_orders_for_viewer(
    room: BattleRoom,
    viewer_team_code: str,
    raw_orders: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for o in raw_orders:
        hid = int(o.get("hero_id", 0))
        ht = hero_team(room, hid)
        if ht is None:
            continue
        if ht == viewer_team_code:
            out.append(dict(o))
        else:
            out.append(redact_enemy_order(o))
    return out


def build_planning_flags(room: BattleRoom) -> Dict[str, Any]:
    sim_started = room.status in (BattleRoomStatus.simulating, BattleRoomStatus.completed)
    planning_open = room.status == BattleRoomStatus.planning
    deadline_passed = (
        room.planning_ends_at is not None
        and _utcnow_naive() >= room.planning_ends_at
        and room.status == BattleRoomStatus.planning
    )
    orders_editable = planning_open and not deadline_passed
    return {
        "planning_open": planning_open,
        "simulation_started": sim_started,
        "orders_editable": orders_editable,
        "planning_deadline_passed": deadline_passed,
    }


def build_planning_room_payload(
    room: BattleRoom,
    viewer_id: int,
    team_a_heroes: List[Dict[str, Any]],
    team_b_heroes: List[Dict[str, Any]],
    orders: List[HeroOrder],
    *,
    ally_synergy: Optional[List[Dict[str, Any]]] = None,
    ally_pair_bonds: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """
    Assemble the canonical planning-room JSON for a participant.

    ``team_*_heroes`` should be *full* previews (ally side); enemies are derived via redaction.
    """
    vt = viewer_team(room, viewer_id)
    if vt is None:
        raise PermissionError("Not a room participant")

    ally_list = team_a_heroes if vt == "a" else team_b_heroes
    enemy_full = team_b_heroes if vt == "a" else team_a_heroes
    enemy_list = [serialize_enemy_hero_limited(h) for h in enemy_full]

    from app.domain.tactical_order_contract import order_content_version

    raw_order_dicts: List[Dict[str, Any]] = []
    for o in orders:
        raw_order_dicts.append(
            {
                "hero_id": o.hero_id,
                "user_id": o.user_id,
                "stance": o.stance.value,
                "primary_action": o.primary_action,
                "primary_target": o.primary_target,
                "fallback_rule": o.fallback_rule,
                "reactive_trigger": o.reactive_trigger,
                "order_version": order_content_version(o),
            }
        )

    orders_view = build_orders_for_viewer(room, vt, raw_order_dicts)

    raw_team_dir = room.team_a_directives if vt == "a" else room.team_b_directives
    ally_directive = normalize_ally_directive(raw_team_dir if isinstance(raw_team_dir, dict) else {})
    # Never leak opponent directive content
    enemy_directive = None

    ready_a = list(room.ready_a or [])
    ready_b = list(room.ready_b or [])
    viewer_ready = viewer_id in ready_a if vt == "a" else viewer_id in ready_b

    ends = room.planning_ends_at.isoformat() if room.planning_ends_at else None
    mode_val = room.mode.value
    team_size = 5 if room.mode == BattleRoomMode.five_v_five else 1

    from app.domain.tactical_governance import captain_user_id_for_team

    cap_id = captain_user_id_for_team(room, vt)
    pv = int(room.team_a_plan_version or 1) if vt == "a" else int(room.team_b_plan_version or 1)
    prop_raw = room.team_a_directive_proposal if vt == "a" else room.team_b_directive_proposal
    pending = dict(prop_raw) if isinstance(prop_raw, dict) else None
    if pending and isinstance(pending.get("directive"), dict):
        pending = {
            "proposer_id": int(pending.get("proposer_id") or 0),
            "created_at": str(pending.get("created_at") or ""),
            "directive": normalize_ally_directive(pending["directive"]),
        }

    return {
        "schema_version": 2,
        "room": {
            "id": room.id,
            "state_version": int(room.state_version or 1),
            "mode": mode_val,
            "team_size": team_size,
            "max_heroes_per_side": team_size,
            "status": room.status.value,
            "creator_id": room.creator_id,
            "created_at": room.created_at.isoformat() if room.created_at else None,
            "started_at": room.started_at.isoformat() if room.started_at else None,
            "finished_at": room.finished_at.isoformat() if room.finished_at else None,
            "planning_ends_at": ends,
        },
        "flags": build_planning_flags(room),
        "timer": {
            "planning_ends_at": ends,
            "planning_seconds_remaining": planning_seconds_remaining(room),
        },
        "viewer_team": vt,
        "allied_heroes": ally_list,
        "enemy_heroes": enemy_list,
        "ally_directive": ally_directive or {},
        "enemy_directive": enemy_directive,
        "readiness": {
            "ready_user_ids_team_a": ready_a,
            "ready_user_ids_team_b": ready_b,
            "viewer_ready": viewer_ready,
        },
        "governance": {
            "viewer_team": vt,
            "captain_user_id": cap_id,
            "viewer_is_captain": cap_id is not None and int(cap_id) == int(viewer_id),
            "plan_version_active": pv,
            "pending_proposal": pending,
        },
        # Client maps allied/enemy lists back to A/B slots for legacy UI helpers.
        "teams": {
            "team_a_user_ids": list(room.team_a_ids or []),
            "team_b_user_ids": list(room.team_b_ids or []),
        },
        "orders": orders_view,
        # Per-ally summary: strongest bond with another ally on this roster (not full pair matrix).
        "ally_synergy": list(ally_synergy or []),
        # Unordered pairs for pickers / per-ally labels (still not a full matrix UI on client).
        "ally_pair_bonds": list(ally_pair_bonds or []),
    }


def build_order_options_payload(
    room: BattleRoom,
    viewer_id: int,
    hero_id: int,
    enemy_hero_ids: List[int],
    ally_hero_ids: List[int],
) -> Dict[str, Any]:
    vt = viewer_team(room, viewer_id)
    if vt is None:
        raise PermissionError("Not a room participant")
    roster = {int(x) for x in (room.team_a_hero_ids or []) + (room.team_b_hero_ids or [])}
    if hero_id not in roster:
        raise ValueError("Hero not in room roster")
    ht = hero_team(room, hero_id)
    if ht != vt:
        raise PermissionError("Hero not on your team")
    # Caller must ensure hero ownership (router)
    return {
        "hero_id": hero_id,
        "stance_options": list(DEFAULT_STANCES),
        "primary_actions": list(DEFAULT_PRIMARY_ACTIONS),
        "target_presets": {
            "rules": list(TARGET_RULE_PRESETS),
            "enemy_hero_ids": enemy_hero_ids,
            "ally_hero_ids": ally_hero_ids,
        },
        "reactive_presets": list(REACTIVE_PRESETS),
    }
