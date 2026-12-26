"""Tactical injury preferences cannot replace legality or combat authority."""
import copy
from types import SimpleNamespace
import pytest
from app.services.combat_v2 import injury_ai_config as C
from app.services.combat_v2.injury_ai_runtime import modifiers, willingness, comparison, light_variant, prefer_movement_hold
from tests.test_combat_v2_impact import impact_context


@pytest.mark.parametrize("zone,key",[("HEAD","head_injury_weight"),("TORSO","torso_injury_weight"),("ARMS","arm_injury_weight"),("LEGS","leg_injury_weight")])
def test_severity_strength_is_strictly_ordered(zone,key):
    c,a,b=impact_context();values=[]
    for severity in ("NONE","MINOR","MODERATE","SEVERE"):
        a.injuries={zone:severity};values.append(modifiers(a)[key])
    assert values==[0,.04,.08,.12]


@pytest.mark.parametrize("severity",["MINOR","MODERATE","SEVERE"])
def test_head_reduces_risky_parry_increases_guard_without_zero(severity):
    c,a,b=impact_context();a.injuries["HEAD"]=severity
    assert 0<willingness(a,"parry",.4,C.PARRY_MAX)<.4
    assert .4<willingness(a,"guard",.4,C.GUARD_MAX)<1
    assert modifiers(a)["perfect_block"]<0


@pytest.mark.parametrize("zone",["ARMS","TORSO"])
@pytest.mark.parametrize("severity",["MINOR","MODERATE","SEVERE"])
def test_arm_torso_conserve_chain_and_expensive_offense(zone,severity):
    c,a,b=impact_context();a.injuries[zone]=severity;a.stamina=a.snapshot.stamina_base*.35
    assert .05<=willingness(a,"chain",.6,C.CHAIN_MAX)<.6
    assert modifiers(a)["light_attack"]>0


def test_torso_observes_stamina_without_mutating_regen():
    c,a,b=impact_context();a.injuries["TORSO"]="MODERATE"
    a.stamina=a.snapshot.stamina_base;fresh=modifiers(a)
    a.stamina=a.snapshot.stamina_base*.2;before=copy.deepcopy(a);tired=modifiers(a)
    assert tired["chain"]<fresh["chain"] and tired["guard"]<fresh["guard"]
    assert a==before


@pytest.mark.parametrize("zone",["HEAD","TORSO","ARMS","LEGS"])
def test_healthy_weights_preserve_existing_choices_and_bounds(zone):
    c,a,b=impact_context()
    for category in ("chain","parry","guard","punish"):
        assert willingness(a,category,0,1)==0
        assert willingness(a,category,.75,1)==.75
    assert comparison(a,"guard","guard","guard","injury_safer_defense")["injury_reason"] is None


def test_shadow_comparison_never_claims_unchanged_choice_was_caused():
    c,a,b=impact_context();a.injuries["HEAD"]="SEVERE"
    p=comparison(a,"parry","parry","parry","injury_safer_defense",baseline_weight=.4,actual_weight=.28)
    assert p["injury_affected_parry_willingness"] and not p["injury_changed_decision"] and p["injury_reason"] is None
    q=comparison(a,"parry","parry","normal_attack","injury_safer_defense",baseline_weight=.4,actual_weight=.28)
    assert q["injury_changed_decision"] and q["injury_reason"]=="injury_safer_defense"


def test_light_preference_is_deterministic_and_heavy_remains_possible():
    c,a,b=impact_context();a.injuries["ARMS"]="SEVERE";a.stamina=100
    found=set();before=copy.deepcopy(a)
    for tick in range(100):
        c.current_tick=tick
        result=light_variant(c,a,"heavy",["heavy","jab"])
        assert result==light_variant(c,a,"heavy",["heavy","jab"])
        found.add(result)
    assert found=={"heavy","jab"} and a==before


@pytest.mark.parametrize("intent_name",["approach","pressure","maintain_range","kite"])
def test_leg_hold_is_bounded_and_movement_remains_possible(intent_name):
    c,a,b=impact_context();a.injuries["LEGS"]="SEVERE"
    intent=SimpleNamespace(intent_type=intent_name,priority=50,reason="positioning")
    held=[]
    for tick in range(360):
        c.current_tick=tick
        if prefer_movement_hold(c,a,intent=intent,distance=100,reach=130,line_clear=True):
            held.append(tick)
            a.injury_movement_hold_tick=tick
    assert held and len(held)<=30
    assert all(y-x>=12 for x,y in zip(held,held[1:]))


