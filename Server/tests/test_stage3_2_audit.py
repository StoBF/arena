"""Read-only Stage 3.1 decision checks. No kernel, DB or profile writes."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from tests.stage3_2_audit import audit_learner, classify, Evidence, first_ttc, group, ratio

ROOT=Path(__file__).resolve().parents[2]/"artifacts"
SOURCE=ROOT/"stage3_1-20261219-1805"
PROOF=ROOT/"stage3_2-20261219-1954"


@pytest.fixture(scope="module")
def witnesses():
    src=Evidence(SOURCE)
    proof=Evidence(PROOF)
    heroes=src.data("experiment-heroes.json")
    locks=src.data("experiment-lock.json")["seals"]
    return {i:audit_learner(src,proof,i,heroes[i],h) for key,h in locks.items() for i in [int(key)]}


def test_precommitted_v2_reports_and_empty_intersection(witnesses):
    assert [i for i,h in witnesses.items() if h["supported"]]==[10,12]
    assert [i for i,h in witnesses.items() if h["timing"]["1"]]==[13,15]
    assert sum(h["comparison"]["identical"] for h in witnesses.values())==59
    assert sum(h["comparison"]["rule_only"] for h in witnesses.values())==224
    assert sum(h["early_contact_rule_waits"] for h in witnesses.values())==40
    assert all("saves_gt_contact" in h["failed_predicates"] for h in witnesses.values())
    assert witnesses[12]["published_reason"]=="no_benefit"
    assert witnesses[12]["promotion_check"]["paired"]["rule"]["ci95"]==[0,0]
    assert sum(h["promotion_check"]["promoted"] for h in witnesses.values())==0


def test_last_tick_does_not_become_a_success_or_failure(witnesses):
    assert [h["excluded"] for h in witnesses.values() if h["excluded"]]==[
        [dict(index=302,variant="hook",first_tick=7,contact=8,unknown=[1,1,1],horizon_exclusive=8)]]
    assert sum(h["promotion_check"]["before"]["episodes"] for h in witnesses.values())==1343
    assert ratio(0,0) is None


@pytest.mark.parametrize("change",["no_proof","prefix_sha256","state_sha256","rng_sha256","window","roll","timing"])
def test_subset_requires_comparable_evidence(change):
    rows=json.loads((SOURCE/"experiment-lessons/10/pairs.json").read_bytes())
    proof=json.loads((PROOF/"audit-short-10.json").read_bytes())[0]
    row=deepcopy(rows[proof["episode"]])
    assert first_ttc(row)==0 and classify(row,proof)=="identical"
    if change=="no_proof":
        proof=None
    elif change=="timing":
        row["after"]["detail"]["start"]["tick"]-=1
        assert classify(row,proof)=="different_timing"
        return
    elif change=="window":
        proof["after"]["start"]["until_exclusive"]+=1
    elif change=="roll":
        proof["after"]["outcome"]["hit_roll"]=0.
    else:
        proof["after"]["frames"][-1][change]="mismatch"
    assert classify(row,proof)=="ambiguous"


def test_baseline_alias_and_no_effect_without_index_twelve():
    rows=json.loads((SOURCE/"experiment-summary.json").read_bytes())["fights"]
    assert len(rows)==14
    for room in rows:
        branches=room["fights"]
        assert room["applied"]=="baseline" and branches["applied"]==branches["baseline"]
        assert branches["candidate"]["event_hash"]==branches["stage3"]["event_hash"]
    rest=[r for r in rows if r["spec"]["hero"]!=12]
    assert len(rest)==12
    assert all(r["fights"]["candidate"]["event_hash"]==r["fights"]["baseline"]["event_hash"] for r in rest)
    assert group([],[ "candidate" ])["totals"]["candidate"] is None
