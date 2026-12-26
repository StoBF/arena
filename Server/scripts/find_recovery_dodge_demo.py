"""Search fixed seeds for a natural hook dodge/punish; no forced AI decisions."""
import json
from scripts.audit_defense_matrix import fixture
from scripts.validate_recovery import OUT, CheckedKernel, metrics


def main():
    for number in range(40):
        state = fixture("high_agility_defender", f"recovery-dodge-{number:03}")
        actors = list(state.participants)
        actors[0] = actors[0].model_copy(update={"primary_role": "VANGUARD", "max_hp": 800,
            "starting_hp": 800, "attack_power": 20, "basic_attack_interval_ticks": 10})
        actors[1] = actors[1].model_copy(update={"evasion": 80, "max_hp": 800,
            "starting_hp": 800, "primary_role": "SUPPORT", "basic_attack_interval_ticks": 5})
        state = state.model_copy(update={"participants": actors})
        kernel = CheckedKernel()
        a = kernel.run_battle(state, enable_decision_trace=True)
        data = a.model_dump(mode="json", exclude={"decision_trace"})
        data.update(initial_state=state.model_dump(mode="json"), decision_trace=a.decision_trace.to_dict())
        result, decisions, resolved = metrics(data)
        print(number, result["coverage"], result["punish_attempts"], flush=True)
        if "hook_dodge_punish_attempt" not in result["coverage"]:
            continue
        repeated = CheckedKernel()
        b = repeated.run_battle(state, enable_decision_trace=True)
        assert a.model_dump(mode="json", exclude={"decision_trace"}) == b.model_dump(mode="json", exclude={"decision_trace"})
        assert a.decision_trace.to_dict() == b.decision_trace.to_dict()
        assert kernel.violations == repeated.violations == []
        name = "hook-dodge"
        (OUT / f"{name}-replay.json").write_text(json.dumps(data, indent=2))
        result.update(case=name, seed=state.seed_fingerprint, deterministic=True,
                      recovery_violations=0, guard_entry_during_recovery_violations=0)
        (OUT / "hook-dodge-metrics.json").write_text(json.dumps(result, indent=2))
        print(json.dumps(result), flush=True)
        return
    raise AssertionError("No natural hook dodge/punish in the fixed search budget")


if __name__ == "__main__": main()
