"""Private diagnostic regressions; no API, PostgreSQL, random source overrides or fixtures written."""
import json
from pathlib import Path

import pytest

from app.services.combat_v2 import defense_config as rules
from app.services.combat_v2.damage_resolution import resolve_direct_damage
from app.services.combat_v2.dodge_learning import drill_initial
from app.services.combat_v2.guard_runtime import can_dodge, enter_dodge
from app.services.combat_v2.observation import CombatObservation
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from tests.stage3_1_trace import install_trace


@pytest.fixture(scope="module")
def old():
    folder=Path(__file__).resolve().parents[2]/"artifacts/stage3-20261219"
    hero=json.loads((folder/"learn-hero.json").read_bytes())
    frozen=json.loads((folder/"learning-evaluation-1/protocol.json").read_bytes())["frozen"]
    policy=json.loads((folder/"learning-evaluation-1/candidate.json").read_bytes())["candidate"]
    return hero,frozen["episodes"],policy


def episode(old,index=130):
    hero,episodes,_=old
    return drill_initial(hero,episodes[index])


def run(old,initial,*,trace=True,suppress=None,arm=None,policy=True):
    k=CombatV2SimulationKernel(max_ticks=6)
    if policy:
        k.dodge_policies={1:old[2]}
    bounded=CombatObservation(max_records=1)
    k.observation=bounded
    if trace:
        t=install_trace(k,run="regression",hero_id=1,suppress=suppress,comparator=arm)
    result=k.run_battle(initial)
    return result, k.dodge_counters,bounded.export(),t.export(result) if trace else None


@pytest.mark.parametrize("index,kind,confirmed",[(129,"DAMAGE",False),(130,"DODGE",True),(193,"MISS",False)])
def test_trace_keeps_engine_unchanged_and_checks_same_roll_until_choice(old,index,kind,confirmed):
    initial=episode(old,index)
    plain=run(old,initial,trace=False)
    traced=run(old,initial)
    assert plain[:3]==traced[:3]
    assert traced[2]["truncated"] and not traced[3]["truncated"]
    row,=[r for r in traced[3]["rows"] if r["eligible"]]
    seq=row["attack_seq"]
    base,_,_,without=run(old,initial,suppress=seq)
    alt=next(r for r in without["rows"] if r["attack_seq"]==seq)
    frame=next(f for f in row["frames"] if f.get("choice")=="dodge")
    peer=next(f for f in alt["frames"] if f["tick"]==frame["tick"])
    assert all(frame[k]==peer[k] for k in ("state_sha256","rng_sha256","view","prefix_length"))
    assert frame["prefix_length"]==row["start"]["seq"]
    assert plain[0].events[:frame["prefix_length"]]==base.events[:frame["prefix_length"]]
    assert row["outcome"]["event"]==kind and row["outcome"]["causal"]==confirmed
    assert row["outcome"]["hit_key"]==alt["outcome"]["hit_key"]
    assert row["outcome"]["hit_roll"]==alt["outcome"]["hit_roll"]
    assert row["outcome"]["in_window"] and not alt["outcome"]["in_window"]
    assert row["start"]["cost"]==6 and row["start"]["before"]-row["start"]["after"]==pytest.approx(6)
    if confirmed:
        assert alt["outcome"]["damage"]==7 and row["outcome"]["damage"]==0
    else:
        assert alt["outcome"]["damage"]==row["outcome"]["damage"]


@pytest.mark.parametrize("arm,attempts",[(None,0),("heavy",0),("always",1),("contact",1),("hook",1)])
def test_comparator_obeys_real_choice_gate_on_visible_hook(old,arm,attempts):
    initial=episode(old)
    sim,_,_,trace=run(old,initial,arm=arm,policy=False)
    assert trace["totals"]["attempts"]==attempts and trace["totals"]["opportunities"]==1
    assert trace["totals"]["confirmed"]==attempts
    if arm is None:
        assert run(old,initial,trace=False,policy=False)[0]==sim
    distant=episode(old,135)
    assert run(old,distant,arm=arm,policy=False)[3]["totals"]["attempts"]==0


def test_entry_cost_and_exclusive_cooldown_without_expanding_window(old):
    initial=episode(old)
    ctx=SimulationContext.from_initial_state(initial)
    defender=ctx.combatants_by_id["student"]
    defender.stamina=9
    assert not enter_dodge(context=ctx,actor=defender) and not ctx.events
    defender.stamina=10
    assert enter_dodge(context=ctx,actor=defender)
    assert defender.stamina==4 and ctx.events[-1].payload["reason"]=="dodge_attempt"
    assert (defender.dodge_until_tick,defender.dodge_cooldown_until_tick)==(2,12)
    # Independent cooldown probe with the unmodified starting budget.
    ctx=SimulationContext.from_initial_state(initial)
    defender=ctx.combatants_by_id["student"]
    assert enter_dodge(context=ctx,actor=defender)
    assert not can_dodge(defender,11) and can_dodge(defender,12)
    assert (rules.GUARD_MIN_STAMINA,rules.DODGE_ATTEMPT_COST,rules.DODGE_WINDOW_TICKS,rules.DODGE_COOLDOWN_TICKS)==(10,6,2,12)


def test_same_fixed_contact_inside_and_at_exclusive_end(old):
    # Resolver-only boundary check. No forced hit, altered odds, manual stamina
    # refund or extra roll. The full episode's natural activation is tested above.
    initial=episode(old)
    outcomes=[]
    for when in (None,2,3,4):
        ctx=SimulationContext.from_initial_state(initial)
        target,source=ctx.combatants_by_id["student"],ctx.combatants_by_id["coach"]
        if when is not None:
            ctx.current_tick=when
            assert enter_dodge(context=ctx,actor=target)
        ctx.current_tick=4
        ctx.perception_runtime.update_all(ctx)
        outcomes.append(resolve_direct_damage(context=ctx,source=source,target=target,
            raw_power=source.snapshot.attack_power,attack_type="basic",hit_location_variant="hook"))
    assert len({r.hit_roll for r in outcomes})==1
    assert [r.outcome for r in outcomes]==["hit","hit","dodge","dodge"]
    assert outcomes[0].hit_chance==outcomes[1].hit_chance>outcomes[2].hit_chance==outcomes[3].hit_chance
