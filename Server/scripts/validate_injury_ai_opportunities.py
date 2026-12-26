"""Predeclared endurance fixtures for rare tactical opportunities, not rate estimates.

No injuries, events, decisions or combat rules are injected. Increased starting
HP/stamina let naturally injured actors retain legal follow-up opportunities.
Keep this targeted coverage cohort separate from the frozen balanced matrix.
"""
import json
import sys
from pathlib import Path
from scripts.audit_defense_matrix import fixture
from scripts.validate_chains import CheckedKernel
from scripts.validate_injury_ai import telemetry

OUT=Path(__file__).resolve().parents[2]/"artifacts/injury-ai-opportunities"


def main():
    global OUT
    short_reach="--short-reach" in sys.argv
    separated="--separated-pairs" in sys.argv
    vulnerable="--vulnerable" in sys.argv
    if vulnerable:separated=True
    if short_reach:OUT=OUT.with_name("injury-ai-shortreach")
    if separated:OUT=OUT.with_name("injury-ai-separated-pairs")
    if vulnerable:OUT=OUT.with_name("injury-ai-vulnerable-pairs")
    OUT.mkdir(exist_ok=True)
    plan=[]
    archetypes=("fast_vs_heavy","counter_defender") if short_reach else ("fast_vs_fast", "fast_vs_heavy", "counter_defender", "mixed_5v5")
    if separated:archetypes=("fast_vs_heavy",)
    for archetype in archetypes:
        for seed in range(8):
            name=f"endurance-{archetype}-{seed:02}"
            state=fixture(archetype, name)
            actors=[a.model_copy(update=dict(max_hp=1000, starting_hp=1000,
                health_base=1000, stamina_base=1000, starting_stamina=1000,
                agility_base=max(25,a.agility_base), vision_base=30)) for a in state.participants]
            if short_reach:
                actors=[a.model_copy(update=dict(max_hp=1500,starting_hp=1500,health_base=1500,
                    basic_attack_range_cm=80)) for a in actors]
            if separated:
                actors=[a.model_copy(update=dict(combatant_id=a.combatant_id+str(pair),
                    max_hp=1500+700*pair,starting_hp=1500+700*pair,health_base=1500+700*pair,
                    stamina_base=1600,starting_stamina=1600,basic_attack_range_cm=80,
                    spawn_x_cm=-700+1400*pair+100*i,spawn_z_cm=-1200))
                    for pair in range(2) for i,a in enumerate(actors)]
            if vulnerable:
                # Existing general trauma perk hook, not a zone/threshold/rule
                # change. This explicit stress cohort is never a balance sample.
                actors=[a.model_copy(update={"passive_modifiers":{**a.passive_modifiers,
                    "trauma_received_multiplier":2.0}}) for a in actors]
            state=state.model_copy(update={"participants":actors})
            plan.append(dict(name=name,initial_state=state.model_dump(mode="json")))
    path=OUT/"plan.json"
    if path.exists():
        assert json.loads(path.read_text())==plan
    else:path.write_text(json.dumps(plan,indent=2))
    rows=[];examples={}
    from app.schemas.combat_v2_replay import InitialBattleState
    for case in plan:
        name=case["name"];replay=OUT/(name+".json")
        if replay.exists():data=json.loads(replay.read_text())
        else:
            state=InitialBattleState.model_validate(case["initial_state"])
            result=CheckedKernel(max_ticks=2400 if separated else 1800).run_battle(state,enable_decision_trace=True)
            data=result.model_dump(mode="json",exclude={"decision_trace"})
            data.update(initial_state=case["initial_state"],decision_trace=result.decision_trace.to_dict())
            replay.write_text(json.dumps(data))
        metrics,samples=telemetry(data,name)
        rows.append(dict(name=name,end_reason=data["end_reason"],ticks=data["total_ticks"],**metrics))
        for key,value in samples.items():examples.setdefault(key,value)
        (OUT/"tactics.json").write_text(json.dumps(rows,indent=2))
        (OUT/"examples.json").write_text(json.dumps(examples,indent=2))
        print(name,data["end_reason"],metrics["counts"],flush=True)


if __name__=="__main__":main()
