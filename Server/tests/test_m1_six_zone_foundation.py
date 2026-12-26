"""Versioned anatomy contracts and independent authoritative state."""
from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import pytest
from pydantic import ValidationError
from app.schemas.combat_v2_events import BattleEvent
from app.schemas.combat_v2_replay import InitialBattleState, ReplayCheckpoint, ReplayManifest
from app.services.combat_v2.anatomy_policy import *
from app.services.combat_v2.hit_location_runtime import select_hit_location
from app.services.combat_v2.runtime_models import CombatantSnapshot, ZoneArmorCoverage
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.trauma_runtime import apply_trauma, injury_penalty
from app.services.combat_v2.trauma_pressure import pressure
from app.services.combat_v2.damage_resolution import resolve_direct_damage
from app.services.combat_v2.effect_runtime import can_move, can_basic_attack, current_move_speed_cm_per_tick
from app.services.combat_v2.room_bridge import CombatV2RoomBridge
from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
from tests.test_combat_v2_impact import impact_context
from tests.test_combat_v2_movement_runtime import _initial_state


def six_state(injured=False):
    _, a, b = impact_context(15)
    participants = []
    for actor in (a, b):
        raw = actor.snapshot.model_dump()
        raw.update(healthy_state())
        if injured:
            raw["injuries"] = {z: "SEVERE" for z in ZONES if "LEG" in z}
            raw["zone_trauma"].update({z: 85.0 for z in raw["injuries"]})
        participants.append(CombatantSnapshot.model_validate(raw))
    raw = _initial_state(battle_uuid="m1-contract", seed_fingerprint="m1-seed", participants=[]).model_dump()
    raw.update({key: 2 for key in ("schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version")})
    raw.update(zone_order=list(ZONES), participants=participants)
    return InitialBattleState.model_validate(raw)


def six_context():
    c = SimulationContext.from_initial_state(six_state())
    return c, c.combatants_by_id["a0"], c.combatants_by_id["b0"]


VECTORS = [("LEFT_ARM", "0449f19b83136cd6"), ("RIGHT_LEG", "cdf3990057df6de4"),
           ("RIGHT_ARM", "8cce3fd2428b3fbb"), ("RIGHT_LEG", "c42ba21cba0e2ab7"),
           ("RIGHT_ARM", "ce69d2cec8d72522"), ("LEFT_LEG", "1cadde2a788cc7f4")]

@pytest.mark.parametrize("index,expected", enumerate(VECTORS))
def test_fixed_canonical_side_vectors(index, expected):
    assert anatomical_side(seed="seed", battle_uuid="battle", tick=42, source_id="a0", target_id="b0",
        attack_index=index, variant="basic_cross", family="ARMS" if index % 2 == 0 else "LEGS") == expected

@pytest.mark.parametrize("variant", ["jab", "cross", "hook", "heavy", "tired_light", "counter_punch"])
@pytest.mark.parametrize("guarded", [False, True])
def test_family_weights_rolls_and_rng_preserved(variant, guarded):
    c, a, b = impact_context()
    b.guard_active = guarded
    legacy = b.snapshot
    raw = legacy.model_dump(); raw.update(healthy_state())
    modern = CombatantSnapshot.model_validate(raw)
    rng = c.rng.getstate()
    counts = {z: 0 for z in ZONES}
    for i in range(2000):
        a.attack_start_seq = i
        a.anatomical_attack_index = i
        b.snapshot = legacy
        old = select_hit_location(context=c, source=a, target=b, variant=variant)
        b.snapshot = modern
        new = select_hit_location(context=c, source=a, target=b, variant=variant)
        assert FAMILIES[new["hit_zone"]] == old["hit_zone"]
        for key in ("hit_zone_weights", "hit_zone_roll", "zone_damage_multiplier", "zone_impact_multiplier", "zone_posture_multiplier", "zone_knockdown_modifier"):
            assert new[key] == old[key]
        counts[new["hit_zone"]] += 1
    for family in ("ARM", "LEG"):
        total = counts["LEFT_"+family] + counts["RIGHT_"+family]
        assert .40 < counts["LEFT_"+family] / total < .60
    assert c.rng.getstate() == rng


def test_side_independent_of_event_counter_and_armor():
    c, a, b = six_context()
    original = {}
    for seq in range(200):
        a.attack_start_seq = seq
        p = select_hit_location(context=c, source=a, target=b, variant="cross")
        if p["hit_zone_family"] in ("ARMS", "LEGS"):
            old = original.setdefault(p["hit_zone_family"], p["hit_zone"])
            assert old == p["hit_zone"]
    assert len(original) == 2
    b.snapshot = b.snapshot.model_copy(update={"equipment_coverage": [ZoneArmorCoverage(source="left", slot="weapon", coverage_zones=["LEFT_ARM", "LEFT_LEG"], zone_armor_multiplier=.8)]})
    for seq in range(200):
        a.attack_start_seq = seq
        p = select_hit_location(context=c, source=a, target=b, variant="cross")
        if p["hit_zone_family"] in original:
            assert p["hit_zone"] == original[p["hit_zone_family"]]


