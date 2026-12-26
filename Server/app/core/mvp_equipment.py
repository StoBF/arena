"""Semantic contracts for two EXISTING authored demo items; no new catalogue.

Source: scripts/demo_seed_player_journey.py. Aliases identify this setup's two
roles and are not a new Item code column. Actual template IDs are explicit.
"""
import hashlib
import json

CONTENT_REVISION = "existing-demo-equipment-v1"
_ZERO_BONUSES = dict.fromkeys((
    "bonus_strength", "bonus_agility", "bonus_intelligence", "bonus_endurance",
    "bonus_speed", "bonus_health", "bonus_defense", "bonus_luck",
), 0)
ITEM_CONTRACTS = {
    "graphite_helmet": dict(
        name_prefix="DEMO // Graphite helmet ",
        description="Explicit demonstration starting gear", type="equipment", slot_type="helmet",
        combat_metadata=None, **{**_ZERO_BONUSES, "bonus_defense": 3},
    ),
    "resonance_token": dict(
        name_prefix="DEMO // Resonance token ",
        description="Authoritative output of the explicit demo recipe", type="artifact", slot_type="artifact",
        combat_metadata=None, **{**_ZERO_BONUSES, "bonus_luck": 1},
    ),
}
CONTENT_CANONICAL_JSON = json.dumps({"revision": CONTENT_REVISION, "contracts": ITEM_CONTRACTS},
    sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
CONTENT_DIGEST = hashlib.sha256(CONTENT_CANONICAL_JSON.encode("utf8")).hexdigest()
GRANT_SOURCE = "HM-MVP-02 DEVELOPMENT TEST SETUP"
