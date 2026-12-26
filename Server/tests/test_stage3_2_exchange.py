"""No DB or battle runs: audit counterfactual masks and the exact fixed development pilot."""
from pathlib import Path
import math
import pytest

from tests.stage3_2_exchange import Choice, compatible
from tests.stage3_2_exchange_analysis import build, digest, read, same_input

OUT=Path(__file__).resolve().parents[2]/"artifacts/stage3_2-20261219-1954"


@pytest.mark.parametrize("arm,choices",[
    ("ordinary",[False,False,False,False]),
    ("defer",[False,False,True,False]),
    ("now",[True,False,False,False]),
    ("contact",[False,True,True,True]),
    ("reserve",[False,True,False,False]),
    ("low_now",[False,False,True,False]),
    ("low_defer",[False,False,False,True]),
])
def test_first_tick_does_not_count_twice(arm,choices):
    # Observable inputs only, no attack ID passed into a controller.
    rule=Choice(arm)
    responses=[rule.choose(new_attack=new,remaining=ttl,stamina=sta)
               for new,ttl,sta in [(True,1,24),(False,0,24),(True,0,23),(True,0,12)]]
    assert responses==choices


def test_reuse_demands_every_real_choice():
    frames=[dict(new=True,ttl=1,sta=21,paid=False),dict(new=False,ttl=0,sta=21,paid=False)]
    assert compatible("ordinary",dict(decisions=frames))
    assert compatible("reserve",dict(decisions=frames))
    assert not compatible("contact",dict(decisions=frames))
    assert not compatible("now",dict(decisions=frames))


def test_changed_draw_or_prefix_is_not_a_paired_decision():
    d=dict(tick=120,seq=71,state='a',rng='b',prefix='c',event_count=82,sta=15,ttl=0)
    assert same_input(d,d)
    for k in d:
        assert not same_input(d,{**d,k:None})


def test_pilot_reduces_all_enrolled_without_fitting():
    record=read(OUT/"exchange.json")
    assert digest(record["protocol"])==record["protocol_sha256"]
    assert len(record["cases"])==48 and len(record["kernels"])==384
    assert len({c["input"] for c in record["cases"]})==48
    assert len({c["battle"] for c in record["cases"]})==48
    assert all(c["restored"] for c in record["cases"])
    assert record["supported_subset"] is None and not record["phase_checks"]["fit"]
    assert not any(record["gates"].values())
    assert record["coverage"]["ordinary"]["baseline"]["first_eligible"]=={"hook:0":3,"hook:1":18}
    assert record["coverage"]["targeted"]["baseline"]["reach"]["low"]==3
    assert record["totals"]["fully_regenerated"]==1
    assert not record["totals"]["paired_stamina_actions"]
    assert record["reserve_sensitivity"]["rooms_with_low"]["ordinary/contact"]==2
    se=record["development_all"]["pairs"]["reserve-contact"]
    assert se["n"]==12 and se["learners"]==se["opponents"]==len(se["leave_one_learner_out"])==6
    assert se["interval95"][0]<0<se["interval95"][1]
    assert math.isclose(se["mean"],(-10+18*0.02)/12)
    assert all(r["same_draw"] for r in record["reserve_sensitivity"]["first_reserve_divergence"])
    assert all(r["arms"]["ordinary"]["attempts"]==0 for r in record["cases"])
    assert record["coverage"]["ordinary"]["by_arm"]["ordinary"]["causal_per_attempt"] is None
