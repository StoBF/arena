"""Run the predeclared 54 + 8 natural AI fixtures with live injuries."""
import json
from collections import Counter
from pathlib import Path
from app.schemas.combat_v2_replay import InitialBattleState
from scripts.validate_chains import CheckedKernel
from scripts.audit_shadow_trauma import rows_from_replay, distribution

ROOT = Path(__file__).resolve().parents[2] / "artifacts"
OUT = ROOT / "trauma-validation"


def main():
    OUT.mkdir(exist_ok=True)
    paths = sorted((ROOT / "hit-location-validation").glob("roles-*.json")) + sorted((ROOT / "hit-location-validation").glob("armor-demo-*.json"))
    rows=[]; examples={}; pressure_rows=[]
    for path in paths:
        state=InitialBattleState.model_validate(json.loads(path.read_text())["initial_state"])
        result=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
        data=result.model_dump(mode="json",exclude={"decision_trace"})
        data.update(initial_state=state.model_dump(mode="json"),decision_trace=result.decision_trace.to_dict())
        if path.stem.startswith("armor-"):
            repeat=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
            assert result.model_dump(mode="json",exclude={"decision_trace"})==repeat.model_dump(mode="json",exclude={"decision_trace"})
            assert result.decision_trace.to_dict()==repeat.decision_trace.to_dict()
        (OUT/path.name).write_text(json.dumps(data))
        counts=Counter(); injury_times={};last_hit={}
        for event in data["events"]:
            p=event["payload"];kind=event["event_type"]
            if kind=="DAMAGE":last_hit[event["actor_combatant_id"]]=p
            if kind in {"INJURY_APPLIED","INJURY_WORSENED"}:
                counts[p["hit_zone"]+":"+p["severity"]]+=1
                examples.setdefault(kind,dict(replay=path.stem,event=event))
                examples.setdefault(p["hit_zone"],dict(replay=path.stem,event=event))
                injury_times.setdefault(p["target_id"],event["tick"])
                if last_hit.get(event["actor_combatant_id"],{}).get("chain_depth")==2:
                    examples.setdefault("chain_crossing",dict(replay=path.stem,event=event))
            actor=event["actor_combatant_id"]
            if actor in injury_times and event["tick"]>injury_times[actor] and kind in {"ATTACK","BLOCK","PERFECT_BLOCK","PARRY","GUARD_ENTER"}:
                examples.setdefault("injured_"+kind,dict(replay=path.stem,event=event,injured_at=injury_times[actor]))
            if kind=="TRAUMA_CHANGED":
                if p["trauma_before"]>0:
                    examples.setdefault("accumulated_trace",dict(replay=path.stem,payload=p))
                if p["trauma_armor_modifier"]<1:
                    examples.setdefault("armored_comparison",dict(replay=path.stem,payload=p,
                        same_resolved_damage_impact_without_coverage_factor=p["trauma_added"]/p["trauma_armor_modifier"]))
        pressure_rows.extend(rows_from_replay(data,path.stem))
        rows.append(dict(name=path.stem,end_reason=result.end_reason,ticks=result.total_ticks,injuries=dict(counts)))
        (OUT/"matrix.json").write_text(json.dumps(rows,indent=2))
        (OUT/"examples.json").write_text(json.dumps(examples,indent=2))
        print(path.stem,result.end_reason,dict(counts),flush=True)
    assert all(r["end_reason"]=="elimination" for r in rows)
    summary=dict(battles=len(rows),end_reasons=dict(Counter(r["end_reason"] for r in rows)),
                 injuries=dict(sum((Counter(r["injuries"]) for r in rows),Counter())),
                 pressure=distribution(pressure_rows),examples=sorted(examples))
    (OUT/"summary.json").write_text(json.dumps(summary,indent=2))
    print(json.dumps(summary),flush=True)


if __name__=="__main__":main()
