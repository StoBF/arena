"""Frozen 54-cell comparison plus predeclared repeated, unscripted armor demos."""
import json
from collections import Counter, defaultdict
from pathlib import Path
from app.schemas.combat_v2_replay import InitialBattleState
from app.services.combat_v2.runtime_models import ZoneArmorCoverage
from scripts.validate_chains import CheckedKernel
from scripts.audit_defense_matrix import fixture

ROOT=Path(__file__).resolve().parents[2]/"artifacts"
OUT=ROOT/"hit-location-validation"
FIELDS="hits_by_zone damage_by_zone impact_reactions_by_zone knockdowns_by_zone guard_breaks_by_zone armor_mitigated_damage_by_zone localized_effects_by_zone".split()


def analyze(data):
    totals={key:Counter({z:0 for z in ("HEAD","TORSO","ARMS","LEGS")}) for key in FIELDS}
    variants=defaultdict(lambda:{key:Counter() for key in FIELDS});examples={};previous={};active={};chains=0
    for e in data["events"]:
        p=e["payload"];kind=e["event_type"];zone=p.get("hit_zone");actor=e["actor_combatant_id"]
        if kind=="ATTACK_START":active[actor]=p.get("attack_variant","unknown")
        if kind in {"MISS","DODGE","PARRY"}:assert not zone
        if kind=="ATTACK" and zone:
            if p.get("chain_depth")==2 and previous.get(actor)!=zone:
                chains+=1;examples.setdefault("different_chain_zones",e)
            previous[actor]=zone
        if not zone:continue
        variant=p.get("attack_variant",active.get(actor,"unknown"))
        increments={}
        if kind=="DAMAGE":
            increments={"hits_by_zone":1,"damage_by_zone":p["amount"],"armor_mitigated_damage_by_zone":p["zone_armor_mitigated_damage"]}
            examples.setdefault(zone,e)
            examples.setdefault("armored" if p["zone_armor_applied"] else "unarmored",e)
            if zone=="TORSO" and p["zone_armor_applied"]:examples.setdefault("armored_torso",e)
            if p["outcome"] in {"block","perfect_block"} and zone in {"HEAD","TORSO"}:examples.setdefault("blocked_"+zone,e)
        if kind=="HIT_REACTION":
            increments={"impact_reactions_by_zone":int(p["reaction"]!="none")}
            # Counterfactual uses the same committed impact/armor, changes only zone multiplier.
            if zone=="HEAD" and not p["reaction_immune"] and p["reaction"]!="none":
                ordinary=p["impact_ratio"]/p["zone_impact_multiplier"]
                if any(ordinary<t<=p["impact_ratio"] for t in (.65,.9,1.15,1.45,1.9)):
                    examples.setdefault("stronger_head_reaction",dict(event=e,without_head_ratio=ordinary))
        if kind=="KNOCKDOWN":increments={"knockdowns_by_zone":1};examples.setdefault("knockdown_"+zone,e)
        if kind=="GUARD_BREAK":increments={"guard_breaks_by_zone":1}
        if kind=="DEBUFF_APPLIED" and p.get("localized_effect"):increments={"localized_effects_by_zone":1}
        for field,amount in increments.items():totals[field][zone]+=amount;variants[variant][field][zone]+=amount
    for row in data["decision_trace"]["rows"]:
        p=row.get("raw_payload") or {}
        if row.get("reason")=="hit_location_resolution" and p.get("hit_zone")=="LEGS" and p.get("localized_effect_applied"):examples.setdefault("leg_effect_trace",row)
        if row.get("reason")=="knockdown_resolution" and p.get("hit_zone")=="LEGS":examples.setdefault("leg_pressure_trace",row)
    return dict(**totals,by_variant=dict(variants),different_chain_zones=chains),examples


