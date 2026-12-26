"""Small rule-level tests. No SQL, worker, mock rewards, or controller injection."""
from __future__ import annotations

import os
import secrets
import pytest

os.environ.setdefault("APP_ENV","testing")
os.environ.setdefault("DATABASE_URL","postgresql+asyncpg://offline@127.0.0.1:1/disabled_test")
os.environ.setdefault("JWT_SECRET_KEY",secrets.token_hex(32))

from app.services.arena_policy import VERSION, _binding
from app.services.combat_v2.arena_tactics import ArenaTactics, EXPOSURE_TICKS
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.guard_runtime import choose_active_defense
from app.services.combat_v2.parry_runtime import reaction_delay
from app.services.combat_v2.footprint_navigation import blocked,blocked_by_actors
from tests.stage_arena_ai_matrix import fixture,run,kind,digest


def context(case="duel-even"):
    initial=fixture(case,tight=True)
    ctx=SimulationContext.from_initial_state(initial)
    ctx.arena_tactics=ArenaTactics(ctx)
    ctx.perception_runtime.update_all(ctx)
    ctx.arena_tactics.observe(ctx)
    return ctx,ctx.alive_combatants("a")[0],ctx.alive_combatants("b")[0]


def forecast(case="duel-even"):
    ctx,a,b=context(case)
    kernel=CombatV2SimulationKernel()
    kernel._resolve_basic_attack(ctx,b,a,schedule_startup=True)
    assert b.pending_basic_attack and b.attack_active_tick==4
    a.next_basic_attack_tick=5
    ctx.current_tick=1
    ctx.perception_runtime.update_all(ctx)
    ctx.arena_tactics.observe(ctx)
    choose_active_defense(context=ctx,actor=a)
    assert not a.guard_active and a.parry_target_id is None
    return ctx,a,b,kernel


def advance(ctx,a,tick):
    ctx.current_tick=tick
    ctx.perception_runtime.update_all(ctx)
    ctx.arena_tactics.observe(ctx)
    choose_active_defense(context=ctx,actor=a)


def test_same_observations_hide_enemy_order_and_current_hidden_state():
    ctx,a,b=context("team-exposed")
    visible=set(a.visible_target_ids)
    assert b.snapshot.combatant_id in visible
    def target():
        return ctx.arena_tactics.target(ctx,a,None,"attack").snapshot.combatant_id
    before=target()
    b.snapshot=b.snapshot.model_copy(update={"order_primary_action":"hold","order_primary_target":"not-visible",
                                           "order_stance":"defense","team_directive":{"priority_target":9999}})
    ctx.arena_tactics=ArenaTactics(ctx)
    assert target()==before
    hidden=ctx.combatants_by_id[before]
    a.visible_target_ids.remove(before)
    assert target()!=before
    ctx.arena_tactics=ArenaTactics(ctx)
    alt=target()
    hidden.hp=1
    hidden.position_x_cm=a.position_x_cm
    hidden.position_z_cm=a.position_z_cm
    ctx.arena_tactics=ArenaTactics(ctx)
    assert target()==alt


def test_replan_from_visible_ally_threat_then_elimination():
    ctx,a,b=context("team-exposed")
    ally=ctx.alive_combatants("a")[1]
    helper_threat=ctx.alive_combatants("b")[1]
    ally.position_x_cm=-40
    ally.position_z_cm=a.position_z_cm+85
    helper_threat.position_x_cm=65
    helper_threat.position_z_cm=a.position_z_cm+80
    b.position_z_cm=a.position_z_cm-65
    a.position_x_cm=-25
    # Compare equally reachable contacts; a real attack, not a target lock,
    # supplies the team signal.
    kernel=CombatV2SimulationKernel()
    kernel._resolve_basic_attack(ctx,helper_threat,ally,schedule_startup=True)
    ctx.current_tick=1
    ctx.perception_runtime.update_all(ctx)
    ctx.arena_tactics.observe(ctx)
    assert ctx.arena_tactics.cover(ctx,a,helper_threat) is None
    ctx.current_tick+=reaction_delay(a)
    assert ctx.arena_tactics.cover(ctx,a,helper_threat) is ally
    assert ctx.arena_tactics.target(ctx,a,None,"attack") is helper_threat
    helper_threat.hp=0
    assert ctx.arena_tactics.target(ctx,a,None,"attack") is not helper_threat
    ally.hp=0
    assert ctx.arena_tactics.cover(ctx,a,helper_threat) is None


