"""Authoritative initiative and bounded continuation contracts."""
import copy
import pytest
from app.services.combat_v2 import chain_config as C
from app.services.combat_v2.chain_runtime import advance_momentum, choose_chain, clear_chain, grant_initiative, preview_chain, record_outcome
from app.services.combat_v2.attack_variant_runtime import BasicAttackVariant, preview_basic_attack_variant
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost
from app.services.combat_v2.effect_runtime import can_basic_attack
from app.services.combat_v2.parry_runtime import start_parry
from app.services.combat_v2.recovery_runtime import observe_recoveries, evaluate_punish
from tests.test_combat_v2_impact import impact_context


def window(variant="jab",outcome="hit"):
    c,a,b=impact_context()
    a.visible_target_ids={"b0"};b.visible_target_ids={"a0"};b.facing_deg=180
    a.stamina=b.stamina=100
    a.chain_depth=1;a.last_basic_attack_variant=variant;a.attack_phase="recovery";a.attack_recovery_until_tick=6;a.next_basic_attack_tick=8;a.attack_start_seq=5
    c.current_tick=1
    record_outcome(c,a,b,outcome)
    c.current_tick=2
    return c,a,b,CombatV2SimulationKernel()

@pytest.mark.parametrize("variant,outcome,expected",[("jab","hit",["jab","cross","hook"]),("cross","hit",["hook"]),("jab","block",["jab","cross"]),("cross","block",[]),("jab","miss",[]),("jab","dodge",[]),("jab","perfect_block",[]),("jab","parried",[]),("hook","hit",[]),("heavy","hit",[]),("counter_punch","hit",[]),("tired_light","hit",[])])
def test_outcome_and_transition_table(variant,outcome,expected):
    c,a,b,k=window(variant,outcome)
    assert preview_chain(c,a)["chain_candidates"]==expected
    assert a.attack_recovery_until_tick==6

@pytest.mark.parametrize("variant",["jab","cross","hook"])
def test_authorized_followup_owns_cost_startup_active_recovery(variant):
    c,a,b,k=window();before=a.stamina
    assert not can_basic_attack(a,c.current_tick)
    k._resolve_basic_attack(c,a,b,schedule_startup=True,chain_variant=variant)
    p=a.pending_basic_attack
    assert p and p["authorized_chain_transition"] and p["chain_depth"]==2
    assert p["previous_recovery_until_tick"]==6 and p["chain_from_attack_seq"]==5
    assert a.stamina==before-basic_attack_stamina_cost(variant)
    assert a.attack_active_tick==c.current_tick+p["startup_ticks"]>c.current_tick
    assert a.attack_recovery_until_tick==a.attack_active_tick+1+p["recovery_ticks"]
    assert a.chain_window_until_tick==0

@pytest.mark.parametrize("invalid",["low_stamina","max_depth","death","target_death","down","target_down","stun","root","guard","dodge","cast","parry","stagger","hidden","range","counter","expired","illegal_variant","same_tick"])
def test_initiative_never_bypasses_chain_legality(invalid):
    c,a,b,k=window();grant_initiative(c,a,b,"parry")
    if invalid=="low_stamina":a.stamina=0
    if invalid=="max_depth":a.chain_depth=2
    if invalid=="death":a.hp=0
    if invalid=="target_death":b.hp=0
    if invalid=="down":a.is_downed=True
    if invalid=="target_down":b.is_downed=True
    if invalid in {"stun","root"}:a.control_state=invalid
    if invalid=="guard":a.guard_active=True
    if invalid=="dodge":a.dodge_until_tick=5
    if invalid=="cast":a.current_cast_skill_id=1
    if invalid=="parry":a.parry_recovery_until_tick=5
    if invalid=="stagger":a.hit_stagger_until_tick=5
    if invalid=="hidden":a.visible_target_ids=set()
    if invalid=="range":b.position_x_cm+=1000
    if invalid=="counter":a.counter_window_active=True;a.counter_window_expires_tick=5
    if invalid=="expired":c.current_tick=5
    if invalid=="same_tick":c.current_tick=1
    before=a.stamina
    k._resolve_basic_attack(c,a,b,schedule_startup=True,chain_variant="heavy" if invalid=="illegal_variant" else "cross")
    assert a.pending_basic_attack is None and a.stamina==before and a.attack_recovery_until_tick==6

@pytest.mark.parametrize("outcome,variant,owner,reason",[("hit","jab","a","successful_hit"),("perfect_block","jab","b","perfect_block"),("parried","jab","b","parry"),("dodge","heavy","b","successful_dodge"),("dodge","hook","b","successful_dodge")])
def test_initiative_transfer_and_expiry(outcome,variant,owner,reason):
    c,a,b,k=window(variant,outcome);actor=a if owner=="a" else b
    assert actor.initiative_reason==reason
    c.current_tick=actor.initiative_until_tick
    advance_momentum(c,actor)
    assert actor.initiative_target_id is None and actor.initiative_until_tick==0


