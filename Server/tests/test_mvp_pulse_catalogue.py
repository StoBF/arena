"""Authored MVP pulses on disposable PG; controlled fixtures, not player rolls.

No pool substitution or forced hit/critical rolls. Normal autonomous acceptance
is separate; each installed definition is isolated here to check its own gates.
"""
import json

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import joinedload, selectinload

from app.core.mvp_pulse_catalogue import CATALOGUE_DEFINITIONS, CATALOGUE_DIGEST
from app.database.models.hero import Hero, HeroSkill, SkillsCatalog
from app.schemas.combat_v2_events import CombatV2EventType
from app.services.hero_generation import generate_hero
from app.services.mvp_pulse_catalogue import CatalogueConflict, install_mvp_pulses
from app.services.combat_v2.skill_compiler import compile_hero_skills
from app.services.combat_v2.skill_runtime import (
    classify_skill, resolve_skill_commit, select_skill_action, start_skill_cast,
)
from tests.test_combat_v2_phase1 import _user
from tests.test_combat_v2_phase3a import _context, _participant


async def _noncatalog_fingerprints(session):
    tables = (await session.execute(text(
        "SELECT tablename FROM pg_tables WHERE schemaname='public' "
        "AND tablename <> 'skills_catalog' ORDER BY tablename"
    ))).scalars().all()
    result = {}
    for table in tables:
        quoted = '"' + table.replace('"', '""') + '"'
        result[table] = tuple((await session.execute(text(
            f"SELECT count(*), md5(coalesce(string_agg(row_to_json(t)::text, '' "
            f"ORDER BY row_to_json(t)::text), '')) FROM {quoted} t"
        ))).one())
    return result


@pytest.mark.asyncio
async def test_install_is_exact_additive_idempotent_and_preserves_other_tables(async_session):
    before = await _noncatalog_fingerprints(async_session)
    first = await install_mvp_pulses(async_session)
    await async_session.commit()
    assert first["digest"] == CATALOGUE_DIGEST and len(CATALOGUE_DIGEST) == 64
    rows = (await async_session.scalars(select(SkillsCatalog))).all()
    authored = {definition["skill_code"] for definition in CATALOGUE_DEFINITIONS}
    before_ids = {row.skill_code: row.id for row in rows}
    for row in rows:
        if row.skill_code in authored:
            definition = next(item for item in CATALOGUE_DEFINITIONS if item["skill_code"] == row.skill_code)
            assert {key: getattr(getattr(row, key), "value", getattr(row, key)) for key in definition} == definition
    second = await install_mvp_pulses(async_session)
    await async_session.commit()
    assert second["inserted"] == []
    assert set(second["already_present"]) == authored
    assert {row.skill_code: row.id for row in (await async_session.scalars(select(SkillsCatalog))).all()} == before_ids
    assert await _noncatalog_fingerprints(async_session) == before


@pytest.mark.asyncio
async def test_conflicting_partial_install_refuses_every_write(async_session):
    await install_mvp_pulses(async_session)
    await async_session.commit()
    savepoint = await async_session.begin_nested()
    rows = (await async_session.scalars(select(SkillsCatalog).where(
        SkillsCatalog.skill_code.in_([definition["skill_code"] for definition in CATALOGUE_DEFINITIONS])
    ).order_by(SkillsCatalog.id))).all()
    rows[0].power_base += 1
    await async_session.delete(rows[1])
    await async_session.flush()
    before = [(row.id, row.skill_code, row.power_base) for row in
              (await async_session.scalars(select(SkillsCatalog).order_by(SkillsCatalog.id))).all()]
    other_before = await _noncatalog_fingerprints(async_session)
    with pytest.raises(CatalogueConflict) as caught:
        await install_mvp_pulses(async_session)
    assert caught.value.conflicts == {rows[0].skill_code: ["power_base"]}
    assert [(row.id, row.skill_code, row.power_base) for row in
            (await async_session.scalars(select(SkillsCatalog).order_by(SkillsCatalog.id))).all()] == before
    assert await _noncatalog_fingerprints(async_session) == other_before
    await savepoint.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [definition["skill_code"] for definition in CATALOGUE_DEFINITIONS])
