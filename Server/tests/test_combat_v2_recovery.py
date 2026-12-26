"""Authoritative recovery and deterministic, optional punish contracts."""
import pytest

from app.services.combat_v2 import defense_config as C
from app.services.combat_v2.attack_variant_runtime import BasicAttackVariant, preview_basic_attack_variant
from app.services.combat_v2.effect_runtime import can_basic_attack, can_start_skill_cast
from app.services.combat_v2.guard_runtime import advance_defense, enter_guard, enter_dodge
from app.services.combat_v2.recovery_runtime import evaluate_punish, observe_recoveries
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from tests.test_combat_v2_impact import impact_context
from tests.test_combat_v2_arena_collision_contract import _arena_with_wall


def force_variant(monkeypatch, variant):
    def select(**kw):
        kw["attacker"].last_basic_attack_variant = variant
        return BasicAttackVariant(variant, f"basic_{variant}")
    monkeypatch.setattr("app.services.combat_v2.simulation_kernel.select_basic_attack_variant", select)


@pytest.mark.parametrize("action", ["basic", "counter", "guard", "dodge", "skill", "counter_window"])
def test_recovery_rejects_all_new_actions_even_with_ready_cooldowns(action):
    c, a, b = impact_context()
    a.attack_phase, a.attack_recovery_until_tick = "recovery", 5
    a.ai_state = "blocking"
    kernel = CombatV2SimulationKernel()
    if action == "basic":
        kernel._resolve_basic_attack(c, a, b, schedule_startup=True)
        assert not can_basic_attack(a, 0)
    elif action == "counter": kernel._resolve_counter_attack(context=c, attacker=a, target=b)
    elif action == "guard": assert not enter_guard(context=c, actor=a)
    elif action == "dodge": assert not enter_dodge(context=c, actor=a)
    elif action == "skill": assert not can_start_skill_cast(a, 0)
    else: assert not kernel._counter_state_can_react(a, current_tick=0)
    assert not c.events and a.attack_recovery_until_tick == 5
    c.current_tick = 5
    advance_defense(context=c, actor=a)
    assert a.attack_phase == "idle" and can_basic_attack(a, 5) and can_start_skill_cast(a, 5)


@pytest.mark.parametrize("variant", ["jab", "cross", "hook", "heavy"])
@pytest.mark.parametrize("outcome", ["miss", "dodge", "block", "perfect_block"])
def test_each_resolved_outcome_preserves_full_variant_recovery(monkeypatch, variant, outcome):
    force_variant(monkeypatch, variant)
    c, a, b = impact_context()
    if outcome == "dodge": b.snapshot = b.snapshot.model_copy(update={"evasion": 1000})
    roll = 0.999999 if outcome == "miss" else 0.5 if outcome == "dodge" else 0.01
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll", lambda **kw: roll if kw["roll_kind"] == "hit" else 0.99)
    kernel = CombatV2SimulationKernel()
    kernel._resolve_basic_attack(c, a, b, schedule_startup=True)
    deadline = C.ATTACK_STARTUP_TICKS[variant] + 1 + C.ATTACK_RECOVERY_TICKS[variant]
    if outcome == "block":
        b.facing_deg = 180
        assert enter_guard(context=c, actor=b)
    c.current_tick = a.attack_active_tick
    if outcome == "perfect_block":
        b.facing_deg = 180
        assert enter_guard(context=c, actor=b)
    kernel._advance_basic_attack(context=c, attacker=a)
    assert a.last_basic_attack_outcome == outcome
    assert a.attack_phase == "recovery" and a.attack_recovery_until_tick == deadline
    a.next_basic_attack_tick = 0  # A ready cooldown cannot cancel recovery.
    assert not can_basic_attack(a, deadline - 1) and can_basic_attack(a, deadline)


def test_variant_recovery_order():
    assert C.ATTACK_RECOVERY_TICKS["jab"] < C.ATTACK_RECOVERY_TICKS["hook"]
    assert C.ATTACK_RECOVERY_TICKS["cross"] < C.ATTACK_RECOVERY_TICKS["heavy"]


def candidate():
    c, a, b = impact_context()
    c.current_tick = 10
    a.snapshot = a.snapshot.model_copy(update={"agility_base": 40, "vision_base": 30})
    a.visible_target_ids = {"b0"}
    b.attack_phase, b.attack_active_tick, b.attack_started_tick = "recovery", 10, 6
    b.attack_recovery_until_tick, b.last_basic_attack_variant = 16, "heavy"
    observe_recoveries(context=c, actor=a)
    c.current_tick = 11
    return c, a, b