@pytest.mark.parametrize("blocked",["root","stun","downed","forced","hazard","wall"])
def test_leg_preference_respects_controls_safety_and_progress(blocked):
    c,a,b=impact_context();a.injuries["LEGS"]="SEVERE"
    intent=SimpleNamespace(intent_type="approach",priority=50,reason="positioning")
    if blocked in {"root","stun"}:a.control_state=blocked
    if blocked=="downed":a.is_downed=True
    if blocked=="forced":a.forced_reengage_until_tick=1000
    if blocked=="hazard":intent.priority=100
    for tick in range(120):
        c.current_tick=tick
        assert not prefer_movement_hold(c,a,intent=intent,distance=500,reach=130,line_clear=blocked!="wall")


@pytest.mark.parametrize("category",["parry","guard","chain","punish"])
def test_all_severe_preferences_are_bounded_not_absolute(category):
    c,a,b=impact_context();a.injuries={z:"SEVERE" for z in ("HEAD","TORSO","ARMS","LEGS")};a.stamina=1
    assert .05<=willingness(a,category,.4,.9)<=.9
    assert abs(modifiers(a)[category])<=.24


@pytest.mark.parametrize("severity",["MINOR","MODERATE","SEVERE"])
def test_severe_actor_can_commit_and_resolve_legal_parry(monkeypatch,severity):
    from tests.test_combat_v2_parry import setup
    from app.services.combat_v2.parry_runtime import start_parry
    from app.services.combat_v2 import parry_config as P
    c,a,b,k=setup(monkeypatch)
    b.injuries={z:severity for z in ("HEAD","TORSO","ARMS","LEGS")}
    before=b.stamina
    assert start_parry(context=c,actor=b,source=a)
    assert b.stamina==before-P.PARRY_STAMINA_COST
    deadline=b.parry_active_until_tick
    c.current_tick=a.attack_active_tick;k._advance_basic_attack(context=c,attacker=a)
    assert any(e.event_type.value=="PARRY" for e in c.events)
    assert deadline==2+1+P.PARRY_WINDOWS["hook"]


@pytest.mark.parametrize("severity",["MINOR","MODERATE","SEVERE"])
def test_injured_actor_can_attack_and_block_without_eligibility_change(monkeypatch,severity):
    from app.services.combat_v2.guard_runtime import enter_guard
    from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
    c,a,b=impact_context();a.injuries={"ARMS":severity};b.injuries={"ARMS":severity}
    b.facing_deg=180
    assert enter_guard(context=c,actor=b)
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",lambda **kw:0 if kw["roll_kind"]=="hit" else 1)
    k=CombatV2SimulationKernel();k._resolve_basic_attack(c,a,b,schedule_startup=True)
    assert a.pending_basic_attack is not None
    c.current_tick=a.attack_active_tick;k._advance_basic_attack(context=c,attacker=a)
    assert any(e.event_type.value in {"BLOCK","PERFECT_BLOCK"} for e in c.events)


def test_legal_punish_can_be_declined_and_recovery_is_explainable():
    from tests.test_combat_v2_recovery import candidate
    from app.services.combat_v2.recovery_runtime import evaluate_punish
    found=False
    for seed in range(200):
        c,a,b=candidate();c.seed_fingerprint=str(seed);a.stamina=a.snapshot.stamina_base*.45
        a.injuries["TORSO"]="SEVERE"
        p=evaluate_punish(context=c,actor=a,target=b,line_clear=True)
        if p.get("injury_changed_decision"):
            assert p["punish_window_available"] and p["injury_shadow_action"]=="punish_attack"
            assert p["chosen_action"]=="recover_stamina" and p["injury_reason"]=="injury_conserve_stamina"
            found=True;break
    assert found


def test_punish_injury_comparison_does_not_read_enemy_trauma():
    from tests.test_combat_v2_recovery import candidate
    from app.services.combat_v2.recovery_runtime import evaluate_punish
    c,a,b=candidate();a.injuries["HEAD"]="MODERATE"
    first=evaluate_punish(context=c,actor=a,target=b,line_clear=True)
    b.zone_trauma={z:99 for z in ("HEAD","TORSO","ARMS","LEGS")};b.injuries={z:"SEVERE" for z in b.zone_trauma}
    second=evaluate_punish(context=c,actor=a,target=b,line_clear=True)
    assert first==second