def test_memory_counts_distinct_exchanges_decays_and_resets():
    ctx,a,b=context()
    policy=ctx.arena_tactics
    state=policy.plans[a.snapshot.combatant_id]
    policy.damage(a,2,7,"hit")
    policy.damage(a,2,7,"hit")
    policy.damage(a,5,0,"perfect_block")
    assert not state.exposed(6)
    policy.damage(a,10,7,"hit")
    assert state.exposed(11)
    assert state.expire(3+EXPOSURE_TICKS) and not state.exposed(3+EXPOSURE_TICKS)
    assert not state.expire(4+EXPOSURE_TICKS)
    assert not ArenaTactics(ctx).plans[a.snapshot.combatant_id].impacts


def test_guard_changes_with_order_and_memory_and_pays_once():
    rows=[]
    for case,hits in (("duel-even",()),("duel-order-defense",()),("duel-even",(-18,-6))):
        ctx,a,b,k=forecast(case)
        for t in hits:ctx.arena_tactics.damage(a,t,7,"hit")
        before=a.stamina
        advance(ctx,a,1+reaction_delay(a))
        starts=[e for e in ctx.events if kind(e)=="GUARD_ENTER"]
        costs=[e for e in ctx.events if e.payload.get("reason")=="guard_enter"]
        assert len(starts)==len(costs)==int(a.guard_active)
        if starts:
            assert before-a.stamina==3
            assert starts[0].payload["arena_tactic"]["attack_seq"]==b.attack_start_seq
            rows.append(starts[0].payload["arena_tactic"]["reason"])
        else:rows.append(None)
    assert rows==[None,"cover_threat","adapt_guard"]


@pytest.mark.parametrize("reason",["stamina","cooldown","committed","late","hidden"])
def test_failed_gate_cannot_pay_or_cancel_previous_action(reason):
    ctx,a,b,k=forecast("duel-order-defense")
    if reason=="stamina":a.stamina=1
    elif reason=="cooldown":a.guard_lockout_until_tick=40
    elif reason=="committed":
        a.attack_recovery_until_tick=40
        a.attack_phase="recovery"
    elif reason=="hidden":
        a.visible_target_ids=[]
    before=a.stamina
    ctx.current_tick=6 if reason=="late" else 4
    choose_active_defense(context=ctx,actor=a)
    assert a.stamina==before and not a.guard_active
    assert a.parry_target_id is None and a.dodge_until_tick==0
    if reason=="committed":assert a.attack_recovery_until_tick==40


def test_fresh_trace_and_rebuilt_prefix_are_identical():
    x=fixture("duel-even",tight=True)
    legacy=run(x,active=False,limit=30)
    first=run(x,limit=30)
    replayed=run(x,trace=True,limit=30)
    short=run(x,limit=12)
    public=lambda r:r.model_dump(mode="json",exclude={"decision_trace"})
    assert digest(public(first))==digest(public(replayed))
    prefix=[e for e in short.events if e.tick<12]
    assert len(prefix)>4 and first.events[:len(prefix)]==prefix
    assert any(e.payload.get("arena_tactic",{}).get("version")==VERSION for e in first.events)
    assert not any(e.payload.get("arena_tactic") for e in legacy.events)
    assert public(legacy)==public(run(x,active=False,limit=30))


def test_invalid_selection_rejected_before_battle():
    state=fixture(tight=True)
    k=CombatV2SimulationKernel(max_ticks=1)
    k.arena_policy=dict(_binding(state,state.mode),digest="bad")
    with pytest.raises(ValueError):k.run_battle(state)


