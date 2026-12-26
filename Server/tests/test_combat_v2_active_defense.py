"""Active defense contracts using the same direct damage and impact paths as combat."""
import pytest

from app.schemas.combat_v2_events import CombatV2EventType as E
from app.services.combat_v2 import defense_config as C
from app.services.combat_v2.damage_resolution import resolve_direct_damage, emit_damage_resolution_event
from app.services.combat_v2.guard_runtime import enter_guard, advance_defense, can_guard, choose_active_defense
from app.services.combat_v2.effect_runtime import can_basic_attack, can_start_skill_cast
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from tests.test_combat_v2_impact import impact_context


@pytest.fixture(autouse=True)
def successful_targeting(monkeypatch):
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",
                        lambda **kw: 0.1 if kw["roll_kind"] == "hit" else 0.99)


def setup_guard(power=10, variant="jab", perfect=False):
    c, a, b = impact_context(power)
    b.facing_deg = 180
    a.last_basic_attack_variant = variant
    assert enter_guard(context=c, actor=b)
    c.current_tick = 0 if perfect else 2
    return c, a, b


def hit(c, a, b, power=10):
    return resolve_direct_damage(context=c, source=a, target=b, raw_power=power, attack_type="basic")


def apply(c, a, b, result):
    b.hp -= result.final_damage
    emit_damage_resolution_event(context=c, source=a, target=b, resolution=result, attack_type="basic")


def test_guard_reduces_hp_damage():
    c, a, b = setup_guard()
    blocked = hit(c, a, b)
    b.guard_active = False
    plain = hit(c, a, b)
    assert blocked.outcome == "block" and 0 < blocked.final_damage < plain.final_damage


def test_block_reduces_impact_with_residual_authoritative_knockback():
    c, a, b = setup_guard(30, "hook")
    result = hit(c, a, b, 30)
    apply(c, a, b, result)
    block = next(e.payload for e in c.events if e.event_type == E.BLOCK)
    reaction = next(e.payload for e in c.events if e.event_type == E.HIT_REACTION)
    move = next(e.payload for e in c.events if e.event_type == E.MOVE)
    assert 0 < block["final_impact"] < block["incoming_impact"]
    assert reaction["applied_knockback_cm"] > 0
    assert reaction["to_position"]["x"] == b.position_x_cm
    assert move and c.arena_runtime.is_passable(reaction["to_position"]).passable


def test_jab_pressure_less_than_hook():
    losses = []
    for variant in ("jab", "hook"):
        c, a, b = setup_guard(variant=variant)
        hit(c, a, b)
        losses.append(b.posture_max - b.posture_current)
    assert losses[0] < losses[1]


def test_repeated_pressure_breaks_guard_through_existing_reaction():
    c, a, b = setup_guard()
    for _ in range(13):
        result = hit(c, a, b)
    apply(c, a, b, result)
    assert b.posture_current == 0 and not b.guard_active
    assert b.hit_stagger_until_tick == c.current_tick + C.GUARD_BREAK_REACTION_TICKS
    assert sum(e.event_type == E.GUARD_BREAK for e in c.events) == 1
    assert not can_guard(b, c.current_tick + 1)


def test_posture_recovery_delay_and_cap():
    c, a, b = setup_guard()
    hit(c, a, b)
    value = b.posture_current
    c.current_tick += C.POSTURE_RECOVERY_DELAY_TICKS - 1
    advance_defense(context=c, actor=b)
    assert b.posture_current == value
    c.current_tick += 1
    advance_defense(context=c, actor=b)
    assert b.posture_current == min(b.posture_max, value + C.POSTURE_RECOVERY_PER_TICK)
    c.current_tick += 1
    advance_defense(context=c, actor=b)
    assert b.posture_current == b.posture_max


def test_perfect_reduces_damage_and_posture_more_than_block():
    values = []
    for perfect in (False, True):
        c, a, b = setup_guard(perfect=perfect)
        result = hit(c, a, b)
        values.append((result.final_damage, b.posture_max - b.posture_current))
    assert values[1][0] < values[0][0] and values[1][1] < values[0][1]


def test_perfect_opens_and_executes_existing_counter_once():
    c, a, b = setup_guard(perfect=True)
    hit(c, a, b)
    assert b.counter_window_active and b.counter_trigger_reason == "perfect_block"
    kernel = CombatV2SimulationKernel()
    assert kernel._try_execute_counter(context=c, attacker=b)
    assert not b.guard_active and not b.counter_window_active
    assert not kernel._try_execute_counter(context=c, attacker=b)
    assert b.counter_cooldown_until_tick > c.current_tick


def test_normal_block_never_opens_counter_and_perfect_consumed_once():
    c, a, b = setup_guard()
    hit(c, a, b)
    assert not b.counter_window_active
    c, a, b = setup_guard(perfect=True)
    assert hit(c, a, b).outcome == "perfect_block"
    assert hit(c, a, b).outcome == "block"
    assert sum(e.event_type == E.COUNTER_WINDOW_OPEN for e in c.events) == 1


@pytest.mark.parametrize("invalid", ["downed", "stun", "stagger", "low_stamina", "dodge"])
def test_guard_rejects_invalid_states(invalid):
    c, a, b = impact_context()
    if invalid == "downed": b.is_downed = True
    if invalid == "stun": b.control_state = "stun"
    if invalid == "stagger": b.hit_stagger_until_tick = 3
    if invalid == "low_stamina": b.stamina = C.GUARD_MIN_STAMINA - 1
    if invalid == "dodge": b.dodge_until_tick = 2
    assert not enter_guard(context=c, actor=b)


