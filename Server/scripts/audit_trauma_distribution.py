"""Behavior-neutral production-kernel trauma distribution audit.

Run from Server: python -m scripts.audit_trauma_distribution --workers 2
Plans and production hashes are frozen before simulation; completed cases resume.
No combat function is patched and the observer only reads runtime state.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
import hashlib
import json
from pathlib import Path
import time

from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2 import trauma_config as C
from app.services.combat_v2.backpedal_engagement import ANTI_STALL_DAMAGE_REENGAGE_TICKS
from app.services.combat_v2.runtime_models import ZoneArmorCoverage
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.trauma_pressure import pressure
from scripts.audit_defense_matrix import fixture

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/"artifacts/trauma-distribution-audit"
ARCHETYPES=("fast_vs_fast","fast_vs_heavy","heavy_vs_heavy","counter_defender","high_agility_defender")
SEVERITIES=("MINOR","MODERATE","SEVERE")
REPEATS={0,25,50,75,200,300,400,500,600,700,800,999}


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(",",":" )).encode()).hexdigest()


def source_hashes():
    paths=list((ROOT/"Server/app").rglob("*.py"))+list((ROOT/"client/scripts/combat_replay").rglob("*.gd"))
    return {str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}


def plan():
    rows=[]
    for archetype in ARCHETYPES:
        for profile in range(2):
            for armor in range(4):
                for seed in range(25):
                    name=f"distribution-{archetype}-p{profile}-a{armor}-s{seed:02}"
                    state=fixture(archetype,name)
                    participants=[]
                    for actor in state.participants:
                        zones=([],["TORSO"],["HEAD","ARMS","LEGS"],list(C.ZONES))[armor]
                        coverage=[ZoneArmorCoverage(source="audit:coverage",slot="audit",coverage_zones=zones,
                            zone_armor_multiplier=.8,zone_impact_resistance_multiplier=1.2)] if zones else []
                        stamina=(90,160)[profile]
                        participants.append(actor.model_copy(update=dict(stamina_base=stamina,starting_stamina=stamina,
                            agility_base=max(1,round(actor.agility_base*(.8 if profile==0 else 1.3))),equipment_coverage=coverage)))
                    # Round-trip validation catches fixture schema/invariant errors.
                    state=InitialBattleState.model_validate(state.model_copy(update={"participants":participants}).model_dump())
                    rows.append(dict(index=len(rows),name=name,archetype=archetype,profile=profile,armor=armor,
                        initial_state=state.model_dump(mode="json")))
    return rows


class ObservedKernel(CombatV2SimulationKernel):
    def __init__(self,**kwargs):
        super().__init__(**kwargs)
        self.observations=Counter()

    def _process_tick(self,context):
        super()._process_tick(context)
        for actor in context.combatants_by_id.values():
            if actor.hp<=0:continue
            self.observations["alive_actor_ticks"]+=1
            self.observations["forced_reengage_actor_ticks"]+=actor.forced_reengage_until_tick>context.current_tick
            self.observations["hazard_oscillation_actor_ticks"]+=bool(actor.hazard_oscillation_detected)
            self.observations["anti_stall_threshold_actor_ticks"]+=actor.ticks_without_damage>=ANTI_STALL_DAMAGE_REENGAGE_TICKS
            self.observations["injured_actor_ticks"]+=bool(actor.injuries)


def analyze(data,case,observations=None):
    actors={a["combatant_id"]:a for a in data["initial_state"]["participants"]}
    final={a["combatant_id"]:a for a in data["final_combatant_states"]}
    zones={cid:{z:dict(landed_hits=0,positive_contacts=0,hp_damage=0,attempted_trauma=0.0,
        retained_trauma=0.0,max_trauma=0.0,final_trauma=0.0,armor_damage_saved=0,
        threshold_ticks={},injury_ticks={},attack_types={},post_injury_attacks=0,
        post_injury_damage_dealt=0,post_injury_defenses=0) for z in C.ZONES} for cid in actors}
    events=data["events"];deaths={};counts=Counter();checks=Counter();violations=[];contact_rows=[]
    last_contact={};transitions={};prior_seq=-1;last_damage_tick=0;max_gap=0
    def violation(code,event):
        violations.append(dict(code=code,seq=event.get("seq"),tick=event.get("tick")))
    for i,e in enumerate(events):
        p=e["payload"];kind=e["event_type"];cid=e["actor_combatant_id"];tick=e["tick"]
        if e["seq"]<=prior_seq:violation("non_increasing_event_sequence",e)
        prior_seq=e["seq"]
        if kind=="DEATH":deaths[cid]=tick
        if kind in {"ATTACK_START","COUNTER_ATTACK_START"}:counts["attack_starts"]+=1
        if kind=="ATTACK":
            counts["total_attacks"]+=1
            counts["counters"]+=p.get("attack_type")=="counter"
            counts["continuations"]+=p.get("chain_depth",0)>1
            for s in zones.get(cid,{}).values():
                if s["injury_ticks"].get("MINOR",tick)>=tick:continue
                s["post_injury_attacks"]+=1
        if kind in {"MISS","DODGE"}:counts[kind.lower()]+=1
        if kind in {"BLOCK","PERFECT_BLOCK","PARRY"}:
            counts[kind.lower()]+=1
            defender=cid if kind=="PARRY" else p.get("target_id")
            for s in zones.get(defender,{}).values():
                if s["injury_ticks"].get("MINOR",tick)<tick:s["post_injury_defenses"]+=1
        if kind=="DAMAGE":
            amount=p.get("amount",0);counts["total_hp_damage"]+=amount
            counts["landed_hits"]+=1
            if amount>0:
                max_gap=max(max_gap,tick-last_damage_tick);last_damage_tick=tick
                for s in zones.get(cid,{}).values():
                    if s["injury_ticks"].get("MINOR",tick)<tick:s["post_injury_damage_dealt"]+=amount
            z=p.get("hit_zone")
            if z is None:
                counts["damage_without_zone"]+=1;continue
            if z not in C.ZONES:violation("invalid_zone",e);continue
            target=e["target_ids"][0];s=zones[target][z]
            s["landed_hits"]+=1;s["hp_damage"]+=amount
            s["armor_damage_saved"]+=p.get("zone_armor_mitigated_damage",0)
            if target in deaths:violation("damage_after_death_event",e)
            if amount<=0:continue
            s["positive_contacts"]+=1
            following=[]
            for j in range(i+1,len(events)):
                f=events[j]
                if f["tick"]!=tick or f["event_type"] in {"DAMAGE","ATTACK","ATTACK_START"}:break
                if f["actor_combatant_id"]==cid and target in f["target_ids"]:following.append(f)
            impact=next((f["payload"] for f in following if f["event_type"]=="HIT_REACTION"),{})
            knocked=any(f["event_type"]=="KNOCKDOWN" for f in following)
            computed=pressure(damage=amount,max_hp=actors[target]["max_hp"],zone=z,
                impact_ratio=impact.get("impact_ratio",0),knockdown=knocked,outcome=p["outcome"],
                armor=p["zone_armor_multiplier"],armor_impact=p["zone_armor_impact_resistance_multiplier"],
                resistance=actors[target].get("trauma_resistance_pct",0)/100)
            before=s["final_trauma"];after=round(min(C.TRAUMA_CAP,before+computed["trauma_added"]),6)
            s["attempted_trauma"]+=computed["trauma_added"];s["retained_trauma"]+=after-before
            s["final_trauma"]=after;s["max_trauma"]=max(s["max_trauma"],after)
            for severity,threshold in zip(SEVERITIES,C.THRESHOLDS):
                if after>=threshold:s["threshold_ticks"].setdefault(severity,tick)
            variant=p.get("attack_variant",p.get("skill_code",p.get("attack_type","unknown")))
            attack_key=str(variant)+("|continuation" if p.get("chain_depth",0)>1 else "|single")
            a=s["attack_types"].setdefault(attack_key,dict(contacts=0,hp_damage=0,attempted_trauma=0.0,retained_trauma=0.0))
            a["contacts"]+=1;a["hp_damage"]+=amount;a["attempted_trauma"]+=computed["trauma_added"];a["retained_trauma"]+=after-before
            deltas=[f for f in following if f["event_type"]=="TRAUMA_CHANGED"]
            expected=int(after!=before)
            checks["independently_recomputed_contacts"]+=1
            if len(deltas)!=expected:violation("missing_or_duplicate_trauma_delta",e)
            if deltas:
                dp=deltas[0]["payload"]
                if (dp["trauma_before"],dp["trauma_after"],dp["trauma_added"])!=(before,after,computed["trauma_added"]):violation("trauma_formula_or_state_mismatch",e)
                if impact and next(f["seq"] for f in following if f["event_type"]=="HIT_REACTION")>deltas[0]["seq"]:violation("trauma_before_impact",e)
            level=sum(after>=threshold for threshold in C.THRESHOLDS)
            previous_level=len(s["injury_ticks"])
            should_upgrade=p.get("remaining_hp",1)>0 and level>previous_level
            upgrades=[f for f in following if f["event_type"] in {"INJURY_APPLIED","INJURY_WORSENED"}]
            if len(upgrades)!=int(should_upgrade):violation("missing_or_duplicate_injury_transition",e)
            if upgrades and (upgrades[0]["payload"]["severity"]!=SEVERITIES[level-1] or upgrades[0]["event_type"]!=("INJURY_WORSENED" if previous_level else "INJURY_APPLIED")):
                violation("wrong_injury_severity_or_transition_kind",e)
            if p["outcome"]!="hit":checks["positive_blocked_contacts"]+=1
            if p.get("remaining_hp",1)<=0:checks["lethal_contact_trauma"]+=1
            if computed["trauma_armor_modifier"]>1:violation("armor_amplifies_direct_trauma_factor",e)
            contact=dict(seq=e["seq"],tick=tick,source=cid,target=target,zone=z,variant=variant,
                continuation=p.get("chain_depth",0)>1,counter=p.get("attack_type")=="counter",damage=amount,
                armor=p["zone_protection"],armor_damage_saved=p.get("zone_armor_mitigated_damage",0),
                blocked=p["outcome"]!="hit",living=p.get("remaining_hp",1)>0,**computed)
            contact_rows.append(contact);last_contact[(cid,target,z)]=contact
        if kind=="TRAUMA_CHANGED":
            z=p["hit_zone"];target=p["target_id"];contact=last_contact.get((cid,target,z))
            if not contact or contact["tick"]!=tick or contact["damage"]<=0:violation("orphan_or_no_damage_trauma",e)
            if target in deaths:violation("trauma_after_death_event",e)
            if not (0<=p["trauma_before"]<=p["trauma_after"]<=C.TRAUMA_CAP and 0<=p["trauma_added"]<=C.SINGLE_HIT_CAP):violation("invalid_trauma_bounds",e)
            transitions[(target,z)]=e
        if kind in {"INJURY_APPLIED","INJURY_WORSENED"}:
            target=p["target_id"];z=p["hit_zone"];s=zones[target][z]
            delta=transitions.get((target,z))
            if not delta or delta["tick"]!=tick or delta["seq"]>=e["seq"]:violation("injury_before_trauma_delta",e)
            contact=last_contact.get((cid,target,z))
            if target in deaths or not contact or not contact["living"]:violation("new_injury_on_eliminated_actor",e)
            for severity in SEVERITIES[:SEVERITIES.index(p["severity"])+1]:s["injury_ticks"].setdefault(severity,tick)
    for cid,by_zone in zones.items():
        for z,s in by_zone.items():
            if abs(s["final_trauma"]-final[cid]["zone_trauma"][z])>1e-6:violations.append(dict(code="final_trauma_mismatch",actor=cid,zone=z))
            s["final_injury"]=final[cid]["injuries"].get(z)
            expected=next((v for v in reversed(SEVERITIES) if v in s["injury_ticks"]),None)
            if s["final_injury"]!=expected:violations.append(dict(code="final_injury_mismatch",actor=cid,zone=z))
            s["alive_until_tick"]=deaths.get(cid,data["total_ticks"])
            s["injury_remaining_ticks"]={k:s["alive_until_tick"]-t for k,t in s["injury_ticks"].items()}
    max_gap=max(max_gap,data["total_ticks"]-last_damage_tick)
    return dict(audit_version=2,name=case["name"],seed=data["initial_state"]["seed_fingerprint"],archetype=case.get("archetype","legacy"),
        profile=case.get("profile"),armor=case.get("armor"),participants=list(actors),winner=data["winner_team"],
        ticks=data["total_ticks"],end_reason=data["end_reason"],counts=dict(counts),checks=dict(checks),
        final_hp={cid:s["hp"] for cid,s in final.items()},max_no_damage_gap=max_gap,
        safeguards=dict(observations or {}),zones=zones,contacts=contact_rows,violations=violations)


def run_case(case):
    started=time.perf_counter();path=OUT/"cases"/(case["name"]+".json")
    if path.exists():
        cached=json.loads(path.read_text())
        if cached.get("audit_version")==2:return cached
    state=InitialBattleState.model_validate(case["initial_state"])
    kernel=ObservedKernel(max_ticks=1800)
    result=kernel.run_battle(state,enable_decision_trace=False)
    data=result.model_dump(mode="json",exclude={"decision_trace"});data["initial_state"]=case["initial_state"]
    row=analyze(data,case,kernel.observations)
    row["result_digest"]=digest(data);row["determinism_runs"]=1;row["observer_neutrality_checked"]=False
    if case["index"] in REPEATS:
        for _ in range(2):
            plain=CombatV2SimulationKernel(max_ticks=1800).run_battle(state,enable_decision_trace=False)
            again=plain.model_dump(mode="json",exclude={"decision_trace"});again["initial_state"]=case["initial_state"]
            assert digest(again)==row["result_digest"],case["name"]
            row["determinism_runs"]+=1
        row["observer_neutrality_checked"]=True
        (OUT/"replays"/(case["name"]+".json")).write_text(json.dumps(data))
    if row["violations"] or row["end_reason"]!="elimination":
        (OUT/"replays"/(case["name"]+".json")).write_text(json.dumps(data))
    row["elapsed_seconds"]=round(time.perf_counter()-started,4)
    path.write_text(json.dumps(row))
    return row


def main():
    parser=argparse.ArgumentParser();parser.add_argument("--workers",type=int,default=2);parser.add_argument("--limit",type=int)
    args=parser.parse_args()
    for directory in (OUT,OUT/"cases",OUT/"replays"):directory.mkdir(exist_ok=True)
    cases=plan();hashes=source_hashes()
    for name,value in (("plan",cases),("production-hashes",hashes)):
        p=OUT/(name+".json")
        if p.exists():assert json.loads(p.read_text())==value,name+" changed since frozen audit"
        else:p.write_text(json.dumps(value,indent=2))
    selected=cases[:args.limit] if args.limit else cases
    start=time.perf_counter();rows=[]
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        for row in pool.map(run_case,selected,chunksize=1):
            rows.append(row)
            print(len(rows),row["name"],row["end_reason"],row["ticks"],"violations",len(row["violations"]),flush=True)
    assert source_hashes()==hashes,"Production sources changed during audit"
    status=dict(planned=len(cases),completed=len(rows),elapsed_seconds=time.perf_counter()-start,
        end_reasons=dict(Counter(r["end_reason"] for r in rows)),violations=sum(len(r["violations"]) for r in rows),
        determinism_cases=sum(r["observer_neutrality_checked"] for r in rows))
    (OUT/"run-status.json").write_text(json.dumps(status,indent=2));print(json.dumps(status),flush=True)


if __name__=="__main__":main()