def test_legal_recovering_target_is_vulnerable_without_bonus_damage(monkeypatch):
    c, a, b = candidate()
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll", lambda **kw: 0.01 if kw["roll_kind"] == "hit" else 0.99)
    choice = evaluate_punish(context=c, actor=a, target=b, line_clear=True)
    assert choice["punish_window_available"]
    kernel = CombatV2SimulationKernel()
    before = b.hp
    kernel._resolve_basic_attack(c, a, b, schedule_startup=True)
    c.current_tick = a.attack_active_tick
    assert c.current_tick < b.attack_recovery_until_tick
    kernel._advance_basic_attack(context=c, attacker=a)
    damage = next(e.payload for e in c.events if e.event_type.value == "DAMAGE")
    assert b.hp < before and before - b.hp == damage["final_damage"]
    assert damage["raw_power"] == a.snapshot.attack_power


@pytest.mark.parametrize("invalid,reason", [("range", "out_of_range"), ("los", "blocked_los"),
    ("down", "actor_controlled"), ("stagger", "actor_controlled"), ("stun", "actor_controlled"),
    ("recovery", "actor_committed"), ("stamina", "not_enough_stamina"),
    ("hidden", "not_observed"), ("delay", "reaction_delay"), ("expired", "target_not_recovering"),
    ("short", "startup_exceeds_window"), ("casting", "actor_casting")])
def test_punish_requires_observation_and_every_legality_gate(invalid, reason):
    c, a, b = candidate()
    if invalid == "range": b.position_x_cm += 1000
    if invalid == "los":
        c.arena_runtime = _arena_with_wall()
        a.position_x_cm, b.position_x_cm = -60, 60
        a.position_z_cm = b.position_z_cm = 0
        a.snapshot = a.snapshot.model_copy(update={"basic_attack_range_cm": 200})
    if invalid == "down": a.is_downed = True
    if invalid == "stagger": a.hit_stagger_until_tick = 12
    if invalid == "stun": a.control_state = "stun"
    if invalid == "recovery": a.attack_recovery_until_tick = 12
    if invalid == "stamina": a.stamina = 0
    if invalid == "hidden": a.visible_target_ids = set()
    if invalid == "delay": c.current_tick = 10
    if invalid == "expired": c.current_tick = 16
    if invalid == "short": c.current_tick = 15
    if invalid == "casting": a.current_cast_skill_id = 1
    line_clear = CombatV2SimulationKernel()._basic_attack_line_clear(c, a, b)
    result = evaluate_punish(context=c, actor=a, target=b, line_clear=line_clear)
    assert not result["punish_window_available"] and result["punish_rejected_reason"] == reason


def test_punish_is_deterministic_and_not_mandatory():
    c, a, b = candidate()
    choices = set()
    for i in range(30):
        c.seed_fingerprint = f"punish-test-{i}"
        first = evaluate_punish(context=c, actor=a, target=b, line_clear=True)
        assert first == evaluate_punish(context=c, actor=a, target=b, line_clear=True)
        assert first["punish_window_available"]
        choices.add(first["chosen_action"])
    assert "punish_attack" in choices and len(choices) > 1


def test_variant_preview_does_not_advance_attack_sequence():
    c, a, b = candidate()
    previous = a.last_basic_attack_variant
    assert preview_basic_attack_variant(context=c, attacker=a, target=b) == preview_basic_attack_variant(context=c, attacker=a, target=b)
    assert a.last_basic_attack_variant == previous


def test_guard_break_preserves_attacker_deadline_and_defender_locks(monkeypatch):
    force_variant(monkeypatch, "heavy")
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll", lambda **kw: 0.01 if kw["roll_kind"] == "hit" else 0.99)
    c, a, b = impact_context(power=25)
    b.facing_deg = 180
    assert enter_guard(context=c, actor=b)
    b.posture_current = 1
    kernel = CombatV2SimulationKernel()
    kernel._resolve_basic_attack(c, a, b, schedule_startup=True)
    deadline = a.attack_recovery_until_tick
    c.current_tick = a.attack_active_tick
    kernel._advance_basic_attack(context=c, attacker=a)
    assert any(e.event_type.value == "GUARD_BREAK" for e in c.events)
    assert a.attack_recovery_until_tick == deadline and not can_basic_attack(a, c.current_tick)
    assert b.hit_stagger_until_tick >= c.current_tick + C.GUARD_BREAK_REACTION_TICKS
    assert b.guard_lockout_until_tick == c.current_tick + C.GUARD_BREAK_LOCKOUT_TICKS
    assert not enter_guard(context=c, actor=b) and not enter_dodge(context=c, actor=b)


def test_contact_whiff_retains_recovery(monkeypatch):
    force_variant(monkeypatch, "hook")
    c, a, b = impact_context()
    kernel = CombatV2SimulationKernel()
    kernel._resolve_basic_attack(c, a, b, schedule_startup=True)
    deadline = a.attack_recovery_until_tick
    b.position_x_cm += 1000
    c.current_tick = a.attack_active_tick
    kernel._advance_basic_attack(context=c, attacker=a)
    assert a.last_basic_attack_outcome == "whiff" and a.attack_recovery_until_tick == deadline
    assert a.attack_phase == "recovery" and not a.pending_basic_attack
