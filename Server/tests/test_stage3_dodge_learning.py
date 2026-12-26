"""Pure deterministic decision probes. No score fitting against held-out outcomes."""
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace
import pytest

from app.services.combat_v2.dodge_learning import protocol, run_block, drill_initial, episode, _report
from app.services.combat_v2.dodge_policy import DodgeLedger, choose, validate_policy, digest
from app.services.combat_v2.guard_runtime import can_dodge
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.observation import CombatObservation
from app.services.combat_v2.stamina_runtime import movement_stamina_cost, spend_stamina

OUT = Path(__file__).resolve().parents[2] / "artifacts/stage3-20261219"


@pytest.fixture(scope="module")
def proof():
    folder = OUT / "learning-evaluation-1"
    result = json.loads((folder/"result.json").read_text(encoding="utf-8"))
    frozen = json.loads((folder/"protocol.json").read_text(encoding="utf-8"))
    sealed = json.loads((folder/"candidate.json").read_text(encoding="utf-8"))
    hero = json.loads((OUT/"learn-hero.json").read_text(encoding="utf-8"))
    assert frozen["frozen"] == protocol() and frozen["sha256"] == digest(protocol())
    assert frozen["snapshot_sha256"] == digest(hero)
    assert sealed["sha256"] == result["candidate"]["checksum"]
    assert sealed["consumed"] == protocol()["train"]+protocol()["selection"]
    return hero,result


def test_protocol_and_statistical_gate(proof):
    hero,data = proof
    rows=data["rows"]
    earlier=data["candidate"]
    assert validate_policy(earlier,hero["hero_id"])
    assert earlier["training_digest"] == digest(rows[:protocol()["train"]])
    assert len({r["seed"] for r in rows})==len(rows)
    assert len({r["battle_uuid"] for r in rows})==len(rows)
    assert len({(r["family"],r["split"]) for r in rows}) == len({r["family"] for r in rows})==3
    assert _report(rows,earlier,protocol()) == data["report"]
    assert data["report"]["promoted"] and data["report"]["before"]["success_rate"] is None
    for target in ("base","rule"):
        measured = data["report"]["paired"][target]
        assert measured["n"] == data["report"]["opportunities"]
        assert measured["ci95"][0] <= measured["mean"] <= measured["ci95"][1]
    # A parent copy re-evaluated instead of improvement cannot promote.
    loss=deepcopy(rows)
    for row in loss:
        if row["split"]=="sealed":
            row["after"]=deepcopy(row["base"])
    rejected=_report(loss,earlier,protocol())
    assert rejected["delivered"] and not rejected["promoted"] and rejected["reason"]=="regression"
    for row in loss:
        if row["split"]=="sealed":
            row["after"]=deepcopy(row["rule"])
    tie=_report(loss,earlier,protocol())
    assert tie["delivered"] and not tie["promoted"] and tie["reason"]=="no_benefit"
    for row in loss:
        if row["split"]=="sealed":
            row["valid"]=False
    missing=_report(loss,earlier,protocol())
    assert not missing["delivered"] and not missing["promoted"] and missing["mastery"]==0


def test_resume_cannot_mutate_sealed_candidate_or_reuse_different_hero(proof):
    hero,data=proof
    p=protocol()
    state=dict(binding=digest([hero,hero["hero_id"],digest(p)]),rows=data["rows"][:128],next_block=16,
               complete=False,candidate=deepcopy(data["candidate"]),seal=data["candidate"]["checksum"])
    state['candidate']['parameters']["hook"]["score"] += 1
    with pytest.raises(ValueError,match="NOT_SEALED"):
        run_block(hero,hero["hero_id"],p,state)
    with pytest.raises(ValueError,match="BINDING"):
        run_block(hero,hero["hero_id"]+1,p,state)
    with pytest.raises(ValueError,match="CONTINUATION"):
        run_block({**hero,"speed_base":hero["speed_base"]+1},hero["hero_id"],p,state)


def test_same_contact_decisions_reproduce_and_do_not_depend_on_diagnostic_tail(proof):
    hero,data=proof
    candidate=data["candidate"]
    i=next(i for i,row in enumerate(data["rows"]) if row.get("after",{}).get("confirmed"))
    initial=drill_initial(hero,protocol()["episodes"][i])
    before=episode(initial,"baseline")
    after=episode(initial,"candidate",candidate)
    other=episode(initial,"candidate",candidate,trace_cap=1)
    assert other["truncated"] and other["detail"]==after["detail"] and other["event_digest"]==after["event_digest"]
    assert before==episode(initial,"baseline")
    assert before["attempts"]==0 and before["detail"]["outcome"]["event"]=="DAMAGE"
    example=after["detail"]
    assert after["confirmed"]==1 and example["outcome"]["event"]=="DODGE"
    assert example["start"]["reason"]=="dodge_attempt" and example["start"]["cost"]==6
    assert example["observed_tick"] + example["reaction_delay"] <= example["decision_tick"]
    assert example["start"]["tick"]<=example["outcome"]["tick"]<example["start"]["until_exclusive"]
    assert set(example["view"])=={"variant","in_reach","ticks_to_contact","reserve"}
    assert choose(candidate,example["view"])
    assert not choose(candidate,{**example["view"],"ticks_to_contact":2})
    assert not choose(candidate,{**example["view"],"variant":"unseen"})
    assert not choose(candidate,{**example["view"],"reserve":False})
    assert all(not validate_policy({**candidate,key:value},hero["hero_id"]) for key,value in
               (("semantic_major",2),("checksum","0"*64),("ruleset","raid_full_hero_v2"),("hero_id",2)))