def test_stalled_path_uses_bounded_validated_detour():
    ctx,a,b=context()
    p=ctx.arena_tactics
    pos=(a.position_x_cm,a.position_z_cm)
    result=p.sidestep(ctx,a,{"x":b.position_x_cm,"z":b.position_z_cm},*pos,30)
    assert result and result!=pos
    origin=dict(x=pos[0],z=pos[1])
    target=dict(x=result[0],z=result[1])
    radius=a.snapshot.occupancy_radius_cm
    assert not blocked(ctx.arena_runtime,origin,target,radius)
    assert not blocked_by_actors(ctx,origin,target,radius,a.snapshot.combatant_id)
    assert sum((u-v)**2 for u,v in zip(pos,result))<=30**2

def test_observed_parry_has_its_own_delay_and_resolves_only_at_contact():
    from app.services.combat_v2.parry_runtime import choose_parry
    ctx,a,b,k=forecast()
    a.next_basic_attack_tick=18
    assert b.attack_active_tick==4
    before=a.stamina
    ctx.current_tick=2
    choose_parry(context=ctx,actor=a)
    assert a.stamina==before
    advance(ctx,a,3)
    choose_parry(context=ctx,actor=a)
    assert a.parry_target_id==b.snapshot.combatant_id and a.stamina<before
    assert not any(kind(e)=="PARRY" for e in ctx.events)
    ctx.current_tick=4
    k._advance_basic_attack(context=ctx,attacker=b)
    outcome=[e for e in ctx.events if kind(e)=="PARRY"]
    assert len(outcome)==1
    assert outcome[0].payload["arena_tactic"]["reason"]=="parry_window"


def test_charge_dodge_with_low_posture_and_no_extra_action():
    ctx,a,b,k=forecast("duel-order-defense")
    a.posture_current=14
    amount=a.stamina
    advance(ctx,a,4)
    paid=[e for e in ctx.events if e.payload.get("reason")=="dodge_attempt"]
    assert len(paid)==1 and amount-a.stamina==paid[0].payload["amount"]
    assert paid[0].payload["arena_tactic"]["reason"]=="evade_pressure"
    choose_active_defense(context=ctx,actor=a)
    assert len([e for e in ctx.events if e.payload.get("reason")=="dodge_attempt"])==1


def test_pressure_memory_cannot_be_forged_by_same_tick_and_fades():
    ctx,a,b,k=forecast()
    tactics=ctx.arena_tactics
    tactics.damage(a,-10,5,"hit")
    tactics.damage(a,-5,7,"hit")
    advance(ctx,a,4)
    assert a.guard_active
    plan=tactics.plans[a.snapshot.combatant_id]
    assert plan.adapted
    ctx.current_tick=EXPOSURE_TICKS+1
    tactics.observe(ctx)
    assert not plan.adapted and not plan.impacts
    assert tactics.attack(ctx,a,b)["reason"]=="resume_pressure"
    assert tactics.attack(ctx,a,b)["reason"]=="press"


def test_protector_may_end_a_costly_chain_without_creating_free_guard():
    ctx,a,b=context("duel-order-defense")
    a.stamina=12
    a.hp//=3
    assert ctx.arena_tactics.exit_chain(ctx,a,[6,9])
    assert not a.guard_active and a.stamina==12
    a.stamina=40
    assert not ctx.arena_tactics.exit_chain(ctx,a,[6,9])

def test_canonical_replay_contains_only_public_event_cues():
    from tests.stage_arena_ai_matrix import replay_document
    x=fixture("duel-even",tight=True)
    sim=run(x,limit=20)
    doc=replay_document(x,sim)
    assert doc['manifest']['summary']['total_events']==len(sim.events)
    assert doc['manifest']['summary']['winner_team']==sim.winner_team
    assert doc['checkpoints'][0]['seq_after']==0
    assert doc['checkpoints'][-1]['seq_after']==len(sim.events)
    allowed={'version','reason','ally_id','source_id','attack_seq'}
    cues=[e['payload']['arena_tactic'] for e in doc['events'] if 'arena_tactic' in e['payload']]
    assert cues and all(set(cue)<=allowed and cue['version']==VERSION for cue in cues)

