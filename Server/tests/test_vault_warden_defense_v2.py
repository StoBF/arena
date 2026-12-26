"""Real damage/event hooks for unpublished Vault Warden r2 defense."""
from dataclasses import replace
from fractions import Fraction

import pytest

from app.schemas.combat_v2_events import CombatV2EventType as E
from app.services.combat_v2.damage_resolution import emit_damage_resolution_event, resolve_direct_damage
from app.services.combat_v2.vault_warden_defense_v2 import multiplier, scale_damage, sync_after_damage
from tests.test_combat_v2_impact import impact_context


def setup_pair(monkeypatch):
    context, source, target = impact_context(power=100)
    target.snapshot = target.snapshot.model_copy(update={"snapshot_diagnostics": {
        "actor_type": "raid_boss", "canonical_boss_code": "mvp_vault_warden",
        "content_revision": "mvp-vault-warden-r2"}})
    target.facing_deg = 0
    target.position_x_cm = target.position_z_cm = 0
    source.position_x_cm, source.position_z_cm = 100, 0
    monkeypatch.setattr("app.services.combat_v2.damage_resolution._deterministic_roll",
        lambda **kw: 0.0 if kw["roll_kind"] == "hit" else 1.0)
    return context, source, target


def attack(context, source, target, **kwargs):
    return resolve_direct_damage(context=context, source=source, target=target,
                                 raw_power=100, attack_type="basic", **kwargs)


def test_exact_versioned_factors_have_no_binary_float_ambiguity():
    assert scale_damage(30, Fraction(17, 20), precise=True) == 26
    assert scale_damage(5, Fraction(9, 10), precise=True) == 4
    assert scale_damage(1, Fraction(19, 20), precise=True) == 1


@pytest.mark.parametrize("facing,expected", [(29, Fraction(1)), (30, Fraction(17, 20)),
    (31, Fraction(17, 20)), (149, Fraction(17, 20)), (150, Fraction(17, 20)), (151, Fraction(1))])
def test_inclusive_sixty_degree_boundary_for_rotated_facing(monkeypatch, facing, expected):
    _, _, target = setup_pair(monkeypatch)
    target.facing_deg = facing
    assert multiplier(target, 0, zone=None, incoming_direction=(0, 100))[0] == expected


@pytest.mark.parametrize("position,expected", [((100, 0), Fraction(17, 20)),
    ((100, 100), Fraction(17, 20)), ((0, 100), Fraction(1)), ((-100, 0), Fraction(1)),
    ((0, 0), Fraction(1))])
def test_real_resolver_frontal_side_back_and_missing_direction(monkeypatch, position, expected):
    context, source, target = setup_pair(monkeypatch)
    source.position_x_cm, source.position_z_cm = position
    result = attack(context, source, target)
    assert result.hit
    target.snapshot = target.snapshot.model_copy(update={"snapshot_diagnostics": {}})
    baseline = attack(context, source, target)
    assert result.final_damage == max(1, round(baseline.final_damage * expected))
    assert (result.warden_modifier or {}).get("reason") == ("stone_plates" if expected != 1 else None)


def test_directionless_skill_and_real_torso_exposure(monkeypatch):
    context, source, target = setup_pair(monkeypatch)
    target.warden_exposure_start_tick, target.warden_exposure_end_tick = 5, 20
    context.current_tick = 5
    for zone in ("TORSO", "HEAD"):
        monkeypatch.setattr("app.services.combat_v2.hit_location_runtime.select_hit_location",
            lambda **kw: {"hit_zone": zone, "zone_damage_multiplier": 1, "zone_armor_multiplier": 1})
        result = resolve_direct_damage(context=context, source=source, target=target,
            raw_power=100, attack_type="skill", hit_location_variant="skill")
        assert result.warden_modifier is None if zone == "HEAD" else result.warden_modifier["reason"] == "exposed_core"
    context.current_tick = 20
    directionless = resolve_direct_damage(context=context, source=source, target=target,
        raw_power=100, attack_type="skill", hit_location_variant="skill")
    assert directionless.warden_modifier is None
    assert multiplier(target, 20, zone="TORSO", incoming_direction=(100, 0))[0] == Fraction(17, 20)


def test_damage_event_precedes_both_one_time_phase_events_and_death_cleanup(monkeypatch):
    context, source, target = setup_pair(monkeypatch)
    resolution = attack(context, source, target)
    target.hp = 90  # exactly 30% of the fixture's maximum 300
    emit_damage_resolution_event(context=context, source=source, target=target,
        resolution=replace(resolution, hit_location=None), attack_type="skill", skill_id=999)
    ordered = [event for event in context.events if event.event_type in (E.DAMAGE, E.PHASE_CHANGED)]
    assert [event.event_type for event in ordered] == [E.DAMAGE, E.PHASE_CHANGED, E.PHASE_CHANGED]
    assert [event.payload["warden_phase"] for event in ordered[1:]] == [1, 2]
    assert target.warden_phase == 2
    sync_after_damage(context, target)
    target.hp = 300  # healing never reverses an entered threshold
    sync_after_damage(context, target)
    assert target.warden_phase == 2
    assert len([e for e in context.events if e.event_type == E.PHASE_CHANGED]) == 2
    target.warden_exposure_start_tick, target.warden_exposure_end_tick = 0, 100
    target.hp = 0
    sync_after_damage(context, target)
    assert target.warden_exposure_start_tick is target.warden_exposure_end_tick is None
    assert len([e for e in context.events if e.event_type == E.PHASE_CHANGED]) == 2


def test_lower_phase_plates_and_exposure_window_do_not_resize(monkeypatch):
    context, _, target = setup_pair(monkeypatch)
    target.hp = 180
    sync_after_damage(context, target)
    assert multiplier(target, 0, zone="TORSO", incoming_direction=(100, 0))[0] == Fraction(9, 10)
    target.warden_exposure_start_tick, target.warden_exposure_end_tick = 2, 17
    target.hp = 90
    sync_after_damage(context, target)
    assert target.warden_exposure_end_tick == 17
    assert multiplier(target, 16, zone="TORSO", incoming_direction=(100, 0))[0] == Fraction(6, 5)
    assert multiplier(target, 17, zone="TORSO", incoming_direction=(100, 0))[0] == Fraction(19, 20)
