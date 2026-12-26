"""D05 regression contract. All database fixtures require R1 isolation guards."""
from dataclasses import asdict
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path

import pytest

from app.services.combat_v2.perk_modifiers import (
    _SUPPORTED_PERK_MODIFIERS,
    apply_modifier_totals,
    build_perk_modifier_totals,
)
from tests.perk_numeric_fixtures import (
    canonical, hero_fixture, participant, row, valid_outputs,
)


def compile_rows(*rows):
    return build_perk_modifier_totals(rows, hero_id=77)


@pytest.mark.parametrize('value', [True, False, '2', '2.5', 'NaN', 'Infinity', '-Infinity',
                                 '1e999', 'bad', None, [], {}, Decimal('2.5'),
                                 Decimal('NaN'), Decimal('Infinity'), Fraction(1, 2)])
def test_unsupported_types_are_rejected_without_coercion(value):
    totals = compile_rows(row({'health': value, 'attack': 3}))
    assert totals.flat_totals == {'attack': 3.0}
    warning, = totals.warnings
    assert (warning.code, warning.modifier_key, warning.stage) == (
        'non_numeric_perk_modifier', 'health', 'input')
    assert (warning.hero_id, warning.perk_id, warning.hero_perk_id) == (77, 1, 1)
    canonical(asdict(totals))


@pytest.mark.parametrize('value', [float('nan'), float('inf'), -float('inf')])
@pytest.mark.parametrize('key', ['health', 'health_pct'])
def test_nonfinite_input_is_rejected_before_arithmetic(value, key):
    totals = compile_rows(row({key: value}), row({'attack': 4}, ident=2))
    assert totals.snapshot_bonus_map() == {'attack': 4.0}
    assert [(w.code, w.modifier_key, w.stage) for w in totals.warnings] == [
        ('nonfinite_perk_modifier', key, 'input')]
    canonical(asdict(totals))


@pytest.mark.parametrize('modifiers,level,expected', [
    ({'health': 5, 'attack': 2.5}, 2, {'health': 10.0, 'attack': 5.0}),
    ({'health': -3, 'stamina': 0, 'health_pct': -.25}, 1, {'health': -3.0, 'health_pct': -.25}),
    ({'health': 1e308}, 1, {'health': 1e308}),
    ({'health': -1e308}, 1, {'health': -1e308}),
])
def test_valid_finite_values_are_not_capped(modifiers, level, expected):
    totals = compile_rows(row(modifiers, level=level))
    assert totals.snapshot_bonus_map() == expected
    assert totals.warnings == ()
    canonical(asdict(totals))


@pytest.mark.parametrize('level,expected', [(None, 2.0), (0, 2.0), (-5, 2.0),
    (101, 202.0), (2.9, 4.0), ('3', 6.0), (True, 2.0), (False, 2.0)])
def test_existing_level_coercion_and_unbounded_catalog_max_are_preserved(level, expected):
    assert compile_rows(row({'health': 2}, level=level)).flat_totals == {'health': expected}


@pytest.mark.parametrize('value,level', [(10**400, 1), (1, 10**400)])
def test_unrepresentable_integer_conversion_is_diagnosed(value, level):
    totals = compile_rows(row({'health': value}, level=level))
    assert totals.snapshot_bonus_map() == {}
    assert totals.warnings[0].code == 'invalid_perk_modifier_conversion'
    assert totals.warnings[0].stage == 'conversion'


@pytest.mark.parametrize('key', ['health', 'health_pct'])
def test_level_multiplication_overflow_skips_only_bad_contribution(key):
    totals = compile_rows(row({key: 1e308, 'attack': 2}, level=2))
    assert totals.snapshot_bonus_map() == {'attack': 4.0}
    assert (totals.warnings[0].code, totals.warnings[0].stage) == (
        'nonfinite_computed_perk_modifier', 'level_scaling')


@pytest.mark.parametrize('key,value,last,expected,stage', [
    ('health', 1e308, -1e308, 0.0, 'flat_aggregation'),
    ('health_pct', 1e200, -.5, 5e199, 'percent_aggregation'),
])
def test_aggregation_overflow_preserves_prior_total_and_recovers(key, value, last, expected, stage):
    totals = compile_rows(row({key: value}), row({key: value}, ident=2), row({key: last}, ident=3))
    actual = totals.flat(key) if stage == 'flat_aggregation' else totals.percent_factor(key)
    assert actual == expected
    assert [(w.hero_perk_id, w.stage) for w in totals.warnings] == [(2, stage)]
    canonical(asdict(totals))


