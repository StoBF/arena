"""Targeted natural critical-hit coverage for the replay-policy discrepancy.

These four fixtures are separate from the frozen distribution cohort. No RNG,
event, injury or production rule is overridden.
"""
import json
from scripts.audit_trauma_distribution import OUT,ObservedKernel,analyze,source_hashes
from app.schemas.combat_v2_replay import InitialBattleState


def main():
    assert source_hashes()==json.loads((OUT/"production-hashes.json").read_text())
    directory=OUT/"critical-admission";directory.mkdir(exist_ok=True)
    base=json.loads((OUT/"plan.json").read_text())
    plan=[]
    for index,chance in ((0,10),(25,20),(200,10),(600,20)):
        case=base[index];state=InitialBattleState.model_validate(case["initial_state"])
        actors=[a.model_copy(update={"critical_chance_pct":chance}) for a in state.participants]
        name=case["name"]+f"-critical-{chance}"
        state=InitialBattleState.model_validate(state.model_copy(update={"participants":actors,"battle_uuid":name,"seed_fingerprint":name}).model_dump())
        plan.append(dict(case,name=name,initial_state=state.model_dump(mode="json")))
    (OUT/"critical-admission-plan.json").write_text(json.dumps(plan,indent=2))
    rows=[]
    for case in plan:
        state=InitialBattleState.model_validate(case["initial_state"]);kernel=ObservedKernel(max_ticks=1800)
        result=kernel.run_battle(state,enable_decision_trace=False)
        data=result.model_dump(mode="json",exclude={"decision_trace"});data["initial_state"]=case["initial_state"]
        row=analyze(data,case,kernel.observations)
        row["critical_trauma_events"]=sum(e["event_type"]=="TRAUMA_CHANGED" and bool(e["payload"].get("critical")) for e in data["events"])
        (directory/(case["name"]+".json")).write_text(json.dumps(data))
        rows.append(row);print(case["name"],row["end_reason"],row["critical_trauma_events"],row["violations"],flush=True)
    (OUT/"critical-admission-summary.json").write_text(json.dumps(rows,indent=2))


if __name__=="__main__":main()
