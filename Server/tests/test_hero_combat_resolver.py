"""Boundary tests for detached resolution, independent copies and mode isolation."""
from dataclasses import FrozenInstanceError
from types import SimpleNamespace as NS

import pytest

from app.services.combat_v2.hero_combat_input import (
    PVP_LEGACY, RAID_LEGACY, PRIMARY_KEYS, FrozenMap, FrozenRecord,
    PvpProjectionContext, RaidProjectionContext, SpawnInput,
    capture_hero_combat_input, freeze,
)
from app.services.combat_v2.hero_combat_resolver import resolve_hero_combat
from tests.perk_numeric_fixtures import hero_fixture, row


def context():
    return PvpProjectionContext(10, 'a-0-hero-1', 'a', 0, SpawnInput(-300, 0, 0), None,
                                freeze({'meta': {'labels': ['original']}}), freeze({'a-1-hero-2': 11}))


def skill():
    return NS(id=10, skill_code='resolver_test', slot_index=0, source_type='GENERATION',
              payload_json={'range_cm': 450, 'scaling': {'stamina': .5}}, effects=[],
              catalog_entry=NS(id=2, skill_code='resolver_test', display_name='Resolver fixture',
                               power_base=14, cooldown_base=1.5, stamina_cost_base=5))


def test_source_and_consumer_mutation_cannot_change_frozen_resolution():
    hero = hero_fixture([row({'health': 10, 'health_pct': .1})], equipment=True)
    hero.skills = [skill()]
    source = capture_hero_combat_input(hero, profile=PVP_LEGACY)
    ctx = context()
    resolved = resolve_hero_combat(source, ctx)
    expected = resolved.to_snapshot().model_dump(mode='json')
    hero.stats.health = 999
    hero.perks[0].perk.modifiers['health'] = 999
    hero.equipment_items[0].item.combat_metadata['coverage_zones'].append('HEAD')
    hero.skills[0].catalog_entry.power_base = 999
    hero.skills[0].payload_json['range_cm'] = 999
    hero.skills.clear()
    assert resolve_hero_combat(source, ctx) == resolved
    working = source.hero.materialize()
    working.stats.health = 1
    working.perks[0].perk.modifiers.clear()
    assert resolve_hero_combat(source, ctx) == resolved
    result_copy = resolved.to_snapshot()
    result_copy.perk_bonus.clear()
    result_copy.skills[0].metadata.clear()
    result_copy.team_directive['meta']['labels'].append('changed')
    assert resolved.to_snapshot().model_dump(mode='json') == expected
    with pytest.raises(FrozenInstanceError):
        source.profile = RAID_LEGACY


def test_nested_record_constructors_defensively_freeze_containers():
    data = {'nested': [1, {'value': 2}]}
    record = FrozenRecord([('payload', data)])
    mapping = FrozenMap([('payload', data)])
    data['nested'][1]['value'] = 999
    assert record.materialize().payload == {'nested': [1, {'value': 2}]}
    assert mapping.materialize() == {'payload': {'nested': [1, {'value': 2}]}}


def test_raid_does_not_access_omitted_relationships():
    class RaidHero:
        id = owner_id = 1
        name = 'Raid fixture'
        primary_role = 'STRIKER'
        stats = NS(**dict(zip(PRIMARY_KEYS, (120, 0, 20, 11, 12, 13, 7, 8))))

        def __getattr__(self, name):
            if name in ('equipment_items', 'perks', 'skills', 'tags', 'hero_generation_level'):
                raise AssertionError(f'Unexpected relationship access: {name}')
            raise AttributeError(name)

    result = resolve_hero_combat(capture_hero_combat_input(RaidHero(), profile=RAID_LEGACY),
                                 RaidProjectionContext(0, None)).to_snapshot()
    assert result.stamina_base == result.starting_stamina == 100
    assert result.equipment_bonus == result.perk_bonus == {}
    assert result.skills == result.equipment_coverage == []


@pytest.mark.parametrize('key', PRIMARY_KEYS)
@pytest.mark.parametrize('value', [None, 0])
def test_explicit_legacy_primary_profiles(key, value):
    hero = hero_fixture()
    setattr(hero.stats, key, value)
    pvp = resolve_hero_combat(capture_hero_combat_input(hero, profile=PVP_LEGACY), context()).to_snapshot()
    raid = resolve_hero_combat(capture_hero_combat_input(hero, profile=RAID_LEGACY), RaidProjectionContext(0, None)).to_snapshot()
    assert getattr(pvp, key+'_base') == 0
    defaults = dict(zip(PRIMARY_KEYS, (100, 100, 10, 10, 10, 10, 5, 5)))
    assert getattr(raid, key+'_base') == defaults[key]


