"""Add trace cohorts/rates to the frozen pre-chain sample without resimulation."""
import bisect
import json
from collections import Counter,defaultdict
from scripts.audit_defense_ecosystem import OUT

def main():
    summary=json.loads((OUT/"summary.json").read_text())
    groups=defaultdict(lambda:defaultdict(Counter))
    for name,values in summary["groups"].items():
        for value,counts in values.items():groups[name][value].update(counts)
    # Idempotent: these fields come solely from traces below.
    for values in groups.values():
        for counts in values.values():
            for key in ("parry_opportunities","punish_opportunities","punish_attempts","punish_hits"):counts[key]=0
    posture_breaks=0
    for path in sorted(OUT.glob("roles-*.json")):
        data=json.loads(path.read_text());actors={a["combatant_id"]:a for a in data["initial_state"]["participants"]}
        stamina={cid:[(-1,float(a["starting_stamina"]))] for cid,a in actors.items()}
        for e in data["events"]:
            if e["event_type"] in {"STAMINA_SPENT","STAMINA_RESTORED"}:stamina[e["actor_combatant_id"]].append((e["tick"],float(e["payload"]["after"])))
            if e["event_type"]=="GUARD_BREAK" and e["payload"].get("reason")=="posture_depleted":posture_breaks+=1
        seen=set()
        for row in data["decision_trace"]["rows"]:
            p=row.get("raw_payload") or {};reason=row.get("reason");keys=[]
            if reason=="parry_decision" and p.get("parry_available"):
                token=("parry",row["actor"],p["attack_seq"])
                if token not in seen:keys.append("parry_opportunities");seen.add(token)
                sid,tid=row.get("target"),row["actor"];variant=p["observed_attack_variant"]
            elif reason in {"recovery_response","punish_resolved"}:
                sid,tid=row["actor"],row.get("target");variant=p.get("attack_variant","unknown")
                if reason=="recovery_response":
                    token=("punish",sid,tid,p["target_recovery_until_tick"])
                    if p.get("punish_window_available") and token not in seen:keys.append("punish_opportunities");seen.add(token)
                    if p.get("chosen_action")=="punish_attack":keys.append("punish_attempts")
                elif p.get("punish_success"):keys.append("punish_hits")
            else:continue
            if not keys or sid not in actors or tid not in actors:continue
            target=actors[tid];history=stamina[tid];index=bisect.bisect_right([x[0] for x in history],row["tick"])-1;ratio=history[index][1]/max(1,target["stamina_base"])
            dims=dict(variant=variant,attacker_archetype=actors[sid]["primary_role"],defender_archetype=target["primary_role"],agility_band=str(target["agility_base"]),stamina_band="low" if ratio<.35 else "mid" if ratio<.65 else "high")
            for name,value in dims.items():
                for key in keys:groups[name][value][key]+=1
    summary["groups"]={name:dict(values) for name,values in groups.items()}
    summary["rates_by"]={}
    outcome_keys=("ordinary_hits","misses","dodges","normal_blocks","perfect_blocks","parry_successes")
    for name,values in groups.items():
        summary["rates_by"][name]={}
        for value,counts in values.items():
            denominator=sum(counts[k] for k in outcome_keys)
            summary["rates_by"][name][value]=dict(resolved_melee_attacks=denominator,**{k:counts[k]/denominator if denominator else None for k in outcome_keys})
    summary["average_posture_breaks_per_battle"]=posture_breaks/summary["battles"]
    summary["definitions"]={"sample":"All 54 predeclared role-pair x agility/stamina-profile x seed cells; no behavior-based selection; all elimination.","resolved_melee_attacks":"Ordinary basic ATTACK resolutions plus successful parry intercepts; counters reported separately.","bands":"Defender agility and defender stamina ratio at end of resolution tick; low < .35, mid < .65, high otherwise. Agility/stamina capacity vary together in three profiles, not an independent causal experiment.","conditional_rates":"Parry attempts and outcomes can cross stamina bands; per-band outcome rates use resolved attacks, not attempts. Overall parry success is successes/attempts.","defensive_action_rate":"Dodge + block + perfect block + parry divided by resolved melee attacks.","consecutive_defensive_resolutions":"Maximum consecutive defensive basic/parry resolutions in event order; misses reset the streak.","opportunities":"Unique actor/incoming attack for parry; actor/target/recovery deadline for punish."}
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2))
    print("Enriched",summary["resolved_melee_attacks"],"resolutions; posture breaks",posture_breaks)

if __name__=="__main__":main()