@pytest.mark.parametrize("lock",["recovery","stun","root","downed"])
def test_injury_ai_never_bypasses_existing_action_locks(lock):
    from app.services.combat_v2.guard_runtime import can_guard
    from app.services.combat_v2.chain_runtime import preview_chain
    c,a,b=impact_context();a.injuries={z:"SEVERE" for z in ("HEAD","TORSO","ARMS","LEGS")}
    if lock=="recovery":a.attack_recovery_until_tick=20
    elif lock=="downed":a.is_downed=True
    else:a.control_state=lock
    before=copy.deepcopy(a)
    modifiers(a)
    assert a==before
    assert not preview_chain(c,a)["chain_window_available"]
    if lock!="root":assert not can_guard(a,c.current_tick)


def test_tactical_preferences_do_not_modify_damage_or_hit_rolls():
    from app.services.combat_v2.damage_resolution import resolve_direct_damage
    c,a,b=impact_context();a.injuries={z:"SEVERE" for z in ("HEAD","TORSO","ARMS","LEGS")}
    before=resolve_direct_damage(context=c,source=a,target=b,raw_power=20,attack_type="basic",hit_location_variant="cross")
    for category in ("chain","parry","guard","punish"):willingness(a,category,.5,.9)
    light_variant(c,a,"heavy",["heavy","jab"])
    after=resolve_direct_damage(context=c,source=a,target=b,raw_power=20,attack_type="basic",hit_location_variant="cross")
    assert before==after


def test_all_severe_actors_still_engage_and_finish_without_defense_loop():
    from scripts.audit_defense_matrix import fixture
    from scripts.validate_chains import CheckedKernel
    class InjuredKernel(CheckedKernel):
        def _process_tick(self,context):
            if context.current_tick==0:
                for actor in context.combatants_by_id.values():
                    actor.injuries={z:"SEVERE" for z in ("HEAD","TORSO","ARMS","LEGS")}
            super()._process_tick(context)
    state=fixture("fast_vs_fast","injury-ai-severe-liveness")
    result=InjuredKernel(max_ticks=1200).run_battle(state,enable_decision_trace=True)
    assert result.end_reason=="elimination"
    assert {e.actor_combatant_id for e in result.events if e.event_type.value=="DAMAGE"}=={"a0","b0"}
    aware=[r["raw_payload"] for r in result.decision_trace.to_dict()["rows"] if (r.get("raw_payload") or {}).get("injury_aware_decision")]
    assert aware and all(set(p["self_injuries"].values())=={"SEVERE"} for p in aware)


def test_same_seed_produces_identical_injury_aware_trace():
    from scripts.audit_defense_matrix import fixture
    from scripts.validate_chains import CheckedKernel
    state=fixture("fast_vs_fast","injury-ai-repeat")
    one=CheckedKernel(max_ticks=1200).run_battle(state,enable_decision_trace=True)
    two=CheckedKernel(max_ticks=1200).run_battle(state,enable_decision_trace=True)
    assert one.model_dump(mode="json",exclude={"decision_trace"})==two.model_dump(mode="json",exclude={"decision_trace"})
    assert one.decision_trace.to_dict()==two.decision_trace.to_dict()
    assert any((r.get("raw_payload") or {}).get("injury_aware_decision") for r in one.decision_trace.to_dict()["rows"])


@pytest.mark.parametrize("variant",["jab","cross","hook"])
def test_injured_initiative_chain_keeps_original_cost_depth_and_timing(variant):
    from tests.test_combat_v2_chain import window
    from app.services.combat_v2.chain_runtime import preview_chain
    from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost
    c,a,b,k=window();plain=preview_chain(c,a);initiative=a.initiative_until_tick
    a.injuries={z:"SEVERE" for z in ("HEAD","TORSO","ARMS","LEGS")}
    assert preview_chain(c,a)==plain
    before=a.stamina
    k._resolve_basic_attack(c,a,b,schedule_startup=True,chain_variant=variant)
    p=a.pending_basic_attack
    assert p and a.chain_depth==2 and a.initiative_until_tick==initiative
    assert a.stamina==before-basic_attack_stamina_cost(variant)
    assert a.attack_recovery_until_tick==a.attack_active_tick+1+p["recovery_ticks"]


def test_arm_injury_can_decline_legal_chain_but_does_not_mutate_preview():
    from tests.test_combat_v2_chain import window
    from app.services.combat_v2.chain_runtime import choose_chain,preview_chain
    c,a,b,k=window();a.injuries["ARMS"]="SEVERE";before=copy.deepcopy(a);found=False
    for seed in range(200):
        c.seed_fingerprint=str(seed);p=choose_chain(c,a)
        assert p==choose_chain(c,a) and preview_chain(c,a)["chain_window_available"]
        if p.get("injury_changed_decision"):
            assert p["chain_selected_variant"] is None and p["injury_reason"]=="injury_end_chain"
            found=True;break
    assert found and a==before