@pytest.mark.parametrize('payload', ['{"health": NaN}', '{"health": Infinity}',
    '{"health": -Infinity}', '{"health": 1e999}', '{"health": true}', {'health': False}])
def test_bad_override_replaces_catalog_then_is_rejected(payload):
    totals = compile_rows(row({'health': 10, 'attack': 2}, payload=payload))
    assert totals.snapshot_bonus_map() == {'attack': 2.0}
    assert len(totals.warnings) == 1


def test_valid_override_can_replace_invalid_catalog_value():
    totals = compile_rows(row({'health': float('nan'), 'attack': 2}, level=2,
                              payload='{"health": 3}'))
    assert totals.flat_totals == {'attack': 4.0, 'health': 6.0}
    assert totals.warnings == ()


def test_warning_order_and_values_are_repeatable_for_reordered_input():
    a = row({'health': True, 'attack_pct': float('nan')}, ident=2)
    b = row({'stamina': 'secret-invalid-value', 'agility': float('inf')}, ident=1)
    first = compile_rows(a, b)
    a.perk.modifiers = dict(reversed(list(a.perk.modifiers.items())))
    b.perk.modifiers = dict(reversed(list(b.perk.modifiers.items())))
    second = compile_rows(b, a)
    assert first == second
    assert [(w.hero_perk_id, w.modifier_key) for w in first.warnings] == [
        (1, 'agility'), (1, 'stamina'), (2, 'attack_pct'), (2, 'health')]
    assert canonical(asdict(first)) == canonical(asdict(second))
    assert 'secret-invalid-value' not in canonical(asdict(first))


def test_diagnostics_never_format_raw_objects():
    class Opaque:
        def __repr__(self):
            raise AssertionError('Raw catalog object was formatted')
    assert compile_rows(row({'health': Opaque()})).warnings[0].code == 'non_numeric_perk_modifier'


@pytest.mark.parametrize('value', [-1, -2])
def test_nonpositive_percent_factor_keeps_existing_rejection(value):
    totals = compile_rows(row({'health_pct': value}))
    assert totals.percent_multipliers == {}
    assert totals.warnings[0].code == 'invalid_percent_perk_modifier'


def test_flat_then_percentage_arithmetic_is_exact():
    totals = compile_rows(row({'attack': 5, 'attack_pct': .1}), row({'attack_pct': .2}, ident=2))
    assert totals.percent_multipliers == {'attack_pct': 1.32}
    assert apply_modifier_totals(100, totals=totals, flat_keys=['attack'], percent_keys=['attack_pct']) == 138.6


@pytest.mark.parametrize('bad', [{'health_pct': 1e308}, {'attack_pct': 1e308},
                               {'max_hp_pct': 1e308}, {'agility': 1e308},
                               {'defense': -1e308}, {'max_hp': 1e308, 'hp': 1e308}])
def test_snapshot_application_or_derived_overflow_is_rejected(bad):
    snap = participant(hero_fixture([row(bad), row({'stamina': 2}, ident=2)]))
    assert snap.perk_bonus['stamina'] == 2.0
    assert snap.snapshot_diagnostics['perks_compile_errors']
    assert all('snapshot_application' in w for w in snap.snapshot_diagnostics['perks_compile_errors'])
    assert snap == participant(hero_fixture([row(bad), row({'stamina': 2}, ident=2)]))
    canonical(snap.model_dump(mode='json'))


def test_snapshot_accepts_large_finite_values_without_new_cap():
    snap = participant(hero_fixture([row({'health': 1e200})]))
    assert snap.perk_bonus == {'health': 1e200}
    assert snap.max_hp == int(1e200)
    assert snap.snapshot_diagnostics['perks_compile_errors'] == []


def test_valid_final_snapshot_is_checked_before_any_partial_map():
    # The flat alone overflows derived evasion; the valid final percentage
    # brings it back into range. Checking each partial prefix would change it.
    snap = participant(hero_fixture([row({'agility': 1e308, 'agility_pct': -.999})]))
    assert snap.perk_bonus == {'agility': 1e308, 'agility_pct': -.999}
    assert snap.snapshot_diagnostics['perks_compile_errors'] == []


def test_valid_totals_snapshots_events_and_checkpoints_match_before_repair():
    expected = json.loads((Path(__file__).parent / 'fixtures/perk_numeric_valid_baseline.json').read_text())
    assert valid_outputs() == expected


