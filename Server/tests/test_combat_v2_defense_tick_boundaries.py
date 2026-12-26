"""Audit boundaries against production tick ordering, without changing tuning."""
import hashlib
import math

import pytest

from app.services.combat_v2.attack_variant_runtime import BasicAttackVariant
from app.services.combat_v2.damage_resolution import resolve_direct_damage
from app.services.combat_v2.guard_runtime import enter_guard
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from tests.test_combat_v2_impact import impact_context


def boundary_context(monkeypatch, variant, delay=1, perfect_attempt=False):
    c, a, b = impact_context()
    b.snapshot = b.snapshot.model_copy(update={"primary_role": "TANK", "agility_base": 40 if delay == 1 else 20,
        "vision_base": 0, "equipment_bonus": {}, "perk_bonus": {}})
    b.next_basic_attack_tick = 1000
    b.facing_deg = 180
    for n in range(1000):
        seed = f"defense-boundary-{n}"
        roll = int.from_bytes(hashlib.sha256(f"{seed}|b0|a0:0|defense".encode()).digest()[:4], "big") / 2**32
        if (0.05 < roll < 0.10) if perfect_attempt else (0.30 < roll < 0.40):
            c.seed_fingerprint = seed
            break
    def select(**kw):
        kw["attacker"].last_basic_attack_variant = variant
        return BasicAttackVariant(variant, f"basic_{variant}")
    monkeypatch.setattr("app.services.combat_v2.simulation_kernel.select_basic_attack_variant", select)
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",
                        lambda **kw: 0.1 if kw["roll_kind"] == "hit" else 0.99)
    return c, a, b


@pytest.mark.parametrize("variant,delay,active,expected,guard_tick", [
    ("jab", 1, 1, "hit", None), ("jab", 2, 1, "hit", None),
    ("cross", 1, 2, "perfect_block", 2), ("cross", 2, 2, "hit", None),
    ("hook", 1, 4, "block", 2), ("hook", 2, 4, "block", 3)])
def test_telegraph_observation_delay_precedes_commit(monkeypatch, variant, delay, active, expected, guard_tick):
    c, a, b = boundary_context(monkeypatch, variant, delay)
    kernel = CombatV2SimulationKernel()
    for tick in range(active + 1):
        c.current_tick = tick
        kernel._process_tick(c)
        if tick == 0:
            assert not b.incoming_attack_observed  # ATTACK_START happens after this tick's perception/defense pass.
        if tick == 1:
            assert b.incoming_attack_observed["a0:0"] == 1
    damage = next(e for e in c.events if e.event_type.value == "DAMAGE" and e.actor_combatant_id == "a0")
    assert damage.tick == active and damage.payload["outcome"] == expected
    entries = [e for e in c.events if e.event_type.value == "GUARD_ENTER" and e.actor_combatant_id == "b0"]
    assert [e.tick for e in entries] == ([] if guard_tick is None else [guard_tick])
    if entries:
        assert entries[0].tick >= 1 + delay and entries[0].seq < damage.seq


def test_perfect_attempt_waits_for_known_active_tick_before_any_hit_roll(monkeypatch):
    c, a, b = boundary_context(monkeypatch, "hook", perfect_attempt=True)
    rolls = []
    def roll(**kw):
        if kw["source"] is a:
            rolls.append((c.current_tick, b.guard_started_tick, b.guard_active))
        return 0.1 if kw["roll_kind"] == "hit" else 0.99
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll", roll)
    kernel = CombatV2SimulationKernel()
    for tick in range(5):
        c.current_tick = tick
        kernel._process_tick(c)
        if tick < 4: assert not b.guard_active and not rolls
    assert rolls and all(row == (4, 4, True) for row in rolls)
    entry = next(e for e in c.events if e.event_type.value == "GUARD_ENTER")
    assert entry.payload["reason"] == "perfect_block_attempt"


def test_guard_active_before_attack_start_is_not_a_fresh_perfect_window(monkeypatch):
    c, a, b = boundary_context(monkeypatch, "jab")
    assert enter_guard(context=c, actor=b)
    kernel = CombatV2SimulationKernel()
    for tick in range(2):
        c.current_tick = tick
        kernel._process_tick(c)
    assert next(e.payload["outcome"] for e in c.events if e.event_type.value == "DAMAGE") == "block"


def test_active_tick_entry_only_affects_later_resolution(monkeypatch):
    c, a, b = boundary_context(monkeypatch, "cross")
    c.current_tick = 2
    before = resolve_direct_damage(context=c, source=a, target=b, raw_power=10, attack_type="basic")
    assert enter_guard(context=c, actor=b)
    after = resolve_direct_damage(context=c, source=a, target=b, raw_power=10, attack_type="basic")
    assert before.outcome == "hit" and after.outcome == "perfect_block"
    assert before.final_damage > after.final_damage  # Previously resolved damage is immutable.


@pytest.mark.parametrize("angle,blocked", [(79, True), (81, False), (180, False)])
def test_160_degree_arc_boundary(monkeypatch, angle, blocked):
    c, a, b = boundary_context(monkeypatch, "jab")
    b.facing_deg = 0
    a.position_x_cm = b.position_x_cm + round(1000 * math.cos(math.radians(angle)))
    a.position_z_cm = b.position_z_cm + round(1000 * math.sin(math.radians(angle)))
    assert enter_guard(context=c, actor=b)
    result = resolve_direct_damage(context=c, source=a, target=b, raw_power=10, attack_type="basic")
    assert (result.outcome == "perfect_block") is blocked
