"""Predeclared, outcome-unselected matrix; freeze before injury AI changes."""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from app.services.combat_v2.runtime_models import ZoneArmorCoverage
from scripts.audit_defense_matrix import fixture
from scripts.validate_chains import CheckedKernel

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/"artifacts/injury-ai-baseline"
ZONES=("HEAD","TORSO","ARMS","LEGS")


def cases():
    archetypes=("fast_vs_fast","fast_vs_heavy","heavy_vs_heavy","counter_defender","high_agility_defender")
    plan=[(a,p,armor,s) for a in archetypes for p in range(2) for armor in range(3) for s in range(4)]
    plan += [("mixed_5v5",i%2,(i//2)%3,i) for i in range(20)]
    for i,(archetype,profile,armor,seed) in enumerate(plan):
        name=f"case-{i:03}-{archetype}-p{profile}-a{armor}-s{seed}"
        state=fixture(archetype,"injury-ai-audit-"+name)
        actors=[]
        for actor in state.participants:
            stamina=90 if profile==0 else 160
            zones=[] if armor==0 else ["TORSO"] if armor==1 else ["HEAD","ARMS","LEGS"]
            coverage=[ZoneArmorCoverage(source="audit:coverage",slot="audit",coverage_zones=zones,
                zone_armor_multiplier=.8,zone_impact_resistance_multiplier=1.2)] if zones else []
            actors.append(actor.model_copy(update=dict(agility_base=max(1,round(actor.agility_base*(.8 if profile==0 else 1.3))),
                stamina_base=stamina,starting_stamina=stamina,equipment_coverage=coverage)))
        yield name,state.model_copy(update={"participants":actors})


def analyze(data,name):
    counts={key:Counter({z:0 for z in ZONES}) for key in
            ("damaging_contacts","injured_zones","minor_injuries","moderate_injuries","severe_injuries","damage_by_zone","trauma_added_by_zone","armor_reduction_by_zone")}
    injuries={};timing={};first=None;minor_to_moderate=[];moderate_to_severe=[];deaths={}
    for e in data["events"]:
        p=e["payload"];kind=e["event_type"];zone=p.get("hit_zone")
        if kind=="DAMAGE" and zone and p.get("amount",0)>0:
            counts["damaging_contacts"][zone]+=1
            counts["damage_by_zone"][zone]+=p["amount"]
            counts["armor_reduction_by_zone"][zone]+=p.get("zone_armor_mitigated_damage",0)
        if kind=="TRAUMA_CHANGED":counts["trauma_added_by_zone"][zone]+=p["trauma_added"]
        if kind in {"INJURY_APPLIED","INJURY_WORSENED"}:
            cid=p["target_id"];severity=p["severity"];key=(cid,zone)
            counts[severity.lower()+"_injuries"][zone]+=1
            if kind=="INJURY_APPLIED":counts["injured_zones"][zone]+=1
            if first is None:first=e["tick"]
            if severity=="MODERATE" and key in timing:minor_to_moderate.append(e["tick"]-timing[key])
            if severity=="SEVERE" and key in timing:moderate_to_severe.append(e["tick"]-timing[key])
            timing[key]=e["tick"]
            injuries.setdefault(cid,{})[zone]=severity
        if kind=="DEATH":deaths[e["actor_combatant_id"]]=dict(injuries.get(e["actor_combatant_id"],{}))
    winner=data["winner_team"]
    return dict(name=name,mode="1v1" if len(data["initial_state"]["participants"])==2 else "5v5",
        ticks=data["total_ticks"],end_reason=data["end_reason"],**counts,
        injuries_per_battle=sum(counts["injured_zones"].values()),
        injury_upgrades_per_battle=sum(counts["moderate_injuries"].values())+sum(counts["severe_injuries"].values()),
        time_to_first_injury=first,time_minor_to_moderate=minor_to_moderate,time_moderate_to_severe=moderate_to_severe,
        winner_injury_count=sum(len(s["injuries"]) for s in data["final_combatant_states"] if s["team_id"]==winner),
        loser_injury_count=sum(len(s["injuries"]) for s in data["final_combatant_states"] if s["team_id"]!=winner),injury_state_at_death=deaths)


def summarize(rows):
    def stats(values):
        return dict(count=len(values),mean=sum(values)/len(values) if values else None,max=max(values) if values else None)
    result={}
    for mode in ("1v1","5v5"):
        group=[r for r in rows if r["mode"]==mode]
        totals={key:dict(sum((Counter(r[key]) for r in group),Counter())) for key in
                ("damaging_contacts","injured_zones","minor_injuries","moderate_injuries","severe_injuries","damage_by_zone","trauma_added_by_zone","armor_reduction_by_zone")}
        result[mode]=dict(battles=len(group),end_reasons=dict(Counter(r["end_reason"] for r in group)),**totals,
            severity_per_1000_zone_contacts={z:{s:1000*totals[s+"_injuries"].get(z,0)/max(1,totals["damaging_contacts"].get(z,0)) for s in ("minor","moderate","severe")} for z in ZONES},
            injuries_per_battle=stats([r["injuries_per_battle"] for r in group]),
            injury_upgrades_per_battle=stats([r["injury_upgrades_per_battle"] for r in group]),
            severe_injuries_per_1000_contacts=1000*sum(totals["severe_injuries"].values())/max(1,sum(totals["damaging_contacts"].values())),
            time_to_first_injury=stats([r["time_to_first_injury"] for r in group if r["time_to_first_injury"] is not None]),
            time_minor_to_moderate=stats([t for r in group for t in r["time_minor_to_moderate"]]),
            time_moderate_to_severe=stats([t for r in group for t in r["time_moderate_to_severe"]]),
            battle_duration_with_injury=stats([r["ticks"] for r in group if r["injuries_per_battle"]]),
            battle_duration_without_injury=stats([r["ticks"] for r in group if not r["injuries_per_battle"]]),
            winner_injury_count=stats([r["winner_injury_count"] for r in group]),loser_injury_count=stats([r["loser_injury_count"] for r in group]))
    return result


def main():
    if OUT.exists() and any(OUT.iterdir()):raise RuntimeError("Frozen baseline already exists")
    OUT.mkdir(exist_ok=True)
    sources=list((ROOT/"Server/app/services/combat_v2").glob("*.py"))
    hashes={str(p.relative_to(ROOT)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources}
    (OUT/"runtime-hashes.json").write_text(json.dumps(hashes,indent=2))
    plan=list(cases())
    (OUT/"plan.json").write_text(json.dumps([dict(name=n,initial_state=s.model_dump(mode="json")) for n,s in plan]))
    rows=[]
    for name,state in plan:
        result=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
        data=result.model_dump(mode="json",exclude={"decision_trace"})
        data.update(initial_state=state.model_dump(mode="json"),decision_trace=result.decision_trace.to_dict())
        (OUT/(name+".json")).write_text(json.dumps(data))
        rows.append(analyze(data,name))
        (OUT/"matrix.json").write_text(json.dumps(rows,indent=2))
        print(name,result.end_reason,result.total_ticks,rows[-1]["severe_injuries"],flush=True)
    assert all(hashlib.sha256((ROOT/p).read_bytes()).hexdigest()==h for p,h in hashes.items())
    (OUT/"summary.json").write_text(json.dumps(summarize(rows),indent=2))
    (OUT/"replay-hashes.json").write_text(json.dumps({p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in OUT.glob("case-*.json")},indent=2))


if __name__=="__main__":main()
