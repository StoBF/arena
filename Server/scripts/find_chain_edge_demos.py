"""Real-AI stamina/evasion fixtures; no forced choices or outcomes."""
import json
from scripts.audit_defense_matrix import fixture
from scripts.validate_chains import OUT, CheckedKernel, analyze

def main():
    metrics=[]
    for case in ("fatigue","evasion"):
      for seed in range(16):
        name=f"{case}-{seed:02}"
        state=fixture("fast_vs_fast","chain-edge-"+name)
        actors=[]
        for i,a in enumerate(state.participants):
            updates=dict(max_hp=400,starting_hp=400,attack_power=14,agility_base=40,vision_base=30,basic_attack_interval_ticks=8)
            if case=="fatigue":updates.update(stamina_base=20,starting_stamina=10)
            else:updates.update(evasion=150,stamina_base=100,starting_stamina=100)
            actors.append(a.model_copy(update=updates))
        state=state.model_copy(update={"participants":actors})
        a=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
        data=a.model_dump(mode="json",exclude={"decision_trace"});data.update(initial_state=state.model_dump(mode="json"),decision_trace=a.decision_trace.to_dict())
        m,samples=analyze(data)
        wanted="low_stamina" if case=="fatigue" else "followup_dodge"
        print(name,json.dumps(m),flush=True)
        if wanted not in m["coverage"]:continue
        b=CheckedKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
        assert a.model_dump(mode="json",exclude={"decision_trace"})==b.model_dump(mode="json",exclude={"decision_trace"}) and a.decision_trace.to_dict()==b.decision_trace.to_dict()
        m.update(replay=name,ticks=a.total_ticks,end_reason=a.end_reason,deterministic=True)
        metrics.append(m);(OUT/(name+"-replay.json")).write_text(json.dumps(data));(OUT/"edge-metrics.json").write_text(json.dumps(metrics,indent=2))
        break
      else:raise AssertionError("No natural coverage for "+case)

if __name__=="__main__":main()
