"""Committed, pre-RNG parry contracts using authoritative startup and damage."""
import pytest

from app.services.combat_v2 import parry_config as C
from app.services.combat_v2.attack_variant_runtime import BasicAttackVariant
from app.services.combat_v2.effect_runtime import can_basic_attack, can_start_skill_cast
from app.services.combat_v2.guard_runtime import enter_guard, enter_dodge
from app.services.combat_v2.parry_runtime import (advance_parry, attack_parry_metadata, choose_parry,
    incoming_attack, start_parry, try_resolve_parry, unavailable_reason)
from app.services.combat_v2.recovery_runtime import observe_recoveries, evaluate_punish
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from tests.test_combat_v2_impact import impact_context
from tests.test_combat_v2_phase3a import _skill


def setup(monkeypatch, variant="hook"):
    c,a,b=impact_context()
    a.visible_target_ids={"b0"};b.visible_target_ids={"a0"};b.facing_deg=180
    b.snapshot=b.snapshot.model_copy(update={"agility_base":40,"vision_base":30})
    def select(**kw):
        kw["attacker"].last_basic_attack_variant=variant
        return BasicAttackVariant(variant,f"basic_{variant}")
    monkeypatch.setattr("app.services.combat_v2.simulation_kernel.select_basic_attack_variant",select)
    k=CombatV2SimulationKernel()
    k._resolve_basic_attack(c,a,b,schedule_startup=True)
    c.current_tick=2
    return c,a,b,k


@pytest.mark.parametrize("variant,start",[("hook",2),("heavy",2),("cross",1)])
def test_success_intercepts_before_rng_damage_impact_and_preserves_positions(monkeypatch,variant,start):
    c,a,b,k=setup(monkeypatch,variant)
    c.current_tick=start
    assert start_parry(context=c,actor=b,source=a)
    def forbidden(**kw): raise AssertionError("Parried attack reached damage RNG")
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",forbidden)
    positions=(a.position_x_cm,a.position_z_cm,b.position_x_cm,b.position_z_cm)
    c.current_tick=a.attack_active_tick
    k._advance_basic_attack(context=c,attacker=a)
    assert b.hp==300 and positions==(a.position_x_cm,a.position_z_cm,b.position_x_cm,b.position_z_cm)
    events=[e.event_type.value for e in c.events]
    assert events.index("ATTACK_START")<events.index("PARRY_START")<events.index("PARRY")<events.index("ATTACK_CANCELLED")
    assert not set(events)&{"DAMAGE","HIT_REACTION","BLOCK","PERFECT_BLOCK","COUNTER_WINDOW_OPEN"}
    assert a.attack_phase=="recovery" and a.last_basic_attack_outcome=="parried" and not a.pending_basic_attack
    assert C.PARRY_DEFLECT_MIN_RECOVERY_TICKS<=a.attack_recovery_until_tick-c.current_tick<=C.PARRY_DEFLECT_MAX_RECOVERY_TICKS


@pytest.mark.parametrize("tick",[4,5])
def test_same_tick_or_late_commit_rejected(monkeypatch,tick):
    c,a,b,k=setup(monkeypatch)
    c.current_tick=tick
    assert not start_parry(context=c,actor=b,source=a)
    assert not any(e.event_type.value=="PARRY_START" for e in c.events)


def test_jab_too_fast_after_minimum_reaction(monkeypatch):
    c,a,b,k=setup(monkeypatch,"jab")
    c.current_tick=0
    assert unavailable_reason(c,b,a,incoming_attack(a))=="reaction_delay"
    c.current_tick=1
    assert unavailable_reason(c,b,a,incoming_attack(a))=="too_late"
    assert not start_parry(context=c,actor=b,source=a)


def test_counter_and_default_skill_not_parryable():
    assert not attack_parry_metadata("counter_punch")["parryable"]
    assert not attack_parry_metadata("skill",_skill(skill_instance_id=37,skill_code="arbitrary"))["parryable"]


