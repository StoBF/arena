"""Deterministic unscripted chain coverage and per-tick bounds."""
import json
from collections import Counter
from pathlib import Path
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2 import chain_config as C
from scripts.audit_defense_matrix import fixture

OUT=Path(__file__).resolve().parents[2]/"artifacts"/"chain-validation"
class CheckedKernel(CombatV2SimulationKernel):
    def _process_tick(self,c):
        before=len(c.events)
        old={cid:a.attack_recovery_until_tick for cid,a in c.combatants_by_id.items()}
        super()._process_tick(c)
        for a in c.combatants_by_id.values():
            assert 0<=a.chain_depth<=C.MAX_CHAIN_DEPTH
            assert not a.chain_window_until_tick or a.chain_window_until_tick<=a.chain_window_opened_tick+C.CHAIN_WINDOW_TICKS
            assert not (a.chain_depth>=C.MAX_CHAIN_DEPTH and a.chain_window_until_tick)
        for e in c.events[before:]:
            if e.event_type.value=="ATTACK_START" and e.payload.get("attack_type")=="basic" and c.current_tick<old[e.actor_combatant_id]:
                assert e.payload.get("authorized_chain_transition") and e.payload["chain_depth"]==2

def analyze(data):
    counts=Counter();transitions=Counter();coverage={};active={};followup_end={};samples={}
    events=data["events"];rows=data["decision_trace"]["rows"]
    starts={e["seq"]:e for e in events if e["event_type"] in {"ATTACK_START","BASIC_ATTACK_START"}}
    for e in events:
        p=e["payload"];kind=e["event_type"];actor=e["actor_combatant_id"]
        if kind=="ATTACK_START":active[actor]=p
        if kind=="ATTACK_START" and p.get("authorized_chain_transition"):
            counts["chain_attempts"]+=1
            prior=starts.get(p["chain_from_attack_seq"],{}).get("payload",{})
            transition=prior.get("attack_variant","unknown")+"_"+p["attack_variant"]
            transitions[transition]+=1;coverage.setdefault(transition,e["tick"])
        if kind=="ATTACK" and p.get("chain_depth")==2:
            counts["chain_completions"]+=1;counts["followup_"+p["outcome"]]+=1
            coverage.setdefault("followup_"+p["outcome"],e["tick"])
            if p["outcome"] in {"dodge","perfect_block"}: counts["chains_cancelled_by_"+p["outcome"]]+=1
            followup_end[actor]=(e["tick"],p["outcome"],p["recovery_until_tick"])
        if kind=="DAMAGE" and p.get("chain_depth")==2:counts["damage_from_chain_followups"]+=p.get("amount",0)
        if kind=="ATTACK_CANCELLED" and p.get("reason")=="parried" and active.get(actor,{}).get("chain_depth")==2:
            counts["chains_cancelled_by_parry"]+=1;coverage.setdefault("followup_parried",e["tick"]);samples.setdefault("parried",e)
            followup_end[actor]=(e["tick"],"parried",p["recovery_until_tick"])
        if kind=="GUARD_BREAK" and active.get(actor,{}).get("chain_depth")==2:coverage.setdefault("chain_guard_break",e["tick"])
        if kind=="KNOCKDOWN" and active.get(actor,{}).get("chain_depth")==2:counts["chains_cancelled_by_knockdown"]+=1
    seen=set()
    for row in rows:
        p=row.get("raw_payload") or {};reason=row.get("reason")
        if reason=="chain_decision":
            counts["chain_opportunities"]+=int(p["chain_window_available"])
            if p["chain_selected_variant"]:
                counts["chain_after_"+p["chain_previous_outcome"]]+=1
                start=next((e for e in events if e["event_type"]=="ATTACK_START" and e["actor_combatant_id"]==row["actor"] and e["tick"]==row["tick"] and e["payload"].get("chain_depth")==2),None)
                if start and any(e["event_type"]=="ATTACK" and e["actor_combatant_id"]==row["actor"] and e["tick"]==start["payload"]["active_tick"] and e["payload"].get("outcome")=="hit" for e in events):samples.setdefault("success",row)
            else:
                counts["chain_stops"]+=1
                if p["chain_rejected_reason"]=="tactical_preference":coverage.setdefault("declined",row["tick"]);samples.setdefault("declined",row)
                if p["chain_rejected_reason"]=="low_stamina":counts["chains_cancelled_low_stamina"]+=1;coverage.setdefault("low_stamina",row["tick"])
        if reason=="chain_outcome":
            if p.get("chain_previous_outcome")=="parried" and p.get("chain_depth")==2:
                samples["parried"]=row
        if reason=="recovery_response" and p.get("punish_window_available"):
            # Match authoritative finished follow-up at this recovery deadline, not a later attack.
            target=row.get("target")
            ended=next((e for e in events if e["actor_combatant_id"]==target and e["tick"]<=row["tick"] and ((e["event_type"]=="ATTACK" and e["payload"].get("chain_depth")==2) or (e["event_type"]=="ATTACK_CANCELLED" and e["payload"].get("reason")=="parried")) and e["payload"].get("recovery_until_tick")==p["target_recovery_until_tick"]),None)
            if ended:
                key=(row["actor"],target,p["target_recovery_until_tick"])
                if key not in seen:counts["punish_opportunities_after_chain_end"]+=1;seen.add(key)
                if p.get("chosen_action")=="punish_attack" and p.get("target_attack_outcome") in {"miss","dodge","parried","block","perfect_block"}:
                    coverage.setdefault("chain_end_punish",row["tick"]);samples.setdefault("punish",row)
    counts["chain_windows_opened"]=sum(row.get("reason")=="chain_outcome" and (row.get("raw_payload") or {}).get("chain_window_until_tick",0)>row["tick"] for row in rows)
    counts["chain_decision_stops"]=counts["chain_stops"]
    counts["chain_stops"]=counts["chain_windows_opened"]-counts["chain_attempts"]
    coverage={k:t for k,t in coverage.items() if any(e["event_type"]=="ATTACK" and e["tick"]>t for e in events)}
    return dict(counts=dict(counts),transitions=dict(transitions),coverage=coverage),samples

