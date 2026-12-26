"""Replay the frozen plan and measure same-state tactical comparisons."""
import json
from collections import Counter, defaultdict
from pathlib import Path
from app.schemas.combat_v2_replay import InitialBattleState
from scripts.validate_chains import CheckedKernel
from scripts.audit_injury_ai_baseline import analyze, summarize

ROOT=Path(__file__).resolve().parents[2]/"artifacts"
OUT=ROOT/"injury-ai-validation"


def telemetry(data,name):
    counts=Counter(); groups=defaultdict(Counter); examples={}; first={}; severe={};death={};damage_ticks=defaultdict(list)
    defense_runs=Counter();max_defense=0;actions_after=Counter();damage_after=0
    for e in data["events"]:
        p=e["payload"];kind=e["event_type"];cid=e["actor_combatant_id"];tick=e["tick"]
        if kind in {"INJURY_APPLIED","INJURY_WORSENED"}:
            first.setdefault(p["target_id"],tick)
            if p["severity"]=="SEVERE":severe.setdefault(p["target_id"],tick)
        if kind=="DEATH":death[cid]=tick
        defender=p.get("target_id") if kind in {"BLOCK","PERFECT_BLOCK"} else cid
        if kind=="DAMAGE" and p.get("amount",0)>0:
            for involved in [cid]+e["target_ids"]:damage_ticks[involved].append(tick)
            if cid in first and tick>first[cid]:damage_after+=p["amount"]
            if cid in severe and tick>severe[cid]:
                counts["successful_attacks_after_severe_injury"]+=1
                examples.setdefault("severe_attack",dict(replay=name,event=e))
        if kind in {"BLOCK","PERFECT_BLOCK","PARRY"} and defender in severe and tick>severe[defender]:
            counts["successful_parries_after_severe_injury" if kind=="PARRY" else "successful_blocks_after_severe_injury"]+=1
            examples.setdefault("severe_defense",dict(replay=name,event=e))
        if cid in first and tick>=first[cid]:
            if kind in {"GUARD_ENTER","PARRY_START"}:
                defense_runs[cid]+=1;max_defense=max(max_defense,defense_runs[cid])
            elif kind in {"ATTACK_START","COUNTER_ATTACK_START","SKILL_CAST_START"}:defense_runs[cid]=0
        if cid in severe and tick>severe[cid] and kind in {"ATTACK_START","COUNTER_ATTACK_START","SKILL_CAST_START","GUARD_ENTER","PARRY_START","MOVE"}:actions_after[kind]+=1
    comparisons=[];disengage_runs=Counter();max_disengage=0;last_hold={};hold_intervals=[]
    for row in data["decision_trace"]["rows"]:
        p=row.get("raw_payload") or {}
        if not p.get("injury_aware_decision"):continue
        counts["injury_aware_decisions"]+=1
        category=p["injury_decision_category"];changed=p["injury_changed_decision"]
        assert changed==(p["injury_shadow_action"]!=p["injury_actual_action"])
        assert bool(p.get("injury_reason"))==changed
        if category=="movement":
            cid=row["actor"]
            # Count consecutive injury-caused retreat selections, not ordinary
            # baseline retreats merely occurring while an actor is injured.
            retreat=changed and p["injury_actual_action"] in {"disengage","retreat","kite","backpedal"}
            disengage_runs[cid]=disengage_runs[cid]+1 if retreat else 0
            max_disengage=max(max_disengage,disengage_runs[cid])
            if changed and p["injury_actual_action"]=="hold":
                if cid in last_hold:
                    interval=row["tick"]-last_hold[cid]
                    assert interval>=12, (name,cid,interval)
                    hold_intervals.append(interval)
                last_hold[cid]=row["tick"]
        counts["injury_changed_decisions"]+=changed
        for zone,severity in p["self_injuries"].items():
            if severity=="NONE":continue
            key=zone+":"+severity+":"+category
            groups[key]["aware"]+=1;groups[key]["changed"]+=changed
        if changed:
            comparisons.append(row)
            reason=p["injury_reason"]
            counts[reason]+=1
            own=p["self_injuries"];before=p["injury_shadow_action"];after=p["injury_actual_action"]
            if category=="parry" and before=="parry" and own["HEAD"]!="NONE":counts["head_parry_declines"]+=1
            if category=="guard":
                if after in {"guard","perfect_block_attempt"} and own["HEAD"]!="NONE":counts["head_guard_preferences"]+=1
                if after=="no_guard" and own["TORSO"]!="NONE":counts["torso_guard_conservation"]+=1
            if category=="variant" and after=="jab" and own["ARMS"]!="NONE":
                counts["arm_light_attack_preferences"]+=1
                if before=="heavy":counts["arm_heavy_declines"]+=1
            if category=="chain":
                if own["ARMS"]!="NONE":counts["arm_chain_declines"]+=1
                if own["TORSO"]!="NONE":counts["torso_chain_declines"]+=1
            if category=="punish" and after=="recover_stamina" and own["TORSO"]!="NONE":counts["torso_stamina_recovery_choices"]+=1
            if category=="movement":
                counts["leg_hold_choices"]+=1
                counts["leg_chase_declines" if before in {"approach","pressure"} else "leg_reposition_declines"]+=1
            examples.setdefault(reason,dict(replay=name,trace=row))
            if category=="guard" and p["injury_shadow_action"]=="parry":examples.setdefault("head_guard_instead_parry",dict(replay=name,trace=row))
            if category=="chain" and p["self_injuries"].get("ARMS")!="NONE":examples.setdefault("arms_chain_decline",dict(replay=name,trace=row))
            if category=="punish" and p["injury_actual_action"]=="recover_stamina":examples.setdefault("torso_recovery",dict(replay=name,trace=row))
            if category=="movement":examples.setdefault("legs_movement",dict(replay=name,trace=row))
            if category=="movement" and before in {"approach","pressure"}:examples.setdefault("legs_chase",dict(replay=name,trace=row))
    for state in data["final_combatant_states"]:
        if state["team_id"]==data["winner_team"] and state["combatant_id"] in first:
            examples.setdefault("injured_winner",dict(replay=name,state=state))
    gaps=[]
    for cid,tick in first.items():
        stamps=[tick]+[t for t in damage_ticks[cid] if t>tick]+[death.get(cid,data["total_ticks"])]
        gaps.extend(b-a for a,b in zip(stamps,stamps[1:]))
    return dict(counts=dict(counts),by_zone_severity_category=dict(groups),damage_after_injury=damage_after,
        survival_ticks_after_injury=[death.get(cid,data["total_ticks"])-tick for cid,tick in first.items()],
        actions_after_severe_injury=dict(actions_after),max_no_damage_gap_after_injury=max(gaps,default=0),
        max_consecutive_defensive_actions_after_injury=max_defense,longest_injury_driven_disengage_loop=max_disengage,
        minimum_injury_hold_interval_ticks=min(hold_intervals,default=None)),examples