@pytest.mark.parametrize("invalid",["stun","root","down","getting_up","stagger","guard","dodge","cast","recovery","startup","low_stamina","hidden","rear","range","cooldown","failed_recovery"])
def test_parry_rejects_illegal_state_without_spending(monkeypatch,invalid):
    c,a,b,k=setup(monkeypatch)
    if invalid=="stun": b.control_state="stun"
    if invalid=="root": b.control_state="root"
    if invalid=="down": b.is_downed=True
    if invalid=="getting_up": b.knockdown_recovery_until_tick=5
    if invalid=="stagger": b.hit_stagger_until_tick=5
    if invalid=="guard": b.guard_active=True
    if invalid=="dodge": b.dodge_until_tick=5
    if invalid=="cast": b.current_cast_skill_id=1
    if invalid=="recovery": b.attack_recovery_until_tick=5
    if invalid=="startup": b.attack_phase="startup"
    if invalid=="low_stamina": b.stamina=C.PARRY_STAMINA_COST-1
    if invalid=="hidden": b.visible_target_ids=set()
    if invalid=="rear": b.facing_deg=0
    if invalid=="range": b.position_x_cm+=1000
    if invalid=="cooldown": b.parry_cooldown_until_tick=5
    if invalid=="failed_recovery": b.parry_recovery_until_tick=5
    stamina=b.stamina
    assert not start_parry(context=c,actor=b,source=a) and b.stamina==stamina


@pytest.mark.parametrize("failure",["early","arc","interrupted","target_changed","cancelled"])
def test_failed_commit_has_cost_and_bounded_recovery(monkeypatch,failure):
    c,a,b,k=setup(monkeypatch)
    if failure=="early": c.current_tick=1
    before=b.stamina
    assert start_parry(context=c,actor=b,source=a)
    assert b.stamina==before-C.PARRY_STAMINA_COST
    if failure=="arc": b.facing_deg=0
    if failure=="interrupted": b.hit_stagger_until_tick=5
    if failure=="target_changed": a.pending_basic_attack["target_id"]="a0"
    if failure=="cancelled": a.pending_basic_attack=None
    c.current_tick=4
    advance_parry(context=c,actor=b)
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",lambda **kw:0.01 if kw['roll_kind']=='hit' else 0.99)
    if failure not in {"target_changed","cancelled"}: k._advance_basic_attack(context=c,attacker=a)
    assert b.parry_recovery_until_tick==7 and b.parry_target_id is None
    assert sum(e.event_type.value=="PARRY_FAILED" for e in c.events)==1
    assert not any(e.event_type.value=="PARRY" for e in c.events)
    if failure in {"early","arc","interrupted"}:
        assert b.hp<300 and any(e.event_type.value=="HIT_REACTION" for e in c.events)


@pytest.mark.parametrize("action",["basic","guard","dodge","parry","counter","skill"])
def test_failed_parry_recovery_blocks_every_new_combat_action(monkeypatch,action):
    c,a,b,k=setup(monkeypatch)
    b.parry_recovery_until_tick=5
    n=len(c.events)
    if action=="basic":
        k._resolve_basic_attack(c,b,a,schedule_startup=True)
        assert not can_basic_attack(b,2)
    if action=="guard": assert not enter_guard(context=c,actor=b)
    if action=="dodge": assert not enter_dodge(context=c,actor=b)
    if action=="parry": assert not start_parry(context=c,actor=b,source=a)
    if action=="counter":
        assert not k._counter_state_can_react(b,current_tick=2)
        k._resolve_counter_attack(context=c,attacker=b,target=a)
    if action=="skill": assert not can_start_skill_cast(b,2)
    assert len(c.events)==n
    assert can_basic_attack(b,5) and can_start_skill_cast(b,5)


