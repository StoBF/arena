"""Read the locked receipts only; no new fit, simulated battle or SQL."""
from pathlib import Path
import math
import pytest

from tests.stage3_3_dose_analysis import DOSES, digest, growth, read, sha, wilson


ROOT=Path(__file__).resolve().parents[2]/"artifacts/stage3_3_v2-20261220-0700"


@pytest.fixture(scope="module")
def observed():
    data=read(ROOT/"dose.json")
    assert digest(data["protocol"])==data["protocol_sha256"]==sha(ROOT/"dose-protocol.json")
    return data


def test_nested_personal_arms_and_seed_disjointness(observed):
    previous=set()
    for i,member in observed["protocol"]["members"].items():
        seeds=member["groups"]
        assert [len(seeds[t]) for t in ("train","selection","sealed","probe")]==[384,32,192,48]
        seq=[v["seed"][:16] for s in seeds.values() for v in s]
        assert len(seq)==len(set(seq))==656 and not previous.intersection(seq)
        previous.update(seq)
        actual=observed["students"][i]
        assert member["hero_id"]==actual["hero_id"]
        all_states=[x[1] for batch in actual["episodes"].values() for x in batch]
        assert len(set(all_states))==len(all_states)
        assert member["public_prefix_matches"]
        assert not actual["curves"]["0"]["fit"]["selected"]
    assert len(previous)==1968
    assert not previous.intersection(r["seed"] for r in observed["protocol"]["rooms"])


def test_seals_and_no_unpublished_access(observed):
    assert [r["phase"] for r in observed["chronology"]]==["fits","selected","decisions"]
    for phase in observed["chronology"]:
        assert all(sha(ROOT/k)==h for k,h in phase["hashes"].items())
    assert observed["budget"]["completed"]
    for k in ("wall_s","cpu_s"):
        assert observed["budget"]["budget"][k]<observed["protocol"]["budget"][k]
    for v in observed["students"].values():
        for n in DOSES:
            selected=v["curves"][n]["fit"]
            assert n=="96" or not selected["legally_promotable_dose"]
            if selected["selected"]:
                assert selected["selected"]["hero_id"]==v["hero_id"]
                assert all(selected["criteria"]["passed"].values())==selected["shadow_eligible"]
                chosen=(.2,.08)[selected["winner"]]
                assert all(cell["threshold"]==chosen for cell in selected["selected"]["parameters"].values())


@pytest.mark.parametrize("index",range(3))
def test_public_fit_and_offline_prefixes_are_not_pooled(observed,index):
    study=observed['students'][str(index)]
    raw=ROOT/'dose-raw'/str(index)
    rows=[r for p in sorted(raw.glob("train-*.json")) for r in read(p)]
    for n,item in study['curves'].items():
        state=item["fit"]
        assert int(n)==item["training"]["scheduled"]
        if state["selected"]:
            assert digest(rows[:int(n)])==state["selected"]["training_digest"]
            assert growth(rows[:int(n)],state["selected"])==item["training"]
            assert all(cell["n"]>=8 and cell["confirmed"]>=2
                       for cell in item["training"]["contexts"].values() if cell["proposes"])
            limits=state["criteria"]["passed"]
            assert limits["saves_gt_contact"]==(
                item["promotion"]["after"]["confirmed"]>item["promotion"]["rule"]["confirmed"])


def test_room_assignment_and_deterministic_restore(observed):
    assert len(observed["full"])==6
    assert len({r["spec"]["room"] for r in observed["full"]})==6
    for r in observed["full"]:
        assert r["aliases"]["last_approved"]==r["aliases"]["0"]=="ordinary"
        assert r["aliases"]["applied_192"]==r["aliases"]["applied_384"]=="ordinary"
        for k in ("events","terminal","input","duration_ticks","rng"):
            assert r["arms"]["ordinary"][k]==r["restored_no_tracer"][k]
        for arm in r["arms"].values():
            assert arm["displaced"]==0 and arm["paired_saves"]<=arm["confirmed"]<=arm["attempts"]
            assert math.isclose(arm["score"],arm["outgoing"]-arm["incoming"]-.02*arm["dodge_sta"])
            assert arm["dodge_sta"]==6*(arm["attempts"]+arm["baseline_attempts"])
    assert observed["benefit"]=="BLOCKED"


def test_uncertainty_has_no_synthetic_zero():
    assert wilson(0,0) is None
    assert wilson(0,1)[1]>0 and wilson(1,1)[0]<1