def test_preview_is_pure_and_ai_can_decline():
    c,a,b,k=window();before=copy.deepcopy(a);seen=set()
    for seed in range(100):
        c.seed_fingerprint=str(seed)
        first=choose_chain(c,a);assert first==choose_chain(c,a)
        seen.add(first["chain_selected_variant"] is not None)
        preview_basic_attack_variant(context=c,attacker=a,target=b)
    assert seen=={True,False}
    assert a==before


def test_chain_end_exposes_recovery_without_phantom_punish_window():
    c,a,b,k=window();b.snapshot=b.snapshot.model_copy(update={"agility_base":50,"vision_base":30})
    observe_recoveries(context=c,actor=b)
    assert not b.recovery_observed
    clear_chain(a,"tactical_preference")
    observe_recoveries(context=c,actor=b)
    assert b.recovery_observed
    c.current_tick=3
    result=evaluate_punish(context=c,actor=b,target=a,line_clear=True)
    assert result["target_recovery_ticks_remaining"]==3 and result["punish_rejected_reason"]!="authorized_chain_window"


def test_followup_parry_ends_chain_and_preserves_deflected_recovery():
    c,a,b,k=window();b.snapshot=b.snapshot.model_copy(update={"agility_base":50,"vision_base":30})
    k._resolve_basic_attack(c,a,b,schedule_startup=True,chain_variant="hook")
    c.current_tick=4
    assert start_parry(context=c,actor=b,source=a)
    c.current_tick=a.attack_active_tick;k._advance_basic_attack(context=c,attacker=a)
    assert a.last_basic_attack_outcome=="parried" and not a.chain_window_until_tick
    assert b.initiative_reason=="parry" and a.attack_recovery_until_tick>=c.current_tick+6
    assert not any(e.event_type.value=="DAMAGE" for e in c.events)

@pytest.mark.parametrize("roll,expected",[(.01,"hit"),(.999,"miss"),(.96,"dodge")])
def test_followup_uses_ordinary_resolver(monkeypatch,roll,expected):
    c,a,b,k=window();k._resolve_basic_attack(c,a,b,schedule_startup=True,chain_variant="jab")
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",lambda **kw:roll if kw["roll_kind"]=="hit" else .99)
    c.current_tick=a.attack_active_tick;k._advance_basic_attack(context=c,attacker=a)
    assert a.last_basic_attack_outcome==expected
    assert a.chain_depth==2 and a.chain_window_until_tick==0
    assert not can_basic_attack(a,c.current_tick)


def test_liveness_bound_and_repeated_event_trace_stream():
    c,a,b,k=window()
    from scripts.audit_defense_matrix import fixture
    state=fixture("fast_vs_fast","chain-repeat")
    first=k.run_battle(state,enable_decision_trace=True)
    second=CombatV2SimulationKernel().run_battle(state,enable_decision_trace=True)
    assert first.model_dump(mode="json",exclude={"decision_trace"})==second.model_dump(mode="json",exclude={"decision_trace"})
    assert first.decision_trace.to_dict()==second.decision_trace.to_dict()
    for event in first.events:
        if event.event_type.value=="ATTACK_START":assert event.payload.get("chain_depth",0)<=C.MAX_CHAIN_DEPTH

@pytest.mark.parametrize("perfect",[False,True])
def test_followup_can_be_normally_or_perfectly_blocked(monkeypatch,perfect):
    c,a,b,k=window();k._resolve_basic_attack(c,a,b,schedule_startup=True,chain_variant="cross")
    c.current_tick=a.attack_active_tick
    b.guard_active=True;b.guard_started_tick=c.current_tick if perfect else c.current_tick-2;b.guard_until_tick=c.current_tick+5
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",lambda **kw:.01 if kw["roll_kind"]=="hit" else .99)
    k._advance_basic_attack(context=c,attacker=a)
    assert a.last_basic_attack_outcome==("perfect_block" if perfect else "block")
    assert not a.chain_window_until_tick and a.attack_recovery_until_tick>c.current_tick
    if perfect:assert b.initiative_reason=="perfect_block" and b.counter_window_active

@pytest.mark.parametrize("ending",["knockdown","death","expiry"])
def test_open_window_cannot_survive_terminal_or_expired_state(ending):
    c,a,b,k=window()
    if ending=="knockdown":b.is_downed=True
    if ending=="death":b.hp=0
    if ending=="expiry":c.current_tick=a.chain_window_until_tick
    advance_momentum(c,a)
    assert not a.chain_window_until_tick


def test_guard_break_grants_initiative_without_free_recovery(monkeypatch):
    c,a,b,k=window();k._resolve_basic_attack(c,a,b,schedule_startup=True,chain_variant="cross")
    c.current_tick=a.attack_active_tick;b.guard_active=True;b.guard_started_tick=0;b.guard_until_tick=20;b.posture_current=1
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",lambda **kw:.01 if kw["roll_kind"]=="hit" else .99)
    k._advance_basic_attack(context=c,attacker=a)
    assert a.initiative_reason=="guard_break" and not a.chain_window_until_tick
    assert a.attack_recovery_until_tick>c.current_tick
