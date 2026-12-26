"""Isolated Combat V2 event-path tests; no persistence or database required."""
from fractions import Fraction

import pytest

from app.schemas.combat_v2_events import CombatV2EventType as E
from app.services.combat_v2.aoe_runtime import build_aoe_profile
from app.services.combat_v2.hazard_runtime import initialize_hazard_schedules, resolve_hazard_ticks
from app.services.combat_v2.periodic_runtime import apply_periodic_effects, resolve_due_periodic_ticks
from app.services.combat_v2.projectile_runtime import resolve_due_projectiles
from app.services.combat_v2.runtime_models import ProjectileRuntime
from app.services.combat_v2.zone_membership_runtime import initialize_zone_memberships
from tests.test_combat_v2_arena_v2_phase7b_hazard_damage import _context_at
from tests.test_combat_v2_fireball_candidate import _fireball
from tests.test_combat_v2_impact import impact_context
from tests.test_combat_v2_phase3d import _effect, _skill


def _mark_boss(actor, revision="mvp-vault-warden-r2"):
    actor.snapshot = actor.snapshot.model_copy(update={"snapshot_diagnostics": {
        "actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden",
        "content_revision": revision}})


def _projectile_case(monkeypatch, *, spawn_x, area, revision):
    context, source, target = impact_context(power=100)
    _mark_boss(target, revision)
    target.facing_deg = 0
    target.position_x_cm = target.position_z_cm = 0
    # Move the caster to the opposite side after launch: direction must come
    # from the actual frozen projectile path, not the caster's live position.
    source.position_x_cm, source.position_z_cm = -spawn_x, 0
    skill = _fireball()
    if area:
        skill = skill.model_copy(update={"metadata": {**skill.metadata, "aoe_shape": "circle",
            "target_anchor": "primary_target", "aoe_radius_cm": 100}})
    assert (build_aoe_profile(skill) is not None) == area
    source.snapshot = source.snapshot.model_copy(update={"skills": [skill]})
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",
                        lambda **kw: 0.0 if kw["roll_kind"] == "hit" else 1.0)
    projectile = ProjectileRuntime(projectile_id="warden-path-check", source_combatant_id=source.snapshot.combatant_id,
        source_skill_instance_id=skill.skill_instance_id, source_skill_code=skill.skill_code,
        target_combatant_id=target.snapshot.combatant_id, skill_kind="offensive_single_target",
        spawned_at_tick=0, impact_tick=1, spawn_x_cm=spawn_x, spawn_z_cm=0,
        impact_x_cm=0, impact_z_cm=0, speed_cm_per_tick=500)
    context.current_tick = 1
    projectiles = [projectile]
    resolved = resolve_due_projectiles(context=context, projectiles=projectiles)
    assert len(resolved) == 1 and not projectiles
    hit = next(event for event in context.events if event.event_type == E.DAMAGE)
    assert hit.payload["remaining_hp"] == target.hp < target.snapshot.max_hp
    return hit


@pytest.mark.parametrize("spawn_x,area,protected", [(500, False, True), (-500, False, False), (500, True, False)])
def test_projectile_direction_uses_trajectory_and_area_has_no_invented_direction(monkeypatch, spawn_x, area, protected):
    revised = _projectile_case(monkeypatch, spawn_x=spawn_x, area=area, revision="mvp-vault-warden-r2")
    original = _projectile_case(monkeypatch, spawn_x=spawn_x, area=area, revision="mvp-vault-warden-r1")
    assert revised.payload.get("warden_modifier", {}).get("reason") == ("stone_plates" if protected else None)
    factor = Fraction(17, 20) if protected else Fraction(1)
    assert revised.payload["final_damage"] == max(1, round(original.payload["final_damage"] * factor))


def _phases(context):
    return [e for e in context.events if e.event_type == E.PHASE_CHANGED]


@pytest.mark.parametrize("lethal", [False, True])
def test_real_periodic_damage_follows_event_order_and_death_suppresses_transition(lethal):
    context, source, target = impact_context(power=100)
    _mark_boss(target)
    target.hp = 3 if lethal else 181  # max 300: a nonlethal hit crosses 60%.
    effect = _effect(effect_type="damage", magnitude=30, duration_ticks=10, tick_interval_ticks=1)
    skill = _skill(skill_instance_id=712, skill_code="warden_test_dot", effects=[effect])
    assert apply_periodic_effects(context=context, source=source, target=target, skill=skill)
    target.warden_exposure_start_tick, target.warden_exposure_end_tick = 0, 20
    context.current_tick = 1
    results = resolve_due_periodic_ticks(context)
    assert len(results) == 1 and results[0].applied_amount > 0
    damage = next(e for e in context.events if e.event_type == E.DAMAGE)
    assert damage.payload.get("source_kind") == "periodic"
    if lethal:
        assert target.hp == 0 and not _phases(context)
        assert target.warden_exposure_start_tick is target.warden_exposure_end_tick is None
    else:
        assert target.hp <= 180 and target.hp > 0
        assert len(_phases(context)) == 1 and _phases(context)[0].payload["warden_phase"] == 1
        assert damage.seq < _phases(context)[0].seq and damage.tick == _phases(context)[0].tick == 1
        assert (target.warden_exposure_start_tick, target.warden_exposure_end_tick) == (0, 20)


@pytest.mark.parametrize("lethal", [False, True])
def test_real_hazard_damage_follows_event_order_and_death_suppresses_transition(lethal):
    context = _context_at(battle_uuid="warden-hazard", x=1200, z=-800, hp=300)
    target = context.combatants_by_id["a0"]
    _mark_boss(target)
    target.hp = 3 if lethal else 181
    target.warden_exposure_start_tick, target.warden_exposure_end_tick = 0, 20
    initialize_zone_memberships(context)
    initialize_hazard_schedules(context)
    context.current_tick = 5
    results = resolve_hazard_ticks(context=context, current_tick=5)
    assert len(results) == 1 and results[0].amount > 0
    damage = next(e for e in context.events if e.event_type == E.HAZARD_DAMAGE)
    if lethal:
        assert target.hp == 0 and not _phases(context)
        assert target.warden_exposure_start_tick is target.warden_exposure_end_tick is None
    else:
        assert target.hp <= 180 and target.hp > 0
        assert len(_phases(context)) == 1 and _phases(context)[0].payload["warden_phase"] == 1
        assert damage.seq < _phases(context)[0].seq and damage.tick == _phases(context)[0].tick == 5
        assert (target.warden_exposure_start_tick, target.warden_exposure_end_tick) == (0, 20)