def congestion():
    ctx, actor, enemy = context("team-exposed")
    opponents = ctx.alive_combatants("b")
    friends = ctx.alive_combatants("a")[1:]
    for i, member in enumerate([*opponents, *friends]):
        member.position_x_cm, member.position_z_cm = -1300 + i * 120, 690
    actor.position_x_cm, actor.position_z_cm = 0, 0
    enemy.position_x_cm, enemy.position_z_cm = 340, 0
    other = opponents[1]
    other.position_x_cm, other.position_z_cm = 370, 85
    for member, sign in zip(friends[:3], (0, 1, -1)):
        clearance = actor.snapshot.occupancy_radius_cm + member.snapshot.occupancy_radius_cm
        member.position_x_cm = 0 if sign else clearance
        member.position_z_cm = sign * (clearance + 25)
    actor.visible_target_ids = [enemy.snapshot.combatant_id, other.snapshot.combatant_id]
    actor.current_target_id = enemy.snapshot.combatant_id
    policy=ctx.arena_tactics=ArenaTactics(ctx,route_memory=True)
    plan=policy.plans[actor.snapshot.combatant_id]
    plan.target=actor.current_target_id
    plan.stuck=3
    return ctx,actor,enemy,other,policy,plan


def test_repeated_obstructed_alternatives_do_not_cause_stationary_retargeting():
    ctx,actor,enemy,other,policy,plan=congestion()
    for tick in range(12):
        ctx.current_tick=tick
        assert policy.target(ctx,actor,enemy,"attack") is enemy
    assert not plan.switches and plan.stuck==3 and plan.probe_after>ctx.current_tick
    # A newly actionable contact should not wait for the probe cooldown.
    other.position_x_cm,other.position_z_cm=-100,0
    assert policy.target(ctx,actor,enemy,"attack") is other
    other.hp=0
    assert policy.target(ctx,actor,other,"attack") is enemy


def test_alternate_legal_foothold_requires_a_sweep_and_preserves_no_progress_memory():
    ctx,actor,enemy,other,policy,plan=congestion()
    other.position_x_cm,other.position_z_cm=-200,0
    result=policy.target(ctx,actor,enemy,"attack")
    assert result is other and plan.stuck==3
    assert actor.position_x_cm==actor.position_z_cm==0


def test_short_lateral_egress_respects_radius_and_frozen_policy():
    ctx,actor,enemy,other,policy,plan=congestion()
    desired={"x":340,"z":0}
    old=ArenaTactics(ctx)
    old.plans[actor.snapshot.combatant_id].stuck=3
    assert old.sidestep(ctx,actor,desired,0,0,40) is None
    step=policy.sidestep(ctx,actor,desired,0,0,40)
    assert step and step[0]==0 and 0<abs(step[1])<=20
    assert not blocked_by_actors(ctx,dict(x=0,z=0),dict(x=step[0],z=step[1]),
                                 actor.snapshot.occupancy_radius_cm,actor.snapshot.combatant_id)


def test_pinned_previous_digest_does_not_opt_in_via_process_settings(monkeypatch):
    from app.services.arena_policy import DIGEST, PREVIOUS_DIGEST
    monkeypatch.setenv("ARENA_TACTICAL_POLICY","legacy")
    assert PREVIOUS_DIGEST!=DIGEST
    for case in ("duel-even","team-exposed"):
        initial=fixture(case,tight=True)
        for digest_value in (PREVIOUS_DIGEST,DIGEST):
            k=CombatV2SimulationKernel(max_ticks=1)
            k.arena_policy=dict(_binding(initial,initial.mode),digest=digest_value)
            observed=[]
            original=k._process_tick
            def record(context):
                observed.append(context.arena_tactics.route_memory)
                return original(context)
            k._process_tick=record
            k.run_battle(initial)
            assert observed==[case=="team-exposed" and digest_value==DIGEST]
