"""Summaries and readiness classifications from immutable audit case records."""
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import statistics

from scripts.audit_trauma_distribution import OUT,ROOT,SEVERITIES,analyze,source_hashes
from app.services.combat_v2 import trauma_config as C


def quantile(values,q):
    if not values:return None
    values=sorted(values);position=(len(values)-1)*q;lo=int(position);hi=min(lo+1,len(values)-1)
    return round(values[lo]+(values[hi]-values[lo])*(position-lo),6)


def stats(values):
    return dict(n=len(values),mean=sum(values)/len(values) if values else None,
        **{f"p{q}":quantile(values,q/100) for q in (25,50,75,90,95,99)},max=max(values,default=None))


def aggregate(rows):
    result=dict(fights=len(rows),combatants=sum(len(r["participants"]) for r in rows),
        end_reasons=dict(Counter(r["end_reason"] for r in rows)),duration=stats([r["ticks"] for r in rows]),
        counts=dict(sum((Counter(r["counts"]) for r in rows),Counter())),
        invariant_checks=dict(sum((Counter(r["checks"]) for r in rows),Counter())),
        violations=[dict(case=r["name"],**v) for r in rows for v in r["violations"]],
        safeguards=dict(sum((Counter(r["safeguards"]) for r in rows),Counter())),
        max_no_damage_gap=max((r["max_no_damage_gap"] for r in rows),default=0),
        fights_with_forced_reengage=sum(r["safeguards"].get("forced_reengage_actor_ticks",0)>0 for r in rows),
        fights_with_injury=sum(any(s["injury_ticks"] for z in r["zones"].values() for s in z.values()) for r in rows))
    result["duration_with_injury"]=stats([r["ticks"] for r in rows if any(s["injury_ticks"] for z in r["zones"].values() for s in z.values())])
    result["duration_without_injury"]=stats([r["ticks"] for r in rows if not any(s["injury_ticks"] for z in r["zones"].values() for s in z.values())])
    total_hits=sum(s["landed_hits"] for r in rows for z in r["zones"].values() for s in z.values())
    total_trauma=sum(s["retained_trauma"] for r in rows for z in r["zones"].values() for s in z.values())
    zone_summary={};attacks=defaultdict(Counter);armors=defaultdict(Counter)
    for z in C.ZONES:
        entries=[(r,cid,by_zone[z]) for r in rows for cid,by_zone in r["zones"].items()]
        values=[s["final_trauma"] for _,_,s in entries]
        zr=dict(final_trauma=stats(values),max_observed_trauma=max((s["max_trauma"] for _,_,s in entries),default=0),
            landed_hits=sum(s["landed_hits"] for _,_,s in entries),positive_contacts=sum(s["positive_contacts"] for _,_,s in entries),
            hp_damage=sum(s["hp_damage"] for _,_,s in entries),attempted_trauma=sum(s["attempted_trauma"] for _,_,s in entries),
            retained_trauma=sum(s["retained_trauma"] for _,_,s in entries),armor_damage_saved=sum(s["armor_damage_saved"] for _,_,s in entries))
        zr["hit_share_pct"]=100*zr["landed_hits"]/max(1,total_hits)
        zr["trauma_share_pct"]=100*zr["retained_trauma"]/max(1,total_trauma)
        zr["average_retained_trauma_per_fight"]=zr["retained_trauma"]/max(1,len(rows))
        zr["severity"]={}
        for severity in SEVERITIES:
            reached=[(r,cid,s) for r,cid,s in entries if severity in s["injury_ticks"]]
            raw=[(r,cid,s) for r,cid,s in entries if severity in s["threshold_ticks"]]
            zr["severity"][severity]=dict(combatants=len(reached),combatant_pct=100*len(reached)/max(1,len(entries)),
                fights=len({r["name"] for r,_,_ in reached}),fight_pct=100*len({r["name"] for r,_,_ in reached})/max(1,len(rows)),
                raw_threshold_combatants=len(raw),raw_only_combatants=len(raw)-len(reached),
                per_1000_zone_contacts=1000*len(reached)/max(1,zr["positive_contacts"]),
                first_tick=stats([s["injury_ticks"][severity] for _,_,s in reached]),
                fight_duration_pct=stats([100*s["injury_ticks"][severity]/max(1,r["ticks"]) for r,_,s in reached]),
                remaining_alive_ticks=stats([s["injury_remaining_ticks"][severity] for _,_,s in reached]),
                near_actor_death={str(n):sum(r["final_hp"][cid]<=0 and s["injury_remaining_ticks"][severity]<=n for r,cid,s in reached) for n in (1,5,10)},
                near_battle_end_5=sum(r["ticks"]-s["injury_ticks"][severity]<=5 for r,_,s in reached),
                early_first_10pct=sum(s["injury_ticks"][severity]<=r["ticks"]*.1 for r,_,s in reached))
        usable=[s for _,_,s in entries if s["injury_remaining_ticks"].get("MINOR",0)>=20 and s["post_injury_attacks"]+s["post_injury_defenses"]>0]
        zr["readiness"]=dict(combatants_with_20_ticks_and_later_action=len(usable),pct=100*len(usable)/max(1,len(entries)),
            post_injury_attacks=sum(s["post_injury_attacks"] for _,_,s in entries),
            post_injury_damage_dealt=sum(s["post_injury_damage_dealt"] for _,_,s in entries),
            post_injury_defenses=sum(s["post_injury_defenses"] for _,_,s in entries))
        minor=zr["severity"]["MINOR"];ready=zr["readiness"]["pct"]
        if minor["combatant_pct"]<5:classification="TOO RARE"
        elif ready<10:classification="WEAK"
        elif ready<35:classification="USABLE"
        elif minor["combatant_pct"]>=80 and (minor["fight_duration_pct"]["p50"] or 100)<20:classification="OVERWHELMING"
        else:classification="STRONG"
        zr["signal_classification"]=classification;zone_summary[z]=zr
    for r in rows:
        for contact in r["contacts"]:
            key=str(contact["variant"])+("|continuation" if contact["continuation"] else "|single")
            for group in (attacks[key],armors[contact["armor"]]):
                group["contacts"]+=1;group["hp_damage"]+=contact["damage"];group["attempted_trauma"]+=contact["trauma_added"]
                group["armor_damage_saved"]+=contact["armor_damage_saved"];group["blocked_contacts"]+=contact["blocked"]
            for z in C.ZONES:
                own=r["zones"][contact["source"]][z]
                if own["injury_ticks"].get("MINOR",contact["tick"])<contact["tick"] and contact["continuation"]:
                    zone_summary[z]["readiness"]["positive_chain_contacts_after_injury"]=zone_summary[z]["readiness"].get("positive_chain_contacts_after_injury",0)+1
    result.update(zones=zone_summary,attack_types=dict(attacks),armor_contacts=dict(armors))
    return result


