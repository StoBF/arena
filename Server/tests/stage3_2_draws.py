"""One-off diagnostic: resolve otherwise unmatched contact draws on fixed development inputs.

No new duel, no new model, no settlement. The pilot decision stays frozen.
A response after the intervention is not used to pick another branch.
"""
from pathlib import Path
import datetime
import hashlib
import json
import os
import secrets
import sys
import time

SERVER = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(SERVER))
    os.environ.update(APP_ENV="testing", DATABASE_URL="postgresql+asyncpg://offline@127.0.0.1:1/disabled_test",
        JWT_SECRET_KEY=secrets.token_hex(32), REDIS_URL="", ARENA_TRAINING_ENABLED="false",
        ARENA_LEARNED_DODGE_ENABLED="false")

from tests import stage3_2_exchange as pilot
from tests.stage3_2_exchange_analysis import credit, attack, same_input


class OmitOne:
    """Replay the same rule, omitting only the selected legal decision ordinal."""
    def __init__(self, mode, ordinal):
        self.rule = pilot.Choice(mode)
        self.ordinal = ordinal
        self.seen = 0

    def choose(self, **kwargs):
        act = self.rule.choose(**kwargs)
        skip = self.seen == self.ordinal
        self.seen += 1
        if skip:
            assert act
            return False
        return act


def tasks(data):
    for case in data["cases"]:
        for arm, part in case["arms"].items():
            for check in part["confirmed_checks"]:
                if not check["ambiguous"]:
                    continue
                actual = case["aliases"].get(arm, arm)
                decisions = case["raw"][actual]["decisions"]
                ordinal, = [i for i, v in enumerate(decisions)
                            if v["paid"] and v["tick"] == check["tick"] and v["seq"] == check["seq"]]
                choice = decisions[ordinal]
                assert choice["ttl"] == 0 and arm in ("contact", "reserve")
                yield dict(case=case["spec"]["key"], kind=case["spec"]["kind"], arm=arm,
                    file=actual, ordinal=ordinal, choice=choice)


def compare(root, study, enrollment):
    plan, heroes = pilot.prereg(root)
    assert enrollment["members"] == list(tasks(study))
    assert enrollment["study"] == pilot.digest(study) and enrollment["protocol"] == pilot.digest(plan)
    cases = {s["key"]: s for s in plan["trials"]}
    rows, seen = [], {}
    start_ns = time.time_ns()
    wall, cpu = time.perf_counter(), time.process_time()
    for entry in enrollment["members"]:
        if time.perf_counter()-wall >= enrollment["wall_s"] or time.process_time()-cpu >= enrollment["cpu_s"]:
            raise RuntimeError("Counterfactual diagnostic budget exhausted")
        decision = entry["choice"]
        key = entry["case"]
        sample = pilot.read(root/"exchange-raw"/(key+"-"+entry["file"]+".json"))
        assert pilot.digest(sample) == study["kernels"][key+"-"+entry["file"]+".json"]
        witness_key = pilot.digest([key, sample["input"], decision])
        if witness_key not in seen:
            spec = cases[key]
            student = heroes[spec["student"]]
            initial = (pilot.ordinary(student, heroes[spec["opponent"]], spec) if spec["kind"] == "ordinary"
                       else pilot.dodge_learning.drill_initial(student, spec["entry"]))
            assert sample["input"] == pilot.digest(initial.model_dump(mode="json"))
            kernel = pilot.CombatV2SimulationKernel(**({"max_ticks":spec["horizon"]} if spec["horizon"] else {}))
            trace = pilot.ExchangeTrace(kernel, "omit-"+key, student["hero_id"], entry["arm"])
            trace.control = OmitOne(entry["arm"], entry["ordinal"])
            result = kernel.run_battle(initial)
            alternative = pilot.compact(result, trace, initial, spec["horizon"])
            seen[witness_key] = alternative
        alternative = seen[witness_key]
        other = alternative["decisions"][entry["ordinal"]]
        assert same_input(other, decision) and not other["paid"]
        checked = credit(sample, decision, {"no_debit":alternative})
        rows.append(dict(**entry, matched_prefix_rng_and_state=True, witness=witness_key, result=checked,
            source=attack(sample,decision["seq"])["outcome"], untreated=attack(alternative,decision["seq"])["outcome"]))
    return dict(observations=rows, start_ns=start_ns, finish_ns=time.time_ns(),
        scenario_count=len(cases), development_receipt=study["protocol_sha256"],
        kernels=len(seen), per_arm_rows=len(rows), distinct_ambiguous=len({r["witness"] for r in rows if r["result"]["ambiguous"]}),
        cpu_s=time.process_time()-cpu, wall_s=time.perf_counter()-wall, effect_on_fit="none; not an efficacy comparison")


if __name__=="__main__":
    root = Path(sys.argv[2]).resolve()
    assert root.parent == SERVER.parent/"artifacts" and root.name.startswith("stage3_2-")
    study = pilot.read(root/"exchange.json")
    path = root/"draws-plan.json"
    if sys.argv[1]=="freeze":
        assert not path.exists()
        members = list(tasks(study))
        assert len(members) <= 36
        frozen = dict(version="ambiguous_draw_replay_v1", study=pilot.digest(study),
            protocol=study["protocol_sha256"], members=members, max_calls=len(members), cpu_s=120, wall_s=600,
            created=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            rule="Every unmatched paid contact in the frozen pilot, no resampling. Deduplicate identical inputs and full pre-choice hashes. Only withhold the given ordinal, never mutate STA, timing, draws or an existing result. No training or trial extension.")
        checksum = pilot.put(path, frozen)
        (root/"draws-plan.sha256").open("x").write(checksum+"  "+path.name+"\n")
        print(len(members), checksum)
    else:
        assert sys.argv[1]=="check" and not (root/"draws.json").exists()
        assert hashlib.sha256(path.read_bytes()).hexdigest()==(root/"draws-plan.sha256").read_text().split()[0]
        record = compare(root, study, pilot.read(path))
        print(record["kernels"], record["distinct_ambiguous"], record["cpu_s"],pilot.put(root/"draws.json",record))