@pytest.mark.parametrize("zone", ZONES)
def test_independent_trauma_thresholds_critical_and_cap(zone):
    c, a, b = six_context()
    b.snapshot = b.snapshot.model_copy(update={"max_hp": 1000})
    loc = select_hit_location(context=c, source=a, target=b, variant="cross")
    loc["hit_zone"] = zone
    resolution = replace(resolve_direct_damage(context=c, source=a, target=b, raw_power=10, attack_type="basic"),
                         hit_location=loc, final_damage=10, outcome="hit", is_critical=True)
    for tick in range(120):
        c.current_tick = tick
        apply_trauma(context=c, source=a, target=b, resolution=resolution)
    assert b.zone_trauma == {z: 100.0 if z == zone else 0.0 for z in ZONES}
    assert b.injuries == {zone: "SEVERE"}
    transitions = [e for e in c.events if e.event_type.value.startswith("INJURY_")]
    assert [e.payload["trauma_after"] for e in transitions] == [30, 55, 85]
    assert [e.payload["new_severity"] for e in transitions] == list(SEVERITIES)
    for event in c.events:
        assert event.schema_version == 2 and event.payload["critical"] is True
        assert BattleEvent.model_validate_json(event.model_dump_json()) == event

@pytest.mark.parametrize("zone", ZONES)
def test_pressure_formula_uses_family_without_multiplier(zone):
    args = dict(damage=20, max_hp=300, impact_ratio=1.1, knockdown=True, outcome="hit", armor=.8)
    assert pressure(zone=zone, **args) == pressure(zone=FAMILIES[zone], **args)

@pytest.mark.parametrize("zone", ZONES)
def test_armor_overlap_applies_strongest_once_after_side(zone):
    c, a, b = six_context()
    for i in range(1000):
        a.attack_start_seq = a.anatomical_attack_index = i
        p = select_hit_location(context=c, source=a, target=b, variant="cross")
        if p["hit_zone"] == zone: break
    else: pytest.fail(zone)
    b.snapshot = b.snapshot.model_copy(update={"equipment_coverage": [
        ZoneArmorCoverage(source="family", slot="any", coverage_zones=[FAMILIES[zone]], zone_armor_multiplier=.9),
        ZoneArmorCoverage(source="exact", slot="any", coverage_zones=[zone], zone_armor_multiplier=.8),
        ZoneArmorCoverage(source="other", slot="any", coverage_zones=["RIGHT_ARM" if zone != "RIGHT_ARM" else "LEFT_ARM"], zone_armor_multiplier=.75)]})
    p = select_hit_location(context=c, source=a, target=b, variant="cross")
    assert p["hit_zone"] == zone and p["zone_armor_multiplier"] == .8
    assert p["zone_armor_source"] == ["family", "exact"]

@pytest.mark.parametrize("family", ["ARMS", "LEGS"])
def test_bilateral_family_effects_are_max_and_remain_live(family):
    c, a, b = six_context()
    limbs = ("LEFT_ARM", "RIGHT_ARM") if family == "ARMS" else ("LEFT_LEG", "RIGHT_LEG")
    b.injuries[limbs[0]] = "SEVERE"
    one = injury_penalty(b, family)
    b.injuries[limbs[1]] = "SEVERE"
    assert injury_penalty(b, family) == one == .12
    assert can_move(b) and can_basic_attack(b) and current_move_speed_cm_per_tick(b) >= 1
    assert set(b.injuries) == set(limbs)
    from app.services.combat_v2.injury_ai_runtime import self_injuries
    assert self_injuries(b)[family] == "SEVERE"

@pytest.mark.parametrize("mutation", ["missing_trauma", "missing_injuries", "unknown", "legacy", "order", "nan", "bool", "severity", "version", "downgraded_order", "bool_version"])
def test_snapshot_rejects_malformed_v2(mutation):
    raw = six_state().participants[0].model_dump()
    if mutation == "missing_trauma": del raw["zone_trauma"]["LEFT_ARM"]
    if mutation == "missing_injuries": del raw["injuries"]
    if mutation == "unknown": raw["injuries"]["TAIL"] = "MINOR"
    if mutation == "legacy": raw["injuries"]["ARMS"] = "MINOR"
    if mutation == "order": raw["zone_order"].reverse()
    if mutation == "nan": raw["zone_trauma"]["LEFT_ARM"] = float("nan")
    if mutation == "bool": raw["zone_trauma"]["LEFT_ARM"] = True
    if mutation == "severity": raw["injuries"]["LEFT_ARM"] = "HEALTHY"
    if mutation == "version": raw["anatomy_version"] = 3
    if mutation == "bool_version": raw["anatomy_version"] = True
    if mutation == "downgraded_order":
        raw["anatomy_version"] = 1
        raw["zone_trauma"] = {z: 0 for z in LEGACY_ZONES}
    with pytest.raises((ValidationError, ValueError)):
        CombatantSnapshot.model_validate(raw)

