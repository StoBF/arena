"""TEST-only catalog fixtures: generated quality, persistence and runtime support.

These rows are synthetic regression inputs, not an approved playable catalog.
The seed is passed to the internal generator, never through the player API.
"""

import json
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.orm import joinedload, selectinload

from app.database.models.hero import (
    CastType, Hero, HeroSkill, HeroStats, SkillFamily, SkillsCatalog,
    TargetTeam, TargetType,
)
from app.schemas.combat_v2_events import CombatV2EventType
from app.services import hero_generation
from app.services.combat_v2.skill_compiler import compile_hero_skills
from app.services.combat_v2.skill_runtime import (
    classify_skill, resolve_skill_commit, select_skill_action, start_skill_cast,
)
from app.services.hero_generation_balance import resolve_generation_level
from tests.test_combat_v2_phase1 import _user
from tests.test_combat_v2_phase3a import _context, _participant


# A deliberately selected internal TEST seed yielding quality 8 under v3.
# No public request schema accepts a generation seed or final quality override.
RARE_TEST_SEED = "mvp01-controlled-rare-test-7352"
_SAVED_SKILL_FIELDS = (
    "id", "skill_code", "generation_level", "cost_generation_level",
    "power_value", "duration_value", "cooldown_value", "stamina_cost_value",
    "radius_value", "upgrade_count", "slot_index", "is_signature", "payload_json",
)


def _skill_record(skill):
    return {
        **{field: getattr(skill, field) for field in _SAVED_SKILL_FIELDS},
        "effects": [
            (effect.id, effect.effect_type, effect.effect_target,
             effect.effect_value, effect.effect_scaling_json)
            for effect in sorted(skill.effects, key=lambda effect: effect.id)
        ],
    }


async def _persist_test_only_generated_hero(async_session, monkeypatch, *, family, target_team):
    owner = await _user(async_session, "GeneratedRuntimeTest")
    catalog = SkillsCatalog(
        skill_code=f"test_only_generated_{uuid4().hex}",
        display_name="TEST ONLY Strike" if family == SkillFamily.COMBAT else "TEST ONLY Regeneration",
        description_short="Synthetic regression fixture; not playable catalog content.",
        skill_family=family,
        target_type=TargetType.SINGLE,
        target_team=target_team,
        cast_type=CastType.INSTANT,
        stamina_cost_base=5,
        cooldown_base=1.0,
        duration_base=0.0,
        power_base=24,
        radius_base=0.0,
        requires_vision=False,
        metadata_json=json.dumps({"range_cm": 1200}),
    )
    async_session.add(catalog)
    await async_session.flush()

    # Keep the actual generator and its draws; only isolate this fixture's
    # synthetic eligible catalog from rows created by other regression tests.
    async def test_only_pool(session, families, exclude_codes):
        return [catalog] if family.value in families and catalog.skill_code not in exclude_codes else []

    monkeypatch.setattr(hero_generation, "_fetch_catalog_skills", test_only_pool)
    assert resolve_generation_level(RARE_TEST_SEED, 0).level == 8
    generated = await hero_generation.generate_hero(
        async_session, owner.id, locale="en", seed=RARE_TEST_SEED, boost_amount=0,
    )
    hero_id = generated.id
    before_skill = (await async_session.scalars(
        select(HeroSkill).where(HeroSkill.hero_id == hero_id)
        .options(selectinload(HeroSkill.effects))
    )).one()
    before_stats = (await async_session.scalars(
        select(HeroStats).where(HeroStats.hero_id == hero_id)
    )).one()
    saved_skill = _skill_record(before_skill)
    saved_stats = {key: getattr(before_stats, key) for key in hero_generation.CORE_STATS}
    await async_session.commit()
    async_session.expunge_all()

    reloaded = (await async_session.scalars(
        select(Hero).where(Hero.id == hero_id).options(
            joinedload(Hero.stats),
            selectinload(Hero.skills).joinedload(HeroSkill.catalog_entry),
            selectinload(Hero.skills).selectinload(HeroSkill.effects),
        )
    )).one()
    assert reloaded.hero_generation_level == 8
    assert reloaded.generation_seed == RARE_TEST_SEED
    assert {key: getattr(reloaded.stats, key) for key in hero_generation.CORE_STATS} == saved_stats
    assert len(reloaded.skills) == 1
    assert _skill_record(reloaded.skills[0]) == saved_skill
    return reloaded


