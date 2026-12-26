"""Deterministic pressure, threshold transitions and anti-lock contracts."""
from dataclasses import replace
import copy
import pytest

from app.services.combat_v2 import trauma_config as C
from app.services.combat_v2.trauma_pressure import pressure
from app.services.combat_v2.trauma_runtime import apply_trauma, injury_penalty
from app.services.combat_v2.damage_resolution import resolve_direct_damage, emit_damage_resolution_event
from app.services.combat_v2.effect_runtime import current_move_speed_cm_per_tick, can_move, can_basic_attack
from app.services.combat_v2.impact_runtime import _modifier
from app.services.combat_v2.stamina_runtime import restore_stamina
from tests.test_combat_v2_impact import impact_context
from tests.test_combat_v2_hit_locations import location, hit


def contact(c, a, b, zone="HEAD", damage=10, outcome="hit"):
    loc = location(c, a, b, zone)
    r = resolve_direct_damage(context=c, source=a, target=b, raw_power=10, attack_type="basic")
    return replace(r, hit_location=loc, outcome=outcome, final_damage=damage)


def add(c, a, b, zone="HEAD", damage=10, **kwargs):
    return apply_trauma(context=c, source=a, target=b, resolution=contact(c,a,b,zone,damage), **kwargs)


@pytest.mark.parametrize("outcome", ["miss", "dodge", "parry"])
def test_avoidance_zero_pressure_and_state(outcome):
    c,a,b=impact_context()
    assert pressure(damage=100,max_hp=100,zone="HEAD",outcome=outcome)["trauma_added"]==0
    apply_trauma(context=c,source=a,target=b,resolution=contact(c,a,b,outcome=outcome))
    assert not any(b.zone_trauma.values()) and not b.injuries and not c.events


@pytest.mark.parametrize("zone", C.ZONES)
def test_zone_independence_and_determinism(zone):
    c,a,b=impact_context(); original=copy.deepcopy((c.seed_fingerprint,a,b))
    first=add(c,a,b,zone)
    assert {z for z,v in b.zone_trauma.items() if v>0}=={zone}
    c2,a2,b2=impact_context()
    assert add(c2,a2,b2,zone)==first
    assert c.seed_fingerprint==original[0]


@pytest.mark.parametrize("zone", C.ZONES)
def test_accumulation_upgrades_once_without_duplicate_or_over_severe(zone):
    c,a,b=impact_context()
    b.snapshot=b.snapshot.model_copy(update={"max_hp":1000})
    for i in range(120):
        c.current_tick=i
        add(c,a,b,zone,damage=10)
    assert b.zone_trauma[zone]==100 and b.injuries=={zone:"SEVERE"}
    events=[e for e in c.events if e.event_type.value.startswith("INJURY_")]
    assert [e.event_type.value for e in events]==["INJURY_APPLIED","INJURY_WORSENED","INJURY_WORSENED"]
    assert [e.payload["severity"] for e in events]==list(C.SEVERITIES)
    assert [e.payload["trauma_after"] for e in events]==list(C.THRESHOLDS)
    assert not b.active_effects


@pytest.mark.parametrize("outcome", ["hit", "block", "perfect_block"])
def test_defense_composes_with_actual_damage(outcome):
    base=pressure(damage=20,max_hp=200,zone="HEAD",impact_ratio=1)
    value=pressure(damage=20,max_hp=200,zone="HEAD",impact_ratio=1,outcome=outcome)
    assert value["trauma_added"]==pytest.approx(base["trauma_added"]*C.DEFENSE_MODIFIERS[outcome])
    assert pressure(damage=0,max_hp=200,zone="HEAD",impact_ratio=10,outcome=outcome)["trauma_added"]==0


@pytest.mark.parametrize("zone", C.ZONES)
def test_resolved_armor_reduces_pressure_only_on_coverage(hit,zone):
    from app.services.combat_v2.runtime_models import ZoneArmorCoverage
    c,a,b=impact_context(); location(c,a,b,zone)
    r=resolve_direct_damage(context=c,source=a,target=b,raw_power=20,attack_type="basic",hit_location_variant="cross")
    base=apply_trauma(context=c,source=a,target=b,resolution=r)["trauma_added"]
    b.snapshot=b.snapshot.model_copy(update={"equipment_coverage":[ZoneArmorCoverage(source="helmet",slot="helmet",coverage_zones=["HEAD"],zone_armor_multiplier=.8,zone_impact_resistance_multiplier=1.2)]})
    r=resolve_direct_damage(context=c,source=a,target=b,raw_power=20,attack_type="basic",hit_location_variant="cross")
    actual=apply_trauma(context=c,source=a,target=b,resolution=r)["trauma_added"]
    assert actual<base if zone=="HEAD" else actual==base


def test_damage_and_impact_are_distinct_and_capped():
    low=pressure(damage=10,max_hp=1000,zone="HEAD",impact_ratio=.5)
    high=pressure(damage=20,max_hp=1000,zone="HEAD",impact_ratio=.5)
    heavy=pressure(damage=10,max_hp=1000,zone="HEAD",impact_ratio=1.5)
    down=pressure(damage=10,max_hp=1000,zone="HEAD",impact_ratio=1.5,knockdown=True)
    assert low["trauma_added"]<high["trauma_added"] and low["trauma_added"]<heavy["trauma_added"]<down["trauma_added"]
    assert down["trauma_impact_component"]-heavy["trauma_impact_component"]==2
    extreme=pressure(damage=100000,max_hp=1,zone="HEAD",impact_ratio=100,knockdown=True,dealt=100)
    assert extreme["trauma_added"]==30 and extreme["trauma_impact_component"]==6