def test_after_parry_punish_remains_legal_optional_and_deterministic(monkeypatch):
    c,a,b,k=setup(monkeypatch)
    assert start_parry(context=c,actor=b,source=a)
    c.current_tick=4
    k._advance_basic_attack(context=c,attacker=a)
    observe_recoveries(context=c,actor=b)
    c.current_tick=5
    choices=set()
    for i in range(40):
        c.seed_fingerprint=f"post-parry-{i}"
        d=evaluate_punish(context=c,actor=b,target=a,line_clear=True)
        assert d==evaluate_punish(context=c,actor=b,target=a,line_clear=True)
        assert d["punish_window_available"] and d["recent_defense_outcome"]=="parry"
        choices.add(d["chosen_action"])
    assert "punish_attack" in choices and len(choices)>1


def test_ai_choice_does_not_read_future_rng_and_repeats(monkeypatch):
    runs=[]
    for _ in range(2):
        c,a,b,k=setup(monkeypatch)
        def forbidden(**kw): raise AssertionError("AI read future damage RNG")
        monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",forbidden)
        for n in range(100):
            c.seed_fingerprint=f"actual-parry-choice-{n}"
            choose_parry(context=c,actor=b)
            if b.parry_target_id is not None: break
        assert b.parry_target_id=="a0"
        runs.append([e.model_dump(mode="json") for e in c.events])
    assert runs[0]==runs[1]


def test_skill_metadata_opt_in_intercepts_cast_without_effects(monkeypatch):
    from app.services.combat_v2.runtime_models import CompiledEffect
    from app.services.combat_v2.skill_runtime import SkillActionSelection,classify_skill,start_skill_cast,resolve_skill_commit
    c,a,b=impact_context()
    b.visible_target_ids={"a0"};b.facing_deg=180
    b.snapshot=b.snapshot.model_copy(update={"agility_base":40,"vision_base":30})
    skill=_skill(skill_instance_id=987,skill_code="metadata_opt_in",cast_type="CAST",cast_time_ticks=8,
        stamina_cost=9,cooldown_ticks=10,metadata={"parryable":True},
        effects=[CompiledEffect(effect_row_id=1,effect_type="damage",effect_target="health",magnitude=20)])
    a.snapshot=a.snapshot.model_copy(update={"skills":[skill]})
    start_skill_cast(context=c,caster=a,selection=SkillActionSelection(skill=skill,target_id="b0",classification=classify_skill(skill)))
    c.current_tick=a.cast_commit_tick-1
    assert start_parry(context=c,actor=b,source=a)
    before=a.stamina
    c.current_tick=a.cast_commit_tick
    result=resolve_skill_commit(context=c,caster=a)
    assert not result.succeeded and b.hp==300 and a.stamina==before-9
    assert a.current_cast_skill_id is None and a.attack_phase=="recovery"
    assert a.cooldowns_until_tick[987]==c.current_tick+10
    assert not any(e.event_type.value in {"DAMAGE","HIT_REACTION","PROJECTILE_SPAWNED"} for e in c.events)
    assert next(e.seq for e in c.events if e.event_type.value=="ATTACK_START") < next(e.seq for e in c.events if e.event_type.value=="PARRY")


def test_one_tick_stagger_immediately_invalidates_commit(monkeypatch):
    from app.services.combat_v2.impact_runtime import apply_hit_reaction
    c,a,b,k=setup(monkeypatch)
    assert start_parry(context=c,actor=b,source=a)
    c.current_tick=3
    apply_hit_reaction(context=c,source=a,target=b,attack_variant="cross")
    assert b.hit_stagger_until_tick==4
    assert b.parry_target_id is None and b.last_parry_outcome=="failed"
    assert b.parry_recovery_until_tick==6


def test_ai_can_commit_early_without_a_future_outcome_roll(monkeypatch):
    for n in range(300):
        c,a,b,k=setup(monkeypatch)
        c.current_tick=1
        c.seed_fingerprint=f"parry-early-{n}"
        choose_parry(context=c,actor=b)
        if b.parry_target_id is not None:
            assert b.parry_active_until_tick==a.attack_active_tick
            c.current_tick=a.attack_active_tick
            advance_parry(context=c,actor=b)
            assert b.last_parry_outcome=="failed"
            assert c.events[-1].payload["reason"]=="window_expired"
            break
    else: pytest.fail("Bounded timing error never exercised")