def test_stamina_exhaustion_breaks_guard():
    c, a, b = setup_guard()
    b.stamina = 0
    result = hit(c, a, b)
    apply(c, a, b, result)
    assert not b.guard_active and result.defense["guard_break"]
    assert b.hit_stagger_until_tick > c.current_tick


def test_guard_has_time_budget_and_disallows_attack():
    c, a, b = setup_guard()
    assert not can_basic_attack(b, c.current_tick) and not can_start_skill_cast(b, c.current_tick)
    c.current_tick = C.GUARD_MAX_TICKS
    advance_defense(context=c, actor=b)
    assert not b.guard_active and b.guard_lockout_until_tick > c.current_tick


def test_dodge_resolution_precedes_block(monkeypatch):
    c, a, b = setup_guard()
    b.snapshot = b.snapshot.model_copy(update={"evasion": 1000})
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll", lambda **kw: 0.5)
    before = b.stamina, b.posture_current
    result = hit(c, a, b)
    assert result.dodged
    assert (b.stamina, b.posture_current) == before
    assert not any(e.event_type == E.BLOCK for e in c.events)


def test_rear_hit_bypasses_guard():
    c, a, b = setup_guard()
    b.facing_deg = 0
    assert hit(c, a, b).outcome == "hit"


def test_block_payload_repeats_exactly():
    runs = []
    for _ in range(2):
        c, a, b = setup_guard(30, "hook")
        apply(c, a, b, hit(c, a, b, 30))
        runs.append([e.model_dump(mode="json") for e in c.events])
    assert runs[0] == runs[1]


def test_attack_startup_delays_damage_and_recovery_prevents_guard():
    c, a, b = impact_context()
    kernel = CombatV2SimulationKernel()
    kernel._resolve_basic_attack(context=c, attacker=a, target=b, schedule_startup=True)
    assert a.attack_phase == "startup" and a.pending_basic_attack
    assert b.hp == 300 and not can_guard(a, c.current_tick)
    c.current_tick = a.attack_active_tick
    kernel._advance_basic_attack(context=c, attacker=a)
    assert b.hp < 300 and a.attack_phase == "recovery"
    assert not can_guard(a, c.current_tick)


def test_hidden_attack_does_not_trigger_defense():
    c, a, b = impact_context()
    a.pending_basic_attack = {"target_id": "b0", "attack_variant": "hook"}
    a.attack_active_tick = 4
    b.visible_target_ids = set()
    for tick in range(5):
        c.current_tick = tick
        choose_active_defense(context=c, actor=b)
    assert not b.guard_active and not b.incoming_attack_observed


def test_visible_attack_requires_observation_delay():
    c, a, b = impact_context()
    a.pending_basic_attack = {"target_id": "b0", "attack_variant": "hook"}
    a.attack_active_tick = 4
    b.visible_target_ids = {"a0"}
    choose_active_defense(context=c, actor=b)
    assert not b.guard_active and b.incoming_attack_observed == {"a0:0": 0}


def test_guard_reduces_voluntary_speed_without_overriding_root():
    from app.services.combat_v2.effect_runtime import current_move_speed_cm_per_tick, can_move
    c, a, b = impact_context()
    speed = current_move_speed_cm_per_tick(b)
    assert enter_guard(context=c, actor=b)
    assert 0 < current_move_speed_cm_per_tick(b) < speed and can_move(b, 0)
    b.control_state = "root"
    assert not can_move(b, 0)


def test_attack_cancelled_if_target_leaves_contact_during_startup():
    c, a, b = impact_context()
    kernel = CombatV2SimulationKernel()
    kernel._resolve_basic_attack(context=c, attacker=a, target=b, schedule_startup=True)
    b.position_x_cm += 1000
    c.current_tick = a.attack_active_tick
    kernel._advance_basic_attack(context=c, attacker=a)
    assert b.hp == 300 and a.pending_basic_attack is None
    assert any(e.event_type == E.ATTACK_CANCELLED for e in c.events)
    assert not any(e.event_type == E.DAMAGE for e in c.events)


def test_startup_interruption_cancels_pending_damage():
    c, a, b = impact_context()
    kernel = CombatV2SimulationKernel()
    kernel._resolve_basic_attack(context=c, attacker=a, target=b, schedule_startup=True)
    a.control_state = "stun"
    c.current_tick = 1
    kernel._advance_basic_attack(context=c, attacker=a)
    assert a.pending_basic_attack is None and b.hp == 300
    assert not can_start_skill_cast(a, c.current_tick)


def test_late_observation_cannot_retroactively_perfect_block():
    c, a, b = impact_context()
    a.pending_basic_attack = {"target_id": "b0", "attack_variant": "hook"}
    a.attack_active_tick = 4
    b.visible_target_ids = {"a0"}
    for tick in (4, 5, 6, 7):
        c.current_tick = tick
        choose_active_defense(context=c, actor=b)
    assert not b.guard_active and not b.dodge_until_tick


@pytest.mark.parametrize("stamina", [0, 50])
def test_nonphysical_skill_guard_break_does_not_invent_knockback(stamina):
    from tests.test_combat_v2_phase3a import _skill
    c, a, b = setup_guard(30)
    a.snapshot = a.snapshot.model_copy(update={"skills": [_skill(skill_instance_id=42, skill_code="nonphysical")]})
    b.posture_current = 1
    b.stamina = stamina
    result = resolve_direct_damage(context=c, source=a, target=b, raw_power=30, attack_type="skill", skill_id=42)
    b.hp -= result.final_damage
    emit_damage_resolution_event(context=c, source=a, target=b, resolution=result, attack_type="skill", skill_id=42)
    reaction = next(e.payload for e in c.events if e.event_type == E.HIT_REACTION)
    assert reaction["hit_stagger_ticks"] == C.GUARD_BREAK_REACTION_TICKS
    assert reaction["applied_knockback_cm"] == 0
