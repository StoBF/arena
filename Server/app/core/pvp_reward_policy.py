"""Closed, versioned DEV-only physical-material policy; no economic writes."""
from __future__ import annotations

import hashlib
import json
from uuid import UUID

PROFILE = "mvp_pvp_material_reward_v1"
COMMITMENT_VERSION = "pvp_material_reward_commitment_v1"
RECEIPT_VERSION = "pvp_material_reward_receipt_v1"
QUOTA_SCOPE = "normal_1v1_material"
BONUS_FIELDS = ("bonus_strength", "bonus_agility", "bonus_intelligence", "bonus_endurance",
                "bonus_speed", "bonus_health", "bonus_defense", "bonus_luck")


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
        ensure_ascii=True, allow_nan=False).encode("ascii")).hexdigest()


def validate_commitment(value, initial):
    """Validate the optional internal contract without changing old jobs."""
    fields = {"version", "profile", "activation_id", "battle_uuid", "room_id", "mode",
        "environment", "authority", "owned_database", "participants", "quantity", "daily_limit",
        "quota_scope", "material", "material_sha256"}
    if type(value) is not dict or set(value) != fields:
        raise ValueError("reward commitment fields")
    if (value["version"] != COMMITMENT_VERSION or value["profile"] != PROFILE
            or value["environment"] != "testing" or value["authority"] != "full_authority"
            or value["mode"] != "one_v_one" or initial.mode != "one_v_one" or value["quota_scope"] != QUOTA_SCOPE
            or type(value["quantity"]) is not int or value["quantity"] != 1
            or type(value["daily_limit"]) is not int or value["daily_limit"] != 3
            or value["battle_uuid"] != initial.battle_uuid or value["room_id"] != initial.room_id
            or type(value["room_id"]) is not int
            or value["owned_database"] not in {"arena_gate2ec_" + name + "_test"
                                             for name in ("demo", "unit", "clean", "staged")}):
        raise ValueError("reward policy/identity")
    if str(UUID(value["activation_id"])) != value["activation_id"]:
        raise ValueError("reward activation")
    expected = sorted([dict(user_id=p.user_id, hero_id=p.hero_id, team=p.team_id)
                       for p in initial.participants], key=lambda p: p["team"])
    participants = value["participants"]
    if (type(participants) is not list or len(participants) != 2
            or any(type(p) is not dict or set(p) != {"user_id", "hero_id", "team"}
                   or type(p["user_id"]) is not int or p["user_id"] <= 0
                   or type(p["hero_id"]) is not int or p["hero_id"] <= 0 for p in participants)
            or participants != expected or {p["team"] for p in participants} != {"a", "b"}
            or len({p["user_id"] for p in participants}) != 2):
        raise ValueError("reward committed recipients")
    material = value["material"]
    if (type(material) is not dict or set(material) != {"template_item_id", "name", "description",
            "type", "slot_type", "bonuses", "combat_metadata", "recipe"}
            or type(material["template_item_id"]) is not int or material["template_item_id"] <= 0
            or not isinstance(material["name"], str) or not material["name"]
            or material["type"] != "material" or material["combat_metadata"] is not None
            or type(material["bonuses"]) is not dict or set(material["bonuses"]) != set(BONUS_FIELDS)
            or any(type(x) is not int or x != 0 for x in material["bonuses"].values())
            or type(material["recipe"]) is not dict
            or digest(material) != value["material_sha256"]):
        raise ValueError("reward material semantics")
