"""Pre-parry audit: real AI attempts, observed ordinary damage resolver, no tuning."""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from app.services.combat_v2 import simulation_kernel as kernel_module
from scripts.audit_defense_matrix import fixture

OUT = Path(__file__).resolve().parents[2] / "artifacts" / "parry-punish-audit"


def state_for(number):
    state = fixture("high_agility_defender", f"punish-accuracy-{number:03}")
    roles = [("VANGUARD", "SUPPORT"), ("STRIKER", "VANGUARD"), ("SUPPORT", "STRIKER")][number % 3]
    evasion = (10, 80, 220)[(number // 3) % 3]
    actors = [a.model_copy(update={"primary_role": roles[i], "max_hp": 900, "starting_hp": 900,
        "attack_power": 18, "agility_base": 45, "vision_base": 30, "evasion": evasion,
        "basic_attack_interval_ticks": 10 if i == 0 else 5}) for i, a in enumerate(state.participants)]
    return state.model_copy(update={"participants": actors})


def run(state):
    observed = []
    original = kernel_module.resolve_direct_damage
    def observe(**kwargs):
        result = original(**kwargs)
        source, target = kwargs["source"], kwargs["target"]
        if source.punish_commit:
            observed.append(dict(tick=kwargs["context"].current_tick, actor=source.snapshot.combatant_id,
                target=target.snapshot.combatant_id, attacker_archetype=source.snapshot.primary_role,
                defender_archetype=target.snapshot.primary_role, variant=source.last_basic_attack_variant,
                evasion_band=str(target.snapshot.evasion), outcome=result.outcome,
                hit_roll=result.hit_roll, hit_chance=result.hit_chance, dodge_chance=result.dodge_chance))
        return result
    with patch.object(kernel_module, "resolve_direct_damage", observe):
        result = kernel_module.CombatV2SimulationKernel(max_ticks=1800).run_battle(state, enable_decision_trace=True)
    return result, observed


def main():
    OUT.mkdir(exist_ok=True)
    all_samples, runs = [], []
    for number in range(150):
        state = state_for(number)
        a, samples = run(state)
        b, repeated = run(state)
        assert samples == repeated
        assert a.model_dump(mode="json", exclude={"decision_trace"}) == b.model_dump(mode="json", exclude={"decision_trace"})
        assert a.decision_trace.to_dict() == b.decision_trace.to_dict()
        rows = a.decision_trace.to_dict()["rows"]
        attempts = sum(r.get("reason") == "recovery_response" and (r.get("raw_payload") or {}).get("chosen_action") == "punish_attack" for r in rows)
        for s in samples:
            expected = "dodge" if s["hit_chance"] <= s["hit_roll"] < s["hit_chance"] + s["dodge_chance"] else "miss" if s["hit_roll"] >= s["hit_chance"] else "hit"
            assert s["outcome"] == expected or expected == "hit" and s["outcome"] in {"block", "perfect_block"}
            s["seed"] = state.seed_fingerprint
        all_samples.extend(samples)
        runs.append(dict(seed=state.seed_fingerprint, attempts=attempts, resolved=len(samples), end_reason=a.end_reason, ticks=a.total_ticks, deterministic=True))
        data=a.model_dump(mode="json", exclude={"decision_trace"})
        data.update(initial_state=state.model_dump(mode="json"), decision_trace=a.decision_trace.to_dict())
        (OUT/f"seed-{number:03}-replay.json").write_text(json.dumps(data))
        groups={}
        for key in ("attacker_archetype", "defender_archetype", "variant", "evasion_band"):
            grouped=defaultdict(Counter)
            for s in all_samples: grouped[s[key]][s["outcome"]]+=1
            groups[key]={k:dict(v) for k,v in grouped.items()}
        totals=Counter(s["outcome"] for s in all_samples)
        summary=dict(punish_attempts=sum(r["attempts"] for r in runs), ordinary_resolver_calls=len(all_samples),
            punish_hits=sum(totals[k] for k in ("hit","block","perfect_block")), punish_misses=totals["miss"],
            punish_dodges=totals["dodge"], cancelled_or_unresolved=sum(r["attempts"]-r["resolved"] for r in runs),
            by=groups, runs=runs)
        (OUT/'summary.json').write_text(json.dumps(summary,indent=2))
        (OUT/'samples.json').write_text(json.dumps(all_samples,indent=2))
        print(number, summary['punish_attempts'], dict(totals), flush=True)
        if len(all_samples)>=100 and number>=8: break
    assert len(all_samples)>=100
    files=[Path('app/services/combat_v2')/name for name in ('simulation_kernel.py','recovery_runtime.py','damage_resolution.py','guard_runtime.py','defense_config.py')]
    (OUT/'baseline-hashes.json').write_text(json.dumps({str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in files},indent=2))


if __name__=='__main__': main()