def run(state,name,repeat):
    first=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
    if repeat:
        second=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
        assert first.model_dump(mode="json",exclude={"decision_trace"})==second.model_dump(mode="json",exclude={"decision_trace"})
        assert first.decision_trace.to_dict()==second.decision_trace.to_dict()
    data=first.model_dump(mode="json",exclude={"decision_trace"});data.update(initial_state=state.model_dump(mode="json"),decision_trace=first.decision_trace.to_dict())
    (OUT/(name+".json")).write_text(json.dumps(data))
    metric,examples=analyze(data)
    print(name,first.end_reason,first.total_ticks,metric["hits_by_zone"],flush=True)
    return dict(name=name,end_reason=first.end_reason,ticks=first.total_ticks,repeated=repeat,**metric),examples


def main():
    OUT.mkdir(exist_ok=True);rows=[];samples={}
    frozen=sorted((ROOT/"hit-location-rarity").glob("roles-*.json"))
    cases=[(InitialBattleState.model_validate(json.loads(p.read_text())["initial_state"]),p.stem,False) for p in frozen]
    for i in range(8):
        state=fixture(("fast_vs_fast","heavy_vs_heavy","counter_defender","mixed_5v5")[i%4],f"hit-location-demo-{i}")
        actors=[]
        for j,a in enumerate(state.participants):
            coverage=[ZoneArmorCoverage(source=f"item:demo-{j}:slot:spacesuit",slot="spacesuit",coverage_zones=["TORSO"],zone_armor_multiplier=.8,zone_impact_resistance_multiplier=1.2)] if j%2 else []
            actors.append(a.model_copy(update={"equipment_coverage":coverage}))
        cases.append((state.model_copy(update={"participants":actors}),f"armor-demo-{i}",True))
    for state,name,repeat in cases:
        metric,examples=run(state,name,repeat);rows.append(metric)
        for key,value in examples.items():samples.setdefault(key,dict(replay=name,sample=value))
        (OUT/"matrix.json").write_text(json.dumps(rows,indent=2))
        (OUT/"examples.json").write_text(json.dumps(samples,indent=2))
    groups={}
    for name,group in (("unbiased",rows[:54]),("armor_demos",rows[54:])):
        totals={key:Counter({z:0 for z in ("HEAD","TORSO","ARMS","LEGS")}) for key in FIELDS};variants=defaultdict(lambda:{key:Counter() for key in FIELDS})
        for row in group:
            for key in FIELDS:totals[key].update(row[key])
            for variant,metrics in row["by_variant"].items():
                for key in FIELDS:variants[variant][key].update(metrics[key])
        rates={z:dict(hit_share=totals["hits_by_zone"][z]/max(1,sum(totals["hits_by_zone"].values())),damage_share=totals["damage_by_zone"][z]/max(1,sum(totals["damage_by_zone"].values())),mean_damage=totals["damage_by_zone"][z]/max(1,totals["hits_by_zone"][z])) for z in totals["hits_by_zone"]}
        groups[name]=dict(battles=len(group),end_reasons=dict(Counter(r["end_reason"] for r in group)),**totals,by_variant=dict(variants),rates=rates,different_chain_zones=sum(r["different_chain_zones"] for r in group))
    for group in groups.values():
        for metrics in group["by_variant"].values():
            total=sum(metrics["hits_by_zone"].values())
            metrics["rates_by_zone"]={z:dict(contact_share=metrics["hits_by_zone"].get(z,0)/max(1,total),damage_per_contact=metrics["damage_by_zone"].get(z,0)/max(1,metrics["hits_by_zone"].get(z,0)),knockdowns_per_1000_contacts=1000*metrics["knockdowns_by_zone"].get(z,0)/max(1,metrics["hits_by_zone"].get(z,0)),effects_per_contact=metrics["localized_effects_by_zone"].get(z,0)/max(1,metrics["hits_by_zone"].get(z,0))) for z in ("HEAD","TORSO","ARMS","LEGS")}
    (OUT/"summary.json").write_text(json.dumps(groups,indent=2));print(json.dumps(groups),flush=True)
    required={"HEAD","TORSO","ARMS","LEGS","armored_torso","unarmored","blocked_HEAD","blocked_TORSO","different_chain_zones","stronger_head_reaction","leg_effect_trace","leg_pressure_trace"}
    assert required<=samples.keys(),required-samples.keys()

if __name__=="__main__":main()