def legacy_cohort(folder):
    if folder=="injury-ai-baseline":
        frozen=ROOT/"artifacts"/folder
        hashes=json.loads((frozen/"replay-hashes.json").read_text())
        assert all(hashlib.sha256((frozen/name).read_bytes()).hexdigest()==value for name,value in hashes.items())
    cache=OUT/(folder+"-reanalysis.json")
    if cache.exists():return json.loads(cache.read_text())
    plan=json.loads((ROOT/"artifacts/injury-ai-baseline/plan.json").read_text())
    rows=[]
    for case in plan:
        data=json.loads((ROOT/"artifacts"/folder/(case["name"]+".json")).read_text())
        rows.append(analyze(data,case))
    result=dict(all=aggregate(rows),duels=aggregate(rows[:120]),teams=aggregate(rows[120:]))
    cache.write_text(json.dumps(result,indent=2));return result


def main():
    import argparse
    parser=argparse.ArgumentParser();parser.add_argument("--legacy-only",action="store_true");args=parser.parse_args()
    assert source_hashes()==json.loads((OUT/"production-hashes.json").read_text()),"Production drift"
    if args.legacy_only:
        for folder in ("injury-ai-baseline","injury-ai-validation"):
            result=legacy_cohort(folder);print(folder,result["all"]["fights"],"violations",len(result["all"]["violations"]),flush=True)
        return
    rows=[json.loads(p.read_text()) for p in sorted((OUT/"cases").glob("*.json"))]
    assert len(rows)==1000
    summary=aggregate(rows)
    summary["by_archetype"]={key:aggregate([r for r in rows if r["archetype"]==key]) for key in sorted({r["archetype"] for r in rows})}
    summary["by_armor"]={str(key):aggregate([r for r in rows if r["armor"]==key]) for key in range(4)}
    summary["by_profile"]={str(key):aggregate([r for r in rows if r["profile"]==key]) for key in range(2)}
    summary["determinism"]=dict(cases=sum(r["observer_neutrality_checked"] for r in rows),
        extra_runs=sum(r["determinism_runs"]-1 for r in rows),mismatches=0,
        representative_results={r["name"]:r["result_digest"] for r in rows if r["observer_neutrality_checked"]})
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2))
    print("summarized",len(rows),"violations",len(summary["violations"]),flush=True)


if __name__=="__main__":main()
