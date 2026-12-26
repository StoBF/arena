"""Opt-in, reader-first Raid foundation. No production selection or boss content."""
from collections.abc import Mapping
RAID_FULL = "raid_full_hero_v2"
CAPABILITIES = ("effective_primary_v1", "required_abilities_v1", "raid_outcome_v1", "unmitigated_hot_v1")
VERSION_KEYS = ("schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version")
VERSION_TUPLE = (3, 3, 2, 2, 2)
PRIMARY = ("health", "stamina", "defense", "vision", "speed", "agility", "luck", "willpower")

class RaidAdmissionError(ValueError):
    def __init__(self, code, detail):
        self.code, self.detail = code, detail
        super().__init__(f"{code}: {detail}")

def validate_profile(raw):
    if not isinstance(raw, Mapping):
        raise RaidAdmissionError("REPLAY_CONTRACT_UNSUPPORTED", "object required")
    versions = tuple(raw.get(k, 1) for k in VERSION_KEYS)
    profile = raw.get("combat_profile")
    capabilities = raw.get("required_capabilities", [])
    if profile is None and capabilities:
        if capabilities != ["arena_traversal_v1"] or raw.get("mode") != "one_v_one":
            raise RaidAdmissionError("REQUIRED_CAPABILITY_UNSUPPORTED", "PvP capability set/mode")
        if raw.get("arena_id", "signal_ring_v1") != "signal_ring_v1":
            raise RaidAdmissionError("REQUIRED_CAPABILITY_UNSUPPORTED", "traversal arena")
        return False
    if versions[1] == 3 or profile or capabilities:
        if any(type(v) is not int for v in versions) or versions != VERSION_TUPLE:
            raise RaidAdmissionError("REPLAY_CONTRACT_UNSUPPORTED", str(versions))
        from app.services.combat_v2.rational_registry import PROFILE as RATIONAL, CAPABILITY
        precision = profile == "raid_full_hero_v2_precision_v1"
        expected_capabilities = [*CAPABILITIES, CAPABILITY] if profile == RATIONAL else ([*CAPABILITIES, "precision_numeric_v1"] if precision else list(CAPABILITIES))
        from app.services.combat_v2.qualified_contract import CAPABILITY as EXECUTION
        if profile == RATIONAL and capabilities == [*expected_capabilities, EXECUTION]:
            expected_capabilities = [*expected_capabilities, EXECUTION]
        from app.services.combat_v2.tactical_contract import CAPABILITY as TACTICAL
        if profile == RATIONAL and capabilities == [*CAPABILITIES, CAPABILITY, EXECUTION, TACTICAL]:
            expected_capabilities = [*CAPABILITIES, CAPABILITY, EXECUTION, TACTICAL]
        from app.services.combat_v2.causal_contract import CAPABILITY as CAUSAL
        if profile == RATIONAL and capabilities == [*CAPABILITIES, CAPABILITY, EXECUTION, TACTICAL, CAUSAL]:
            expected_capabilities = [*CAPABILITIES, CAPABILITY, EXECUTION, TACTICAL, CAUSAL]
        from app.services.combat_v2.causal_compact import CAPABILITY as SCALABLE
        if profile == RATIONAL and capabilities == [*CAPABILITIES, CAPABILITY, EXECUTION, TACTICAL, CAUSAL, SCALABLE]:
            expected_capabilities = [*CAPABILITIES, CAPABILITY, EXECUTION, TACTICAL, CAUSAL, SCALABLE]
        from app.services.combat_v2.efficient_contract import CAPABILITY as EFFICIENT
        if profile == RATIONAL and capabilities == [*CAPABILITIES, CAPABILITY, EXECUTION, TACTICAL, CAUSAL, SCALABLE, EFFICIENT]:
            expected_capabilities = [*CAPABILITIES, CAPABILITY, EXECUTION, TACTICAL, CAUSAL, SCALABLE, EFFICIENT]
        from app.services.combat_v2.efficient_producer_contract import CAPABILITY as PRODUCER
        if profile == RATIONAL and capabilities == [*CAPABILITIES, CAPABILITY, EXECUTION, TACTICAL, CAUSAL, SCALABLE, EFFICIENT, PRODUCER]:
            expected_capabilities = [*CAPABILITIES, CAPABILITY, EXECUTION, TACTICAL, CAUSAL, SCALABLE, EFFICIENT, PRODUCER]
        if profile not in (RAID_FULL, "raid_full_hero_v2_precision_v1", RATIONAL) or capabilities != expected_capabilities:
            raise RaidAdmissionError("REQUIRED_CAPABILITY_UNSUPPORTED", str(profile))
        if raw.get("mode") != "raid":
            raise RaidAdmissionError("PROFILE_MODE_MISMATCH", str(raw.get("mode")))
        return True
    return False

def validate_stat_contract(raw):
    contract = raw.get("hero_stat_contract")
    if isinstance(contract, dict) and contract.get("profile") == "raid_full_hero_v2_precision_v2":
        from app.services.combat_v2.rational_profile import validate_stat
        return validate_stat(raw)
    if isinstance(contract, dict) and contract.get("profile") == "raid_full_hero_v2_precision_v1":
        from app.services.combat_v2.precision_profile import validate_stat
        return validate_stat(raw)
    if not isinstance(contract, dict) or contract.get("profile") != RAID_FULL or type(contract.get("version")) is not int or contract["version"] != 1:
        raise RaidAdmissionError("STAT_CONTRACT_UNSUPPORTED", "hero_stat_contract")
    for layer in ("innate", "equipment", "effective"):
        values = contract.get(layer)
        if not isinstance(values, dict) or set(values) != set(PRIMARY):
            raise RaidAdmissionError("STAT_CONTRACT_INCOMPLETE", layer)
        for k,v in values.items():
            if type(v) is not int or abs(v) > 2**53-1 or (layer != "equipment" and v < 0):
                raise RaidAdmissionError("NUMERIC_ENVELOPE", layer+"."+k)
    if not isinstance(contract.get("perks"),dict) or not isinstance(contract.get("derived"),dict):
        raise RaidAdmissionError("STAT_CONTRACT_INCOMPLETE", "perks/derived")
    expected_keys={"profile","version","innate","equipment","perks","effective","derived","generation_level"}
    if set(contract)!=expected_keys or type(contract.get("generation_level")) is not int or contract["generation_level"]<1:
        raise RaidAdmissionError("STAT_CONTRACT_UNSUPPORTED", "source contract fields")
    from app.core.derived_stats import CoreStats, compute_derived
    from dataclasses import asdict
    expected=asdict(compute_derived(CoreStats(**contract["effective"],generation_level=contract["generation_level"])))
    if contract['derived'] != expected:
        raise RaidAdmissionError("DERIVED_STAT_MISMATCH", "derived")
    if any(type(raw.get(k+"_base")) is not int or raw.get(k+"_base") != contract["effective"][k] for k in PRIMARY) or raw.get("equipment_bonus"):
        raise RaidAdmissionError("EFFECTIVE_STAT_MISMATCH", "runtime")
    if any(k in PRIMARY or k.removesuffix("_pct") in PRIMARY for k in raw.get("perk_bonus",{})):
        raise RaidAdmissionError("DOUBLE_PRIMARY_BONUS", "runtime")
    from app.services.combat_v2.raid_hero_resolver import finite_tree
    finite_tree(raw)