@pytest.mark.parametrize("key", ["schema_version", "replay_schema_version", "event_schema_version", "checkpoint_schema_version", "anatomy_version", "zone_order"])
def test_initial_and_manifest_missing_v2_contract_rejected(key):
    state = six_state(); raw = state.model_dump(); del raw[key]
    with pytest.raises(ValidationError): InitialBattleState.model_validate(raw)
    if key == "zone_order": return
    raw = CombatV2RoomBridge(None)._build_prepared_manifest(state).model_dump(); del raw[key]
    with pytest.raises(ValidationError): ReplayManifest.model_validate(raw)

@pytest.mark.parametrize("mutation", ["missing", "legacy", "unknown", "severity", "target", "delta"])
def test_v2_event_malformed_rejected(mutation):
    payload = dict(hit_zone="LEFT_ARM", trauma_before=29, trauma_after=30, new_severity="MINOR", critical=True)
    raw = dict(schema_version=2, battle_uuid="b", seq=0, tick=1, time_ms=100, phase="ENGAGEMENT", event_type="INJURY_APPLIED", target_ids=["b0"], payload=payload)
    if mutation == "missing": del payload["new_severity"]
    if mutation == "legacy": payload["hit_zone"] = "ARMS"
    if mutation == "unknown": payload["hit_zone"] = "TAIL"
    if mutation == "severity": payload["new_severity"] = "EXTREME"
    if mutation == "target": raw["target_ids"] = []
    if mutation == "delta": payload["trauma_after"] = float("inf")
    with pytest.raises(ValidationError): BattleEvent.model_validate(raw)

@pytest.mark.parametrize("injured", [False, True])
def test_v2_deterministic_battle_and_complete_checkpoints(injured):
    state = six_state(injured)
    kernel = CombatV2SimulationKernel(max_ticks=1800)
    first = kernel.run_battle(state)
    second = kernel.run_battle(InitialBattleState.model_validate_json(state.model_dump_json()))
    assert first.model_dump(exclude={"decision_trace"}) == second.model_dump(exclude={"decision_trace"})
    assert first.end_reason == "elimination" and first.total_ticks < 1800
    assert any(e.event_type.value == "MOVE" for e in first.events)
    service = CombatV2SimulationPersistenceService(None)
    checkpoints = service._build_checkpoints(initial_state=state, simulation_result=first)
    for cp in checkpoints:
        assert cp.checkpoint_schema_version == cp.schema_version == 2
        assert ReplayCheckpoint.model_validate_json(cp.model_dump_json()) == cp
        for row in cp.combatant_states: validate_state(row)
        bad = cp.model_dump(); del bad["combatant_states"][0]["zone_trauma"]["RIGHT_LEG"]
        with pytest.raises(ValidationError): ReplayCheckpoint.model_validate(bad)
    if injured:
        for row in first.final_combatant_states:
            assert row["injuries"]["LEFT_LEG"] == row["injuries"]["RIGHT_LEG"] == "SEVERE"


def test_v1_snapshot_bytes_and_anatomy_remain_legacy():
    c, a, b = impact_context()
    raw = a.snapshot.model_dump()
    assert not set(("anatomy_version", "zone_order", "zone_trauma", "injuries")) & raw.keys()
    assert CombatantSnapshot.model_validate(raw).model_dump() == raw
    b.injuries["ARMS"] = "SEVERE"
    assert injury_penalty(b, "ARMS") == .12 and b.injuries == {"ARMS": "SEVERE"}
    assert set(b.zone_trauma) == set(LEGACY_ZONES)


def test_counter_commitment_advances_actor_ordinal_once():
    from tests.test_combat_v2_counter_attack_executes import _open_counter_window
    context, kernel, defender, pursuer = _open_counter_window()
    for actor in (defender, pursuer):
        raw = actor.snapshot.model_dump(); raw.update(healthy_state())
        actor.snapshot = CombatantSnapshot.model_validate(raw)
        actor.zone_trauma = dict(actor.snapshot.zone_trauma)
    context.emitter.event_schema_version = 2
    assert defender.anatomical_attack_index == 0
    assert kernel._try_execute_counter(context=context, attacker=defender)
    assert defender.anatomical_attack_index == 1
    assert any(e.event_type.value == "COUNTER_ATTACK_START" for e in context.events)
    assert not kernel._try_execute_counter(context=context, attacker=defender)
    assert defender.anatomical_attack_index == 1