def main():
    OUT.mkdir(exist_ok=True)
    plan=json.loads((ROOT/"injury-ai-baseline/plan.json").read_text())
    rows=[];tactics=[];examples={}
    for i,case in enumerate(plan):
        name=case["name"];state=InitialBattleState.model_validate(case["initial_state"])
        result=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
        if i in (0,12,24,36,48,60,72,84):
            again=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
            assert result.model_dump(mode="json",exclude={"decision_trace"})==again.model_dump(mode="json",exclude={"decision_trace"})
            assert result.decision_trace.to_dict()==again.decision_trace.to_dict()
        data=result.model_dump(mode="json",exclude={"decision_trace"})
        data.update(initial_state=state.model_dump(mode="json"),decision_trace=result.decision_trace.to_dict())
        (OUT/(name+".json")).write_text(json.dumps(data))
        rows.append(analyze(data,name));metrics,samples=telemetry(data,name);tactics.append(dict(name=name,**metrics))
        for key,value in samples.items():examples.setdefault(key,value)
        (OUT/"matrix.json").write_text(json.dumps(rows,indent=2))
        (OUT/"tactics.json").write_text(json.dumps(tactics,indent=2))
        (OUT/"examples.json").write_text(json.dumps(examples,indent=2))
        print(name,result.end_reason,metrics["counts"],flush=True)
    (OUT/"summary.json").write_text(json.dumps(summarize(rows),indent=2))
    assert all(r["end_reason"]=="elimination" for r in rows)


if __name__=="__main__":main()
