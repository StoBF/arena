"""Forward-only safety fence: the frozen v1 replay is not a new authorization."""
from copy import deepcopy
from types import SimpleNamespace
import json
from pathlib import Path

import pytest

from app.services.battle_execution.contract import _validate_learning, ExecutionError
from app.services.combat_v2.dodge_learning import drill_initial, protocol
from app.services.combat_v2.dodge_curriculum import legacy_support
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel

OLD = Path(__file__).resolve().parents[2] / "artifacts/stage3-20261219"


def old(name):
    return json.loads((OLD / name).read_bytes())


def test_legacy_projection_never_invents_timing_evidence():
    data = old("learning-evaluation-1/result.json")
    policy = deepcopy(data["candidate"])
    prefix = data["rows"][:protocol()["train"]]
    assert [i for i, row in enumerate(prefix) if row["explore"]["confirmed"]] == [44]
    assert legacy_support(policy, prefix) == []
    assert legacy_support(policy, None) == []
    assert legacy_support(policy, prefix[:-1]) == []
    assert legacy_support(policy, list(reversed(prefix))) == []
    assert policy == data["candidate"]

    # V1 job (no fence) still pays at its original tick. A new job carries
    # precisely this hero's evidence, never granting an extra action.
    initial = drill_initial(old("learn-hero.json"), protocol()["episodes"][130])
    def run(active, cells):
        kernel = CombatV2SimulationKernel(max_ticks=6)
        if active:
            kernel.dodge_policies = {1: policy}
        kernel.dodge_support = cells
        result = kernel.run_battle(initial)
        return result, kernel.dodge_counters.get("1", {})
    original, historic = run(True, {})
    protected, live = run(True, {1: legacy_support(policy, prefix)})
    assert historic["attempts"] == historic["confirmed"] == 1
    assert live["invoked"] and live["policy_checksum"] == policy["checksum"]
    assert live["attempts"] == 0 and live["unsupported_context"] == 1
    assert original != protected and protected == run(False, {})[0]
    assert original == run(True, {1: ["hook:0"]})[0]
    assert protected == run(True, {1: ["hook:1"]})[0]


def test_frozen_v1_and_strict_forward_envelope_are_distinct():
    policy = old("learning-evaluation-1/candidate.json")["candidate"]
    roster = [dict(hero_id=h, owner_id=h, owner_epoch=1,
                   profile_pin={"profile":{"ruleset":"pvp_legacy_r1_5"}}) for h in (1, 2)]
    actors = {"1": dict(epoch=1, owner=1, revision=1, artifact=policy),
              "2": dict(epoch=1, owner=2, revision=0, artifact=None)}
    spec = dict(schema="duel_learning_v1", actors=actors, ruleset="pvp_legacy_r1_5",
                xp=1, daily_cap=5, cooldown_hours=24)
    payload = dict(physical_sources=roster, reservation=True, duel_learning=spec)
    initial = SimpleNamespace(mode="one_v_one", participants=[1, 2])
    _validate_learning(payload, initial)
    spec["schema"] = "duel_learning_v2"
    with pytest.raises(ExecutionError):
        _validate_learning(payload, initial)
    for invalid in ({}, {"1":["hook:5"]}, {"1":["hook:0","hook:0"]}, {"2":[]}, {"1":None}):
        spec["legacy_cells"] = invalid
        with pytest.raises(ExecutionError):
            _validate_learning(payload, initial)
    spec["legacy_cells"] = {"1":[]}
    _validate_learning(payload, initial)