def test_profile_context_mismatch_and_unknown_profile_fail():
    hero = hero_fixture()
    with pytest.raises(ValueError, match='Unsupported'):
        capture_hero_combat_input(hero, profile='raid_future')
    captured = capture_hero_combat_input(hero, profile=RAID_LEGACY)
    with pytest.raises(ValueError, match='profile/context'):
        resolve_hero_combat(captured, context())


def test_resolution_uses_no_source_reads_after_capture():
    hero = hero_fixture([row({'health': 2})])
    captured = capture_hero_combat_input(hero, profile=PVP_LEGACY)
    # A reference leak to any source namespace would now fail or change output.
    hero.__dict__.clear()
    result = resolve_hero_combat(captured, context()).to_snapshot()
    assert result.hero_id == 1
    assert result.perk_bonus == {'health': 2.0}


def test_data_only_skill_variant_keeps_existing_compiler_fallback_semantics():
    hero = hero_fixture()
    hero.skills = [skill()]
    hero.skills[0].power_value = hero.skills[0].cooldown_value = hero.skills[0].stamina_cost_value = 0
    result = resolve_hero_combat(capture_hero_combat_input(hero, profile=PVP_LEGACY), context()).to_snapshot()
    compiled = result.skills[0]
    assert compiled.cooldown_ticks == 15
    assert compiled.stamina_cost == 5
    assert compiled.effects[0].magnitude == 14
    assert compiled.range_cm == 450
    warnings = result.snapshot_diagnostics['skills_compile_errors']
    assert 'unknown_skill_metadata_key' in warnings[0]
    assert 'skill_missing_effect_rows' in warnings[1]


@pytest.mark.asyncio
async def test_prepared_resolver_package_rejects_changed_input_and_survives_retry(async_session):
    from copy import deepcopy
    from uuid import uuid4
    from sqlalchemy import select, update
    from app.database.models.battle_room import BattleRoomMode
    from app.database.models.combat_v2 import CombatV2BattleEvent
    from app.database.models.hero import HeroStats, HeroSkill
    from app.schemas.combat_v2_replay import InitialBattleState
    from app.services.combat_v2.persistence_service import CombatV2ConsistencyError, CombatV2PersistenceService
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder
    from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
    from tests.test_combat_v2_phase1 import _user, _hero_with_stats, _room

    users = [await _user(async_session, f'resolver_prepared_{i}') for i in range(2)]
    heroes = [await _hero_with_stats(async_session, owner_id=user.id, name=f'Resolver {i}',
                                   skill_code=f'resolver_prepared_{uuid4().hex}')
              for i, user in enumerate(users)]
    room = await _room(async_session, creator_id=users[0].id, mode=BattleRoomMode.one_v_one,
        team_a_ids=[users[0].id], team_b_ids=[users[1].id],
        team_a_hero_ids=[heroes[0].id], team_b_hero_ids=[heroes[1].id])
    initial = await CombatSnapshotBuilder(async_session).build_room_battle_snapshot(room.id)
    saved = initial.model_dump(mode='json')
    persistence = CombatV2PersistenceService(async_session)
    prepared = await persistence.create_prepared_battle_package(initial_state=initial,
        manifest=CombatV2RoomBridge(async_session)._build_prepared_manifest(initial))
    await async_session.commit()
    await async_session.execute(update(HeroStats).where(HeroStats.hero_id == heroes[0].id).values(health=999))
    await async_session.execute(update(HeroSkill).where(HeroSkill.hero_id == heroes[0].id).values(power_value=999))
    await async_session.commit()
    altered = deepcopy(saved)
    altered['participants'][0]['attack_power'] += 1
    service = CombatV2SimulationPersistenceService(async_session)
    with pytest.raises(CombatV2ConsistencyError, match='does not exactly match'):
        await service.run_and_persist(InitialBattleState.model_validate(altered), max_ticks=3)
    assert not (await async_session.scalars(select(CombatV2BattleEvent).where(
        CombatV2BattleEvent.battle_id == prepared.battle.id))).all()
    manifest = await persistence.get_replay_manifest_by_battle_id(prepared.battle.id)
    assert manifest.initial_state_json == saved
    output = await service.run_and_persist(InitialBattleState.model_validate(saved), max_ticks=3)
    assert output.completed_manifest.initial_state.model_dump(mode='json') == saved