@pytest.mark.asyncio
async def test_rare_generated_skill_keeps_saved_quality_and_deals_runtime_damage(async_session, monkeypatch):
    hero = await _persist_test_only_generated_hero(
        async_session, monkeypatch, family=SkillFamily.COMBAT, target_team=TargetTeam.ENEMY,
    )
    saved = hero.skills[0]
    assert saved.generation_level > 1
    assert saved.power_value > saved.catalog_entry.power_base
    assert saved.is_signature is True
    assert [(effect.effect_type, effect.effect_target, effect.effect_value) for effect in saved.effects] == [
        ("damage", "health", float(saved.power_value)),
    ]

    skills, warnings = compile_hero_skills(hero=hero, tick_rate=10)
    assert len(skills) == 1
    assert not any(warning.code == "skill_compile_error" for warning in warnings)
    skill = skills[0]
    assert skill.base_power == saved.power_value
    assert skill.stamina_cost == saved.stamina_cost_value
    assert skill.cooldown_ticks == round(saved.cooldown_value * 10)
    assert skill.metadata["generation_level"] == saved.generation_level
    assert skill.metadata["cost_generation_level"] == saved.cost_generation_level
    assert skill.metadata["upgrade_count"] == saved.upgrade_count
    assert classify_skill(skill).kind == "offensive_single_target"

    # Controlled TEST contact isolates effect mapping from hit/critical RNG.
    # Runtime damage resolution, resource spending and events stay real.
    monkeypatch.setattr(
        "app.services.combat_v2.damage_resolution._deterministic_roll", lambda **kwargs: 0.5,
    )
    context = _context([
        _participant(combatant_id="a0", team_id="a", slot_index=0,
                     hero_id=hero.id, user_id=hero.owner_id, skills=skills),
        _participant(combatant_id="b0", team_id="b", slot_index=0,
                     hero_id=hero.id + 100000, user_id=hero.owner_id + 100000,
                     max_hp=1000, spawn_z_cm=50),
    ])
    caster, target = context.combatants_by_id["a0"], context.combatants_by_id["b0"]
    before_hp, before_stamina = target.hp, caster.stamina
    selection = select_skill_action(context=context, caster=caster, current_enemy_target=target)
    assert selection is not None
    start_skill_cast(context=context, caster=caster, selection=selection)
    result = resolve_skill_commit(context=context, caster=caster)

    assert result.succeeded is True
    assert result.applied_amount == saved.power_value
    assert target.hp == before_hp - saved.power_value
    assert caster.stamina == before_stamina - saved.stamina_cost_value
    damage = next(event for event in context.events if event.event_type == CombatV2EventType.DAMAGE)
    assert damage.payload["skill_id"] == saved.id
    assert damage.payload["amount"] == saved.power_value


@pytest.mark.asyncio
async def test_generated_buff_name_does_not_invent_regeneration(async_session, monkeypatch):
    hero = await _persist_test_only_generated_hero(
        async_session, monkeypatch, family=SkillFamily.BUFF, target_team=TargetTeam.ALLY,
    )
    assert hero.skills[0].effects == []
    skills, warnings = compile_hero_skills(hero=hero, tick_rate=10)
    assert len(skills) == 1
    assert any(warning.code == "skill_missing_effect_rows" for warning in warnings)
    assert skills[0].effects == []
    assert classify_skill(skills[0]) is None

    context = _context([
        _participant(combatant_id="a0", team_id="a", slot_index=0,
                     hero_id=hero.id, user_id=hero.owner_id, skills=skills),
        _participant(combatant_id="b0", team_id="b", slot_index=0,
                     hero_id=hero.id + 100000, user_id=hero.owner_id + 100000,
                     spawn_z_cm=50),
    ])
    caster, target = context.combatants_by_id["a0"], context.combatants_by_id["b0"]
    before_hp = caster.hp
    assert select_skill_action(context=context, caster=caster, current_enemy_target=target) is None
    assert caster.hp == before_hp
    assert caster.active_effects == []
    assert context.events == []
