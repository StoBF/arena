"""No DB or simulated work: mechanical legality, evidence and causal boundaries."""
from copy import deepcopy
from pathlib import Path
import ast
import json

import pytest

from tests.stage3_3_strike_analysis import (
    classify, foresee, history_before, ratio, rhythm, score_predictions, windows,
)

ROOT=Path(__file__).resolve().parents[2]
SRC=ROOT/"Server/app/services/combat_v2"


def test_legacy_ready_branch_does_not_offer_wait():
    tree=ast.parse((SRC/"simulation_kernel.py").read_text(encoding="utf-8-sig"))
    func={n.name:n for k in tree.body if isinstance(k,ast.ClassDef)
              for n in k.body if isinstance(n,ast.FunctionDef)}
    tick=func["_process_tick"]
    calls=[(x.lineno,ast.unparse(x.func)) for x in ast.walk(tick) if isinstance(x,ast.Call)]
    def at(name):return min(i for i,s in calls if s==name)
    assert at("context.perception_runtime.update_all")<at("choose_active_defense")<at("choose_parry")
    assert at("choose_parry")<at("self._advance_basic_attack")<at("choose_chain")<at("decide_combat_action")
    ready=[x for x in ast.walk(tick) if isinstance(x,ast.If) and "can_basic_attack" in ast.unparse(x.test)
           and any(isinstance(v,ast.Expr) and isinstance(v.value,ast.Call)
                   and ast.unparse(v.value.func)=="self._resolve_basic_attack" for v in x.body)]
    assert len(ready)==1 and len(ready[0].body)==1
    assert "next_basic_attack_tick" in ast.unparse(ready[0].test)
    tree=ast.parse((SRC/"decision_runtime.py").read_text(encoding="utf-8-sig"))
    planner=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name=="CombatDecision")
    assert {node.target.id for node in planner.body if isinstance(node,ast.AnnAssign)}=={"enemy_target_id","skill_action"}


def test_debit_cannot_be_cancelled_before_contact():
    s=(SRC/"simulation_kernel.py").read_text(encoding="utf-8-sig")
    body=s.split("def _resolve_basic_attack(",1)[1].split("def _commit_basic_attack",1)[0]
    assert body.index("select_basic_attack_variant(")<body.index("spend_stamina(")<body.index("attacker.next_basic_attack_tick =")
    assert body.index("attacker.next_basic_attack_tick =")<body.index("emit_attack_start_events(")<body.index("attacker.pending_basic_attack =")
    assert 'if not chain_authorized and context.current_tick < int(attacker.next_basic_attack_tick)' in body
    assert 'preview["chain_window_available"]' in body


def past(tick, *, observed=True, completed=True):
    return dict(seen=tick if observed else None,contact=tick+3 if completed else None,frames=[[tick+3,observed]],
                target="a",actor="b",kind="ordinary")


def test_forecast_does_not_know_any_hidden_or_future_action():
    rows=[past(2),past(12),past(22),past(25,completed=False)]
    assert history_before(rows,29)==[2,12,22]
    assert foresee(history_before(rows,29),29)==[22,10.0,True,False]
    future=rows+[past(30),past(27,observed=False),past(26)]
    assert history_before(future,29)==history_before(rows,29)
    own=dict(actor="a",target="b",tick=29,seq=71,kind="ordinary",target_visible=True,pre={"threat":None})
    a=rhythm(dict(attacks=rows+[own],ticks=36),"a")
    b=rhythm(dict(attacks=future+[own],ticks=36),"a")
    assert a[0][:-1]==b[0][:-1] and a[0][-1] is None and b[0][-1]==30
    assert score_predictions(a)["visible_history"]["false"]==1
    assert score_predictions(b)["visible_history"]["true"]==1


def test_forecast_excludes_censored_or_unobserved():
    assert foresee([],100) is None
    own=dict(actor="a",target="b",tick=29,seq=71,kind="ordinary",target_visible=True,pre={"threat":None})
    trace=dict(attacks=[past(2),past(12),past(22),own],ticks=31)
    assert score_predictions(rhythm(trace,"a"))["scored"]==0
    own["pre"]["threat"]=44
    assert not rhythm(trace,"a")
    assert ratio(0,0) is None and ratio(0,2)==0


@pytest.mark.parametrize("kind,actionable,expected",[
    ("ordinary",True,"actionable_at_normal_start"),
    ("ordinary",False,"visible_before_reaction"),
    ("chain",True,"actionable_other_commitment")])
def test_visible_does_not_mean_discretionary(kind,actionable,expected):
    a=dict(seq=22,tick=5,actor="b",target="a",seen=6,earliest=8,due=9,frames=[],
           defense_open=None,kind="ordinary")
    b=dict(seq=23,tick=8 if actionable else 7,actor="a",target="b",kind=kind,
           pre={"threat":22,"actionable":actionable,"free_before":True})
    row,=classify({"attacks":[a,b]},"a")
    assert row["own"]==23 and row["classify"]==expected


def test_incoming_hit_is_not_a_failed_outgoing_attack():
    before=dict(seq=5,actor="a",target="b",kind="ordinary",tick=4,contact=8,damage=11)
    other=dict(seq=6,actor="b",target="a",kind="ordinary",tick=5,contact=7,damage=6)
    tr=dict(actors={"a":{},"b":{}},attacks=[before,other],stamina=[[1,4,"a","basic_attack_hook",-6,16,10]])
    short=windows(tr,0,8)["actors"]["a"]
    full=windows(tr,0,9)["actors"]["a"]
    assert short["received"]==6 and short["damage"]==0
    assert full["received"]==6 and full["damage"]==11 and full["gross"]==6


def verify_witnesses(folder):
    """Call from integration QA after the signed frozen run, never require a new simulation."""
    data=json.loads((folder/"strike.json").read_bytes())
    summary=data["summary"]["archived"]
    assert summary["short_gaps"]==86 and summary["starts"]==402 and summary["attacks_in"]==347
    assert all(r["instrumented"]==r["control"]["proof"] for r in data["rooms"])