def main():
    OUT.mkdir(exist_ok=True);metrics=[];covered=set();written=set()
    for number in range(12):
        case=("fast_vs_fast","high_agility_defender","counter_defender","mixed_5v5")[number%4]
        state=fixture(case,f"chain-demo-{number:03}")
        if case!="mixed_5v5":
            state=state.model_copy(update={"participants":[a.model_copy(update={"max_hp":650,"starting_hp":650,"attack_power":18,"agility_base":45,"vision_base":30,"stamina_base":120,"starting_stamina":120,"basic_attack_interval_ticks":8}) for a in state.participants]})
        first=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
        second=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
        assert first.model_dump(mode="json",exclude={"decision_trace"})==second.model_dump(mode="json",exclude={"decision_trace"})
        assert first.decision_trace.to_dict()==second.decision_trace.to_dict()
        data=first.model_dump(mode="json",exclude={"decision_trace"});data.update(initial_state=state.model_dump(mode="json"),decision_trace=first.decision_trace.to_dict())
        name=f"{case}-{number:02}"
        metric,samples=analyze(data);metric.update(replay=name,deterministic=True,ticks=first.total_ticks,end_reason=first.end_reason)
        (OUT/(name+"-replay.json")).write_text(json.dumps(data))
        metrics.append(metric);covered.update(metric["coverage"])
        (OUT/"metrics.json").write_text(json.dumps(metrics,indent=2))
        for key,value in samples.items():
            if key not in written:(OUT/("sample-"+key+".json")).write_text(json.dumps(dict(replay=name,**value),indent=2));written.add(key)
        print(name,json.dumps(metric),flush=True)
        if number>=11 and {"jab_cross","jab_hook","declined","low_stamina","followup_dodge","followup_block","followup_perfect_block","followup_parried","chain_guard_break","chain_end_punish"}<=covered:break
    print("COVERAGE",sorted(covered),flush=True)

if __name__=="__main__":main()
