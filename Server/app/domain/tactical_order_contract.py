"""Planning edit preconditions and roster references; no combat interpretation.

The optional content tag protects new clients from overwriting another saved
order. It is not a lease, a secret, or a monotonically increasing event revision.
Existing clients may omit it. Frozen snapshots and legacy replay are untouched.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import HTTPException


ORDER_FIELDS = ("stance", "primary_action", "primary_target", "fallback_rule", "reactive_trigger")


def order_content_version(order: Any | None) -> str:
    if order is None:
        return "none"
    value = {key: getattr(order, key, None) for key in
             ("id", "room_id", "hero_id", "user_id", *ORDER_FIELDS)}
    value["stance"] = getattr(value["stance"], "value", value["stance"])
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    return hashlib.sha256(raw.encode("ascii")).hexdigest()


def order_public_fields(order: Any) -> dict:
    result = {"hero_id": order.hero_id, **{key: getattr(order, key, None) for key in ORDER_FIELDS}}
    result["stance"] = getattr(result["stance"], "value", result["stance"])
    result["order_version"] = order_content_version(order)
    return result


def active_plan_version(room: Any, team: str) -> int:
    return int(getattr(room, "team_a_plan_version" if team == "a" else "team_b_plan_version") or 1)


def require_order_preconditions(room: Any, team: str, order: Any | None,
                                expected_order_version: str | None, expected_plan_version: int | None) -> None:
    # Caller holds the existing room lock through this comparison and COMMIT.
    if expected_plan_version is not None and expected_plan_version != active_plan_version(room, team):
        raise HTTPException(409, detail={"code": "TACTICAL_PLAN_STALE", "message": "Refresh the saved team plan before editing."})
    if expected_order_version is not None and expected_order_version != order_content_version(order):
        raise HTTPException(409, detail={"code": "TACTICAL_ORDER_STALE", "message": "Refresh the saved order before editing."})


def validate_order_target(target: str | None, roster: set[int], rules: set[str]) -> None:
    if target is None or target.strip() == "":
        return
    value = target.strip()
    if value in rules or (len(value) <= 20 and value.isascii() and value.isdecimal() and int(value) in roster):
        return
    raise HTTPException(400, detail={"code": "TACTICAL_TARGET_INVALID", "message": "Select a target from this room."})


def validate_directive_references(directive: dict, room: Any, team: str) -> None:
    """Validate only declared hero references; preserve existing tactical strings.

    Opening/phase/ability interpretation remains owned by existing gameplay.
    Empty top-level target or zero retains the existing clear-marker convention.
    """
    own = {int(value) for value in (getattr(room, "team_a_hero_ids" if team == "a" else "team_b_hero_ids") or [])}
    enemy = {int(value) for value in (getattr(room, "team_b_hero_ids" if team == "a" else "team_a_hero_ids") or [])}

    def check(value, permitted):
        if value is None or value == "" or (type(value) is int and value == 0) or value == "0":
            return
        if type(value) is bool or not isinstance(value, (str, int)):
            reject()
        raw = str(value).strip()
        if len(raw) > 20 or not raw.isascii() or not raw.isdecimal() or int(raw) not in permitted:
            reject()

    def reject():
        raise HTTPException(400, detail={"code": "TACTICAL_DIRECTIVE_INVALID", "message": "Select valid team-plan targets from this room."})

    for key, permitted in (("priority_target", enemy), ("control_target", enemy), ("protected_ally", own)):
        if key in directive:
            check(directive[key], permitted)
    markers = directive.get("board_markers") or {}
    if not isinstance(markers, dict):
        reject()
    for key, permitted in (("primary_target_hero_id", enemy), ("control_target_hero_id", enemy), ("protect_hero_id", own)):
        if key in markers:
            check(markers[key], permitted)
    if "arrows" in markers:
        if not isinstance(markers["arrows"], list):
            reject()
        for arrow in markers["arrows"]:
            if not isinstance(arrow, dict):
                reject()
            for key in ("from_hero_id", "to_hero_id"):
                if key not in arrow or arrow[key] in (None, "", 0, "0"):
                    reject()
                check(arrow[key], own | enemy)