async def test_each_installed_pulse_generates_persists_and_executes_with_real_gates(async_session, code):
    await install_mvp_pulses(async_session)
    owner = await _user(async_session, "AuthoredPulseTest")
    # Deliberately selected TEST quality-8 seed; real, unpatched catalogue query.
    hero = await generate_hero(async_session, owner.id, locale="en",
                               seed="mvp01-controlled-rare-test-7352", boost_amount=0)
    hero_id = hero.id
    await async_session.commit()
    async_session.expunge_all()
    hero = (await async_session.scalars(select(Hero).where(Hero.id == hero_id).options(
        joinedload(Hero.stats), selectinload(Hero.skills).joinedload(HeroSkill.catalog_entry),
        selectinload(Hero.skills).selectinload(HeroSkill.effects),
    ))).one()
    assert hero.hero_generation_level == 8
    assert {row.skill_code for row in hero.skills} == {entry["skill_code"] for entry in CATALOGUE_DEFINITIONS}
    saved = next(row for row in hero.skills if row.skill_code == code)
    assert saved.generation_level >= 1 and saved.cost_generation_level >= 1
    assert saved.power_value > 0 and saved.stamina_cost_value > 0 and saved.cooldown_value > 0
    assert [(effect.effect_type, effect.effect_target, effect.effect_value) for effect in saved.effects] == [
        ("damage", "health", float(saved.power_value)),
    ]
    compiled, warnings = compile_hero_skills(hero=hero, tick_rate=10)
    assert not any(warning.code == "skill_compile_error" for warning in warnings)
    skill = next(item for item in compiled if item.skill_code == code)
    assert skill.skill_instance_id == saved.id and skill.base_power == saved.power_value
    assert skill.stamina_cost == saved.stamina_cost_value
    assert skill.cooldown_ticks == round(saved.cooldown_value * 10)
    assert skill.range_cm == 220 and skill.radius_cm == 0
    assert json.loads(saved.catalog_entry.metadata_json) == {"range_cm": 220}
    classification = classify_skill(skill)
    assert classification.kind == "offensive_single_target"
    assert classification.projectile_profile is None and classification.aoe_profile is None
    assert len(skill.effects) == 1 and skill.effects[0].effect_type == "damage"
    assert skill.effects[0].duration_ticks == 0 and skill.effects[0].tick_interval_ticks is None

    context = _context([
        _participant(combatant_id="a0", team_id="a", slot_index=0, hero_id=hero.id,
                     user_id=hero.owner_id, skills=[skill], stamina_base=1000),
        _participant(combatant_id="b0", team_id="b", slot_index=0, hero_id=hero.id + 100000,
                     user_id=hero.owner_id + 100000, max_hp=10000, spawn_z_cm=180),
    ])
    caster, target = context.combatants_by_id["a0"], context.combatants_by_id["b0"]
    starting_hp = target.hp
    # At most three real hit checks, with actual cooldown/resource costs for
    # every attempt. A miss is not changed into a hit or free retry.
    for attempt in range(3):
        selection = select_skill_action(context=context, caster=caster, current_enemy_target=target)
        assert selection is not None
        before_stamina = caster.stamina
        cast_tick = context.current_tick
        start_skill_cast(context=context, caster=caster, selection=selection)
        result = resolve_skill_commit(context=context, caster=caster)
        assert result.succeeded is True
        assert caster.stamina == before_stamina - saved.stamina_cost_value
        ready_tick = cast_tick + skill.cooldown_ticks
        assert caster.cooldowns_until_tick[skill.skill_instance_id] == ready_tick
        assert select_skill_action(context=context, caster=caster, current_enemy_target=target) is None
        context.current_tick = ready_tick
        funded_stamina = caster.stamina
        caster.stamina = saved.stamina_cost_value - 1  # Controlled gate input.
        assert select_skill_action(context=context, caster=caster, current_enemy_target=target) is None
        caster.stamina = funded_stamina
        if result.applied_amount > 0:
            break
    damage = [event for event in context.events if event.event_type == CombatV2EventType.DAMAGE]
    assert damage and all(event.payload["skill_id"] == saved.id for event in damage)
    assert target.hp == starting_hp - sum(event.payload["amount"] for event in damage)
    assert target.active_effects == [] and caster.active_effects == []
    assert not any(event.event_type in {
        CombatV2EventType.HEAL, CombatV2EventType.PROJECTILE_SPAWNED,
    } for event in context.events)
