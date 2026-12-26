"""Versioned combat views of the existing HeroBodyPart identities (no new registry)."""

from app.services.combat_v2.causal_trace import producer as causal_producer
import hashlib
import json
import math
from app.core.hero_config import BODY_PARTS

LEGACY_ZONES = ("HEAD", "TORSO", "ARMS", "LEGS")
ZONE_TO_BODY_PART = {"HEAD": "head", "TORSO": "torso", "LEFT_ARM": "left_arm",
                     "RIGHT_ARM": "right_arm", "LEFT_LEG": "left_leg", "RIGHT_LEG": "right_leg"}
ZONES = tuple(ZONE_TO_BODY_PART)
assert set(ZONE_TO_BODY_PART.values()) == {part["part_name"] for part in BODY_PARTS}
FAMILIES = {"HEAD": "HEAD", "TORSO": "TORSO", "LEFT_ARM": "ARMS", "RIGHT_ARM": "ARMS",
            "LEFT_LEG": "LEGS", "RIGHT_LEG": "LEGS", "ARMS": "ARMS", "LEGS": "LEGS"}
SEVERITIES = ("MINOR", "MODERATE", "SEVERE")
SIDE_DOMAIN = "anatomical_side_v1"

def zones_for(version):
    if type(version) is not int or version not in (1, 2):
        raise ValueError("Unsupported anatomy_version")
    return LEGACY_ZONES if version == 1 else ZONES

def healthy_state(version=2):
    return dict(anatomy_version=version, zone_order=list(zones_for(version)),
                zone_trauma={zone: 0.0 for zone in zones_for(version)}, injuries={})

def validate_state(raw, *, version=2):
    zones = zones_for(version)
    if not isinstance(raw, dict):
        raise ValueError("Anatomical state must be an object")
    if raw.get("anatomy_version") != version or type(raw.get("anatomy_version")) is not int:
        raise ValueError("Missing or mismatched anatomy_version")
    if raw.get("zone_order") != list(zones):
        raise ValueError("Missing or invalid canonical zone_order")
    trauma, injuries = raw.get("zone_trauma"), raw.get("injuries")
    if not isinstance(trauma, dict) or set(trauma) != set(zones):
        raise ValueError("Trauma must contain exactly the declared anatomical zones")
    if not isinstance(injuries, dict) or not set(injuries) <= set(zones):
        raise ValueError("Unknown or missing injury state")
    if any(type(v) not in (int, float) or not math.isfinite(v) or not 0 <= v <= 100 for v in trauma.values()):
        raise ValueError("Trauma must be finite and bounded [0,100]")
    if any(value not in SEVERITIES for value in injuries.values()):
        raise ValueError("Invalid severity; absence means healthy")
    if raw.get("last_hit_zone") not in (None, "", *zones):
        raise ValueError("Unknown last_hit_zone")

def family_severity(injuries, zone):
    # Family queries are bounded derived views, never anatomical state writes.
    members = ("LEFT_ARM", "RIGHT_ARM") if zone == "ARMS" else ("LEFT_LEG", "RIGHT_LEG") if zone == "LEGS" else (zone,)
    values = [injuries.get(member) for member in members]
    if zone in LEGACY_ZONES:
        values.append(injuries.get(zone))
    return max((value for value in values if value in SEVERITIES),
               key=SEVERITIES.index, default=None)

def coverage_matches(coverage, zone):
    return zone in coverage or FAMILIES[zone] in coverage

@causal_producer
def anatomical_side(*, seed, battle_uuid, tick, source_id, target_id, attack_index, variant, family):
    """SHA256 of compact ASCII-escaped JSON array encoded as UTF-8.

    Fields: domain, seed, battle UUID, tick, source ID, target ID, actor-local
    committed attack ordinal, normalized variant, selected legacy family.
    First 8 digest bytes are an unsigned big-endian integer; <2**63 means left.
    No event sequence, armor, animation or shared RNG stream participates.
    """
    if family not in ("ARMS", "LEGS"):
        raise ValueError("Side selection requires a limb family")
    key = json.dumps([SIDE_DOMAIN, seed, battle_uuid, tick, source_id, target_id,
                      attack_index, variant.removeprefix("basic_"), family],
                     ensure_ascii=True, separators=(",", ":")).encode("utf-8")
    digest = hashlib.sha256(key).digest()[:8]
    side = "LEFT" if int.from_bytes(digest, "big") < 2**63 else "RIGHT"
    return side + ("_ARM" if family == "ARMS" else "_LEG"), digest.hex()
