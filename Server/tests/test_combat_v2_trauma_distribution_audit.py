"""Audit correctness: known event tapes, corrupt tapes, and observer neutrality."""
import copy
import pytest
from scripts.audit_trauma_distribution import analyze, ObservedKernel, digest
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel


def tape(damages=(30,30,30),armor=1,max_hp=100,impact_ratio=0):
    zones=("HEAD","TORSO","ARMS","LEGS")
    events=[];hp=max_hp;trauma=0;severity=None
    def emit(kind,tick,payload,actor="a",targets=None):
        events.append(dict(seq=len(events)+1,tick=tick,event_type=kind,actor_combatant_id=actor,
            target_ids=["b"] if targets is None else targets,payload=payload))
    for index,amount in enumerate(damages):
        tick=(index+1)*10;hp=max(0,hp-amount)
        emit("ATTACK",tick,dict(attack_type="basic",chain_depth=1))
        payload=dict(amount=amount,hit_zone="TORSO",outcome="hit",remaining_hp=hp,
            zone_armor_multiplier=armor,zone_armor_impact_resistance_multiplier=1,
            zone_protection="unarmored",attack_variant="cross")
        emit("DAMAGE",tick,payload)
        if impact_ratio:emit("HIT_REACTION",tick,dict(impact_ratio=impact_ratio))
        added=round(min(30,(100*amount/max_hp+min(6,2*impact_ratio))*(armor**.5)),6);after=round(min(100,trauma+added),6)
        change=dict(target_id="b",hit_zone="TORSO",trauma_before=trauma,trauma_after=after,trauma_added=added)
        if after!=trauma:emit("TRAUMA_CHANGED",tick,change)
        level=sum(after>=t for t in (30,55,85));next_severity=(None,"MINOR","MODERATE","SEVERE")[level]
        if hp>0 and next_severity!=severity:
            emit("INJURY_WORSENED" if severity else "INJURY_APPLIED",tick,dict(change,severity=next_severity))
            severity=next_severity
        trauma=after
        if hp==0:emit("DEATH",tick,{},actor="b",targets=[])
    return dict(initial_state=dict(seed_fingerprint="audit-known-tape",participants=[dict(combatant_id=c,max_hp=max_hp) for c in ("a","b")]),
        final_combatant_states=[dict(combatant_id="a",hp=max_hp,zone_trauma={z:0 for z in zones},injuries={}),
            dict(combatant_id="b",hp=hp,zone_trauma={z:trauma if z=="TORSO" else 0 for z in zones},injuries={"TORSO":severity} if severity else {})],
        events=events,total_ticks=len(damages)*10,winner_team="a",end_reason="elimination" if hp==0 else "time_limit")


def test_audit_known_threshold_timing_and_contact_totals():
    result=analyze(tape(),{"name":"known"})
    zone=result["zones"]["b"]["TORSO"]
    assert not result["violations"]
    assert zone["injury_ticks"]=={"MINOR":10,"MODERATE":20,"SEVERE":30}
    assert zone["attempted_trauma"]==90 and zone["retained_trauma"]==90
    assert result["counts"]["total_hp_damage"]==90 and result["counts"]["total_attacks"]==3


def test_audit_does_not_call_lethal_threshold_an_actionable_injury():
    result=analyze(tape((30,30,40)),{"name":"lethal"})
    zone=result["zones"]["b"]["TORSO"]
    assert not result["violations"]
    assert zone["threshold_ticks"]["SEVERE"]==30
    assert "SEVERE" not in zone["injury_ticks"]
    assert result["checks"]["lethal_contact_trauma"]==1


def test_audit_separates_capped_retained_trauma_from_attempted_pressure():
    result=analyze(tape((30,)*10,max_hp=500,impact_ratio=3),{"name":"capped"})
    zone=result["zones"]["b"]["TORSO"]
    assert not result["violations"]
    assert zone["attempted_trauma"]==120 and zone["retained_trauma"]==100
    assert zone["positive_contacts"]==10 and zone["final_trauma"]==100


@pytest.mark.parametrize("fault,expected",[
    ("duplicate","missing_or_duplicate_trauma_delta"),
    ("missing","missing_or_duplicate_trauma_delta"),
    ("negative","invalid_trauma_bounds"),
    ("no_damage","orphan_or_no_damage_trauma"),
    ("injury_missing","missing_or_duplicate_injury_transition"),
    ("after_death","trauma_after_death_event"),
])
def test_audit_detects_corrupted_event_tapes(fault,expected):
    data=tape();events=data["events"]
    index=next(i for i,e in enumerate(events) if e["event_type"]=="TRAUMA_CHANGED")
    if fault=="duplicate":events.insert(index,copy.deepcopy(events[index]))
    if fault=="missing":events.pop(index)
    if fault=="negative":events[index]["payload"]["trauma_after"]=-1
    if fault=="no_damage":events[index-1]["payload"]["amount"]=0
    if fault=="injury_missing":events.pop(index+1)
    if fault=="after_death":events.insert(index,dict(seq=0,tick=10,event_type="DEATH",actor_combatant_id="b",target_ids=[],payload={}))
    for i,e in enumerate(events):e["seq"]=i+1
    result=analyze(data,{"name":"corrupt"})
    assert expected in {v["code"] for v in result["violations"]}


@pytest.mark.parametrize("trace",[False,True])
def test_audit_observer_does_not_change_simulation_or_trace(trace):
    from scripts.audit_defense_matrix import fixture
    state=fixture("fast_vs_fast","audit-observer-neutral")
    plain=CombatV2SimulationKernel(max_ticks=60).run_battle(state,enable_decision_trace=trace)
    observer=ObservedKernel(max_ticks=60)
    watched=observer.run_battle(state,enable_decision_trace=trace)
    assert digest(plain.model_dump(mode="json",exclude={"decision_trace"}))==digest(watched.model_dump(mode="json",exclude={"decision_trace"}))
    if trace:assert plain.decision_trace.to_dict()==watched.decision_trace.to_dict()
    assert observer.observations["alive_actor_ticks"]>0