def test_allowlist_and_dormant_hooks_are_unchanged():
    expected = {
        'health', 'stamina', 'defense', 'vision', 'speed', 'agility', 'luck', 'willpower',
        'health_pct', 'stamina_pct', 'defense_pct', 'vision_pct', 'speed_pct', 'agility_pct', 'luck_pct', 'willpower_pct',
        'max_hp', 'hp', 'max_hp_pct', 'knockdown_power_pct', 'knockdown_threshold_reduction',
        'knockdown_threshold', 'knockdown_resistance_pct', 'downed_duration_pct', 'get_up_speed_pct',
        'knockdown_immunity_ticks', 'wall_impact_amplification_pct', 'impact_power', 'impact_resistance',
        'impact_power_pct', 'impact_resistance_pct', 'knockback_pct', 'knockback_received_pct',
        'stagger_duration_pct', 'stagger_received_pct', 'cast_interrupt_threshold', 'cast_interrupt_power',
        'attack', 'attack_pct',
    }
    assert set(_SUPPORTED_PERK_MODIFIERS) == expected
    hooks = ['trauma_dealt_multiplier', 'trauma_received_multiplier', 'head_trauma_resistance',
        'torso_trauma_resistance', 'arm_trauma_resistance', 'leg_trauma_resistance',
        'injury_threshold_multiplier', 'injury_effect_resistance', 'head_damage_multiplier',
        'head_impact_multiplier', 'arm_resistance', 'leg_resistance', 'zone_armor_bonus',
        'called_shot_accuracy', 'localized_effect_resistance']
    totals = compile_rows(row(dict.fromkeys(hooks, 1)))
    assert totals.snapshot_bonus_map() == {}
    assert [w.code for w in totals.warnings] == ['unknown_perk_modifier'] * 15


@pytest.mark.asyncio
async def test_malformed_payload_is_excluded_from_persisted_authoritative_state(async_session):
    from tests.test_combat_v2_hardening import _user, _hero, _room, _attach_perk
    from app.database.models.battle_room import BattleRoomMode
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    from app.services.combat_v2.persistence_service import CombatV2PersistenceService
    from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
    users = [await _user(async_session, f'NumericPersist{i}') for i in range(2)]
    heroes = [await _hero(async_session, owner_id=u.id, name=f'Numeric hero {u.id}') for u in users]
    await _attach_perk(async_session, hero_id=heroes[0].id, name='NumericMalformed',
        modifiers={'health': 10, 'stamina': 2, 'attack_pct': 1e308},
        payload_json='{"health": NaN, "agility": true, "max_hp": Infinity}')
    room = await _room(async_session, creator_id=users[0].id, mode=BattleRoomMode.one_v_one,
        team_a_ids=[users[0].id], team_b_ids=[users[1].id],
        team_a_hero_ids=[heroes[0].id], team_b_hero_ids=[heroes[1].id])
    async_session.expunge_all()
    manifest = await CombatV2RoomBridge(async_session).prepare_room_battle(room.id)
    assert manifest.initial_state.participants[0].perk_bonus == {'stamina': 2.0}
    assert len(manifest.initial_state.participants[0].snapshot_diagnostics['perks_compile_errors']) == 4
    output = await CombatV2SimulationPersistenceService(async_session).run_and_persist(
        manifest.initial_state, max_ticks=35)
    await async_session.commit()
    async_session.expunge_all()
    package = await CombatV2PersistenceService(async_session).get_battle_by_uuid(manifest.battle_uuid)
    # Read persisted JSON again, independent of the in-memory compiler result.
    persisted = await CombatV2PersistenceService(async_session).get_replay_manifest_by_battle_id(package.id)
    assert persisted.initial_state_json['participants'][0]['perk_bonus'] == {'stamina': 2.0}
    canonical(persisted.initial_state_json)
    canonical(persisted.manifest_json)
    from sqlalchemy import select
    from app.database.models.combat_v2 import CombatV2BattleEvent, CombatV2BattleCheckpoint
    events = (await async_session.scalars(select(CombatV2BattleEvent).where(
        CombatV2BattleEvent.battle_id == package.id))).all()
    checkpoints = (await async_session.scalars(select(CombatV2BattleCheckpoint).where(
        CombatV2BattleCheckpoint.battle_id == package.id))).all()
    assert events and checkpoints
    canonical([e.payload_json for e in events])
    canonical([c.combatant_states_json for c in checkpoints])