@pytest.mark.parametrize("severity", C.SEVERITIES)
@pytest.mark.parametrize("zone", C.ZONES)
def test_injury_penalties_are_capped_and_do_not_disable_actions(severity,zone):
    c,a,b=impact_context(); b.injuries[zone]=severity
    assert injury_penalty(b,zone)==C.INJURY_PENALTIES[severity]<=.12
    assert can_basic_attack(b) and can_move(b)
    assert b.control_state=="none" and not b.active_effects
    assert _modifier(b,"stagger_received_pct",0)==(injury_penalty(b,zone) if zone=="HEAD" else 0)
    assert _modifier(b,"guard_posture_received_pct",0)==(injury_penalty(b,zone) if zone=="ARMS" else 0)


@pytest.mark.parametrize("speed", [0,1,2,60])
@pytest.mark.parametrize("severity", C.SEVERITIES)
def test_leg_positive_soft_floor_preserves_true_immobility(speed,severity):
    c,a,b=impact_context(); b.snapshot=b.snapshot.model_copy(update={"move_speed_cm_per_tick":speed}); b.injuries["LEGS"]=severity
    actual=current_move_speed_cm_per_tick(b)
    assert 1<=actual<=speed if speed else actual==0
    for control in ("root","stun"):
        b.control_state=control
        assert not can_move(b)


@pytest.mark.parametrize("reason", ["idle","guard","retreat_distance_gain","skill_restore"])
def test_torso_regen_floor_no_hp_damage_or_max_hp_change(reason):
    c,a,b=impact_context();b.stamina=0;b.injuries["TORSO"]="SEVERE";hp=b.hp;maximum=b.snapshot.max_hp
    restored=restore_stamina(context=c,combatant=b,amount=10,reason=reason)
    assert restored.amount==pytest.approx(10 if reason=="skill_restore" else 8.8)
    assert b.hp==hp and b.snapshot.max_hp==maximum


@pytest.mark.parametrize("variant", ["jab","cross","counter_punch","heavy"])
def test_chain_counter_punish_have_no_hidden_bonus(variant):
    c,a,b=impact_context();a.chain_depth=2;a.punish_commit={"reason":"test"}
    p=add(c,a,b,variant=variant)
    assert p["trauma_added"]==pressure(damage=10,max_hp=b.snapshot.max_hp,zone="HEAD")["trauma_added"]
    assert p["attack_variant"]==variant


def test_dead_target_records_trauma_but_never_new_injury():
    c,a,b=impact_context();b.hp=0
    for i in range(10):add(c,a,b,damage=1000)
    assert b.zone_trauma["HEAD"]==100 and not b.injuries
    assert not any(e.event_type.value.startswith("INJURY_") for e in c.events)


def test_perk_hooks_resistance_threshold_and_effect():
    c,a,b=impact_context();b.snapshot=b.snapshot.model_copy(update={"perk_bonus":{"head_trauma_resistance":1}})
    assert add(c,a,b)["trauma_added"]==0
    b.snapshot=b.snapshot.model_copy(update={"perk_bonus":{"injury_threshold_multiplier":2,"injury_effect_resistance":1}})
    for i in range(100):add(c,a,b,damage=1000)
    assert b.injuries["HEAD"]=="MINOR" and injury_penalty(b,"HEAD")==0


def test_head_injury_does_not_change_hit_rng(hit):
    c,a,b=impact_context()
    plain=resolve_direct_damage(context=c,source=a,target=b,raw_power=10,attack_type="basic",hit_location_variant="cross")
    b.injuries["HEAD"]="SEVERE"
    injured=resolve_direct_damage(context=c,source=a,target=b,raw_power=10,attack_type="basic",hit_location_variant="cross")
    assert plain==injured


def test_actual_damage_path_applies_trauma_after_impact_and_localized(hit):
    c,a,b=impact_context();r=contact(c,a,b,damage=100)
    emit_damage_resolution_event(context=c,source=a,target=b,resolution=r,attack_type="basic")
    assert b.zone_trauma["HEAD"]>0
    kinds=[e.event_type.value for e in c.events]
    assert kinds.index("DAMAGE")<kinds.index("HIT_REACTION")<kinds.index("DEBUFF_APPLIED")<kinds.index("TRAUMA_CHANGED")


def test_runtime_serialization_preserves_both_independent_layers():
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    c,a,b=impact_context();b.zone_trauma["ARMS"]=56;b.injuries["ARMS"]="MODERATE"
    # Same serializer used for checkpoints and final state.
    state=CombatV2SimulationKernel()._serialize_combatant_state(b)
    assert state["zone_trauma"]==b.zone_trauma and state["injuries"]==b.injuries
    state["zone_trauma"]["ARMS"]=0
    assert b.zone_trauma["ARMS"]==56
