"""Deterministic additive knockdown and recovery contracts."""
import pytest
from app.schemas.combat_v2_events import CombatV2EventType as E
from app.services.combat_v2.impact_runtime import apply_hit_reaction
from app.services.combat_v2.knockdown_runtime import advance_knockdown
from app.services.combat_v2.effect_runtime import can_basic_attack, can_move, can_start_skill_cast
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.movement_runtime import decide_movement
from tests.test_combat_v2_impact import impact_context
from tests.test_combat_v2_arena_collision_contract import _arena_with_wall


def hit(context, source, target, variant="hook"):
    return apply_hit_reaction(context=context, source=source, target=target, attack_variant=variant)


def events(context, kind):
    return [e for e in context.events if e.event_type == kind]


@pytest.mark.parametrize("variant,expected", [("jab", False), ("cross", False), ("hook", True), ("counter_punch", True), ("heavy", True)])
def test_variant_pressure(variant, expected):
    c, a, b = impact_context(20)
    hit(c, a, b, variant)
    assert b.is_downed is expected
    assert b.control_state == "none"
    assert len(events(c, E.KNOCKDOWN)) == int(expected)
    assert len(events(c, E.HIT_REACTION)) == 1


def test_defense_prevents_borderline_knockdown():
    c, a, b = impact_context(20, defense=2)
    hit(c, a, b)
    assert not b.is_downed


@pytest.mark.parametrize("modifiers", [{"knockdown_power_pct": .5}, {"knockdown_threshold_reduction": .7}])
def test_offensive_extensions(modifiers):
    c, a, b = impact_context(13)
    a.snapshot = a.snapshot.model_copy(update={"passive_modifiers": modifiers})
    hit(c, a, b)
    assert b.is_downed
    assert events(c, E.KNOCKDOWN)[0].payload["knockdown_modifiers"]["effective_threshold"] <= 2.1


def test_resistance_extension():
    c, a, b = impact_context(20)
    b.snapshot = b.snapshot.model_copy(update={"perk_bonus": {"knockdown_resistance_pct": .5}})
    hit(c, a, b)
    assert not b.is_downed


@pytest.mark.parametrize("permission", [can_basic_attack, can_move, can_start_skill_cast])
def test_downed_permissions_independent_of_stagger(permission):
    c, a, b = impact_context(20)
    hit(c, a, b)
    b.hit_stagger_until_tick = 0
    assert not permission(b, 0)


def test_kernel_blocks_attack_movement_and_counter():
    c, a, b = impact_context(20)
    hit(c, a, b)
    b.hit_stagger_until_tick = 0
    kernel = CombatV2SimulationKernel()
    before = len(c.events)
    kernel._resolve_basic_attack(context=c, attacker=b, target=a)
    assert len(c.events) == before
    assert decide_movement(context=c, combatant=b, target=a, move_speed_cm=100) is None
    b.retreat_mode_active = True
    assert not kernel._counter_state_can_react(b, current_tick=0)


def test_lifecycle_exact_deadlines_position_and_immunity():
    c, a, b = impact_context(20)
    impact = hit(c, a, b)
    end = b.knockdown_recovery_until_tick
    assert end == 9 and b.downed_until_tick == 7
    position = (b.position_x_cm, b.position_z_cm)
    assert position == (impact["to_position"]["x"], impact["to_position"]["z"])
    for tick in range(1, end + 1):
        c.current_tick = tick
        advance_knockdown(context=c, target=b)
        assert b.is_downed is (tick < end)
        assert (b.position_x_cm, b.position_z_cm) == position
    assert [e.tick for e in events(c, E.GET_UP_START)] == [7]
    assert [e.tick for e in events(c, E.GET_UP_COMPLETE)] == [9]
    assert b.knockdown_immunity_until_tick == 19
    assert can_move(b, end)
    c.current_tick = 18
    hit(c, a, b)
    assert not b.is_downed
    c.current_tick = 25
    hit(c, a, b)
    assert b.is_downed


@pytest.mark.parametrize("power", [20, 100000])
def test_repeated_ground_hits_cannot_extend_recovery(power):
    c, a, b = impact_context(power)
    hit(c, a, b)
    end = b.knockdown_recovery_until_tick
    assert 6 <= end <= 12
    position = (b.position_x_cm, b.position_z_cm)
    for tick in range(1, end):
        c.current_tick = tick
        hit(c, a, b)
        advance_knockdown(context=c, target=b)
        assert b.knockdown_recovery_until_tick == end
        assert (b.position_x_cm, b.position_z_cm) == position
    c.current_tick = end
    advance_knockdown(context=c, target=b)
    assert can_basic_attack(b, end)
    assert len(events(c, E.KNOCKDOWN)) == 1


@pytest.mark.parametrize("boundary", [False, True])
def test_wall_event_and_authoritative_order(boundary):
    c, a, b = impact_context(100)
    c.arena_runtime = _arena_with_wall()
    a.position_x_cm, b.position_x_cm = (450, 550) if boundary else (-200, -100)
    a.position_z_cm = b.position_z_cm = 0
    hp = b.hp
    payload = hit(c, a, b)
    types = [e.event_type for e in c.events]
    assert types.index(E.MOVE) < types.index(E.HIT_REACTION) < types.index(E.WALL_IMPACT) < types.index(E.KNOCKDOWN) < types.index(E.DOWNED)
    assert events(c, E.WALL_IMPACT)[0].payload["extra_stagger_ticks"] == 0
    assert b.hp == hp
    assert not c.arena_runtime.get_blockers_for_segment(payload["from_position"], payload["to_position"])
    assert c.arena_runtime.is_passable(payload["to_position"]).passable


def test_death_never_gets_up():
    c, a, b = impact_context(20)
    hit(c, a, b)
    b.hp = 0
    b.state = "dead"
    c.current_tick = 100
    advance_knockdown(context=c, target=b)
    assert not events(c, E.GET_UP_COMPLETE)


def test_modifiers_caps_and_deterministic_event_sequence():
    sequences = []
    for _ in range(2):
        c, a, b = impact_context(20)
        b.snapshot = b.snapshot.model_copy(update={"perk_bonus": {"downed_duration_pct": -.2, "get_up_speed_pct": 1, "knockdown_immunity_ticks": 3}})
        hit(c, a, b)
        end = b.knockdown_recovery_until_tick
        assert 6 <= end <= 12
        assert end - b.downed_until_tick == 1
        assert b.knockdown_immunity_until_tick == end + 13
        for tick in range(1, end + 2):
            c.current_tick = tick
            advance_knockdown(context=c, target=b)
        sequences.append([e.model_dump(mode="json") for e in c.events])
    assert sequences[0] == sequences[1]