def test_jab_cost_noncausal_evasion_and_false_credit(proof):
    _,data=proof
    paid=[r["after"] for r in data["rows"] if r.get("after",{}).get("attempts")]
    assert any(not r["confirmed"] and r["detail"]["outcome"]["event"]=="MISS" for r in paid)
    assert any(not r["confirmed"] and r["detail"]["outcome"]["event"]=="DAMAGE" for r in paid)
    assert all(not r["confirmed"] for r in (v["base"] for v in data["rows"]))
    assert all(not r["after"]["attempts"] for r in data["rows"] if r["split"]=="sealed" and r["pattern"]=="outside")
    # Same cost is not the same effect. Neither unrelated identity gets credit.
    ledger=DodgeLedger({1:data["candidate"]})
    actor=SimpleNamespace(snapshot=SimpleNamespace(hero_id=1,combatant_id="student"),dodge_until_tick=6)
    ledger.pending[1]=dict(attack_seq=4,source="coach",target="student",active_tick=4,start=None,outcome=None)
    event=SimpleNamespace(event_type="STAMINA_SPENT",actor_combatant_id="student",tick=4,
                          payload={"reason":"basic_attack_jab","amount":6},seq=8)
    ledger.started(actor,4,[event])
    assert not ledger.pending[1]["start"] and ledger.totals["1"]["attempts"]==0
    event.event_type="DODGE";event.actor_combatant_id="third";event.target_ids=["student"]
    ledger.resolved(attack_seq=4,event=event,source=None,target=actor,resolution=None)
    event.actor_combatant_id="coach"
    ledger.resolved(attack_seq=5,event=event,source=None,target=actor,resolution=None)
    assert ledger.pending[1]["outcome"] is None and ledger.totals["1"]["confirmed"]==0


@pytest.mark.parametrize("reason",["stamina","cooldown","guard","parry","control","order","hidden"])
def test_legality_and_fresh_perception_before_commit(proof,reason):
    from app.services.combat_v2.guard_runtime import choose_active_defense
    hero,data=proof
    i=next(i for i,r in enumerate(data["rows"]) if r.get("after",{}).get("confirmed"))
    initial=drill_initial(hero,protocol()["episodes"][i])
    ctx=SimulationContext.from_initial_state(initial)
    actor,bot=ctx.combatants_by_id["student"],ctx.combatants_by_id["coach"]
    kernel=CombatV2SimulationKernel()
    ctx.dodge_ledger=DodgeLedger({hero["hero_id"]:data["candidate"]})
    ctx.perception_runtime.update_all(ctx)
    kernel._resolve_basic_attack(ctx,bot,actor,schedule_startup=True)
    ctx.current_tick=1
    ctx.perception_runtime.update_all(ctx)
    choose_active_defense(context=ctx,actor=actor)
    ctx.current_tick=4
    if reason=="stamina": actor.stamina=9
    elif reason=="cooldown": actor.dodge_cooldown_until_tick=8
    elif reason=="guard": actor.guard_active=True
    elif reason=="parry": actor.parry_target_id="coach"
    elif reason=="control": actor.control_state="stun"
    elif reason=="order": actor.snapshot=actor.snapshot.model_copy(update={"order_reactive_trigger":"guard"})
    if reason!="hidden": ctx.perception_runtime.update_all(ctx)
    if reason not in ("hidden","order"):
        assert not can_dodge(actor,4)
    choose_active_defense(context=ctx, actor=actor)
    assert ctx.dodge_ledger.finish()[str(hero["hero_id"])]["attempts"]==0


def test_actual_whiff_after_legal_retreat_never_awards_credit(proof):
    hero,data=proof
    i=next(i for i,r in enumerate(data["rows"]) if r.get("after",{}).get("confirmed"))
    initial=drill_initial(hero,protocol()["episodes"][i])
    ctx=SimulationContext.from_initial_state(initial)
    actor,bot=ctx.combatants_by_id["student"],ctx.combatants_by_id["coach"]
    kernel=CombatV2SimulationKernel()
    ctx.dodge_ledger=DodgeLedger({hero["hero_id"]:data["candidate"]})
    ctx.observation=CombatObservation()
    ctx.perception_runtime.update_all(ctx)
    kernel._resolve_basic_attack(ctx,bot,actor,schedule_startup=True)
    assert bot.pending_basic_attack
    from app.services.combat_v2.guard_runtime import choose_active_defense
    for tick in range(1,5):
        ctx.current_tick=tick
        if tick==2:
            delta=30 if actor.position_z_cm>bot.position_z_cm else -30
            x,z,_=kernel._legalize_movement_segment(context=ctx,old_x=actor.position_x_cm,old_z=actor.position_z_cm,
                new_x=actor.position_x_cm,new_z=actor.position_z_cm+delta,radius_cm=actor.snapshot.occupancy_radius_cm,
                actor_id="student")
            assert abs(z-actor.position_z_cm)==30 and 30<=actor.snapshot.move_speed_cm_per_tick
            spend_stamina(context=ctx,combatant=actor,amount=movement_stamina_cost(30),reason="move_retreat")
            actor.position_x_cm,actor.position_z_cm=x,z
        ctx.perception_runtime.update_all(ctx)
        choose_active_defense(context=ctx,actor=actor)
        kernel._advance_basic_attack(context=ctx,attacker=bot)
    assert any(e.payload.get("reason")=="target_left_contact" for e in ctx.events)
    assert ctx.dodge_ledger.finish()["1"]["confirmed"]==0
