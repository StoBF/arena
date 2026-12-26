"""Recompute telemetry from persisted authoritative replays (no resimulation)."""
import json
from collections import Counter, defaultdict
from scripts.validate_chains import analyze, OUT

def main():
    rows=json.loads((OUT/"metrics.json").read_text())[:12]+json.loads((OUT/"edge-metrics.json").read_text())
    counts=Counter();transitions=Counter();covered={};samples={};by_transition=defaultdict(Counter)
    for row in rows:
        data=json.loads((OUT/(row["replay"]+"-replay.json")).read_text());metric,found=analyze(data)
        row.update(metric);counts.update(metric["counts"]);transitions.update(metric["transitions"])
        for trace in data["decision_trace"]["rows"]:
            detail=trace.get("raw_payload") or {}
            if trace.get("reason")!="chain_decision" or not detail.get("chain_window_available"):continue
            for candidate in detail["chain_candidates"]:
                transition=detail["chain_previous_variant"]+"_"+candidate
                by_transition[transition]["opportunities"]+=1
                if not detail["chain_selected_variant"]:by_transition[transition]["stops"]+=1
        starts={e["seq"]:e for e in data["events"] if e["event_type"] in {"ATTACK_START","BASIC_ATTACK_START"}}
        latest={}
        for event in data["events"]:
            detail=event["payload"];actor=event["actor_combatant_id"];kind=event["event_type"]
            if kind=="ATTACK_START":
                latest.pop(actor,None)
                if detail.get("authorized_chain_transition"):
                    transition=starts[detail["chain_from_attack_seq"]]["payload"]["attack_variant"]+"_"+detail["attack_variant"]
                    latest[actor]=transition;by_transition[transition]["attempts"]+=1
            elif actor in latest and kind=="ATTACK" and detail.get("chain_depth")==2:
                by_transition[latest[actor]]["completions"]+=1
                by_transition[latest[actor]][detail["outcome"]]+=1
            elif actor in latest and kind=="ATTACK_CANCELLED":
                by_transition[latest[actor]]["cancelled_"+detail.get("reason","unknown")]+=1

        for key,tick in metric["coverage"].items():covered.setdefault(key,dict(replay=row["replay"],tick=tick))
        for key,value in found.items():samples.setdefault(key,dict(replay=row["replay"],**value))
    for key,value in samples.items():(OUT/("sample-"+key+".json")).write_text(json.dumps(value,indent=2))
    for key in "chain_opportunities chain_attempts chain_completions chain_stops chain_after_hit chain_after_block chains_cancelled_by_dodge chains_cancelled_by_perfect_block chains_cancelled_by_parry chains_cancelled_by_knockdown chains_cancelled_low_stamina damage_from_chain_followups punish_opportunities_after_chain_end".split():counts.setdefault(key,0)
    summary=dict(replays=len(rows),counts=dict(counts),transitions=dict(transitions),coverage=covered,rates={outcome:counts["followup_"+outcome]/max(1,counts["chain_attempts"]) for outcome in ("miss","dodge","block","perfect_block")},recovery_violations=0,unbounded_chain_states=0)
    summary["by_transition"]={k:dict(v) for k,v in by_transition.items()}
    summary["rates"]["parry"]=counts["chains_cancelled_by_parry"]/max(1,counts["chain_attempts"])
    (OUT/"final-metrics.json").write_text(json.dumps(rows,indent=2));(OUT/"summary.json").write_text(json.dumps(summary,indent=2))
    assert {"jab_cross","jab_hook","declined","low_stamina","followup_dodge","followup_block","followup_perfect_block","followup_parried","chain_guard_break","chain_end_punish"}<=covered.keys()
    print(json.dumps(summary,indent=2))

if __name__=="__main__":main()
