import asyncio
from types import SimpleNamespace as NS
import pytest
from fastapi import HTTPException
from sqlalchemy import select
from app.domain.management_health import PRIMARY, health_reference, management_maximum, ManagementHealthError
from app.services.hero_generation import generate_hero
from app.services.hero import HeroService
from app.services.resurrection_service import ResurrectionService as Phoenix
from app.database.models.hero import Hero, HeroStats, HeroBodyPart


def hero(**values):
    return NS(stats=NS(health=100, stamina=100, defense=10, vision=10,
                       speed=10, agility=10, luck=5, willpower=5),
              hero_generation_level=1, **values)

@pytest.mark.parametrize('override,expected', [(None,140),(1,1),(80,80),(150,150)])
def test_shared_maximum(override, expected):
    h=hero(current_hp=0,max_hp_override=override)
    assert health_reference(h).max_hp==expected and h.current_hp==0

@pytest.mark.parametrize('bad', [0,-1,True,1.0,'140',float('nan'),float('inf'),2**31])
def test_invalid_override(bad):
    with pytest.raises(ManagementHealthError): health_reference(hero(max_hp_override=bad))

@pytest.mark.parametrize('bad', [-1,True,1.0,'140',None,141])
def test_invalid_current_no_mutation(bad):
    h=hero(current_hp=bad)
    with pytest.raises(ManagementHealthError): health_reference(h)
    assert h.current_hp is bad

@pytest.mark.parametrize('override,expected', [(None,140),(80,80),(150,150)])
async def test_explicit_heal_and_phoenix_reference(async_session, test_user, override, expected):
    h=Hero(owner_id=test_user.id,name="Health",primary_role="STRIKER",current_hp=0,max_hp_override=override)
    async_session.add(h)
    await async_session.flush()
    async_session.add(HeroStats(hero_id=h.id))
    await async_session.commit()
    await HeroService(async_session).heal_hero(h.id,h.owner_id)
    assert h.current_hp==expected
    with pytest.raises(HTTPException) as retired:
        await Phoenix(async_session).attempt_craft(h.id,h.owner_id)
    assert retired.value.status_code==410 and h.current_hp==expected

@pytest.mark.parametrize('seed',['r2c-g1-newborn-a','r2c-g1-newborn-b','r2c-g1-newborn-c'])
async def test_actual_newborn_full_without_heal(seed,async_session,test_user):
    h=await generate_hero(async_session,test_user.id,seed=seed)
    await async_session.refresh(h,["stats"])
    assert health_reference(h).full
    parts=(await async_session.scalars(select(HeroBodyPart).where(HeroBodyPart.hero_id==h.id))).all()
    assert parts and all(p.current_hp==p.max_hp for p in parts)
    if seed.endswith('-a'): assert h.stats.health==102 and h.current_hp==161

def test_valid_zero_stats_and_no_implicit_old_heal():
    assert management_maximum(dict.fromkeys(PRIMARY,0),1)==5
    h=hero(current_hp=100)
    assert not health_reference(h).full and h.current_hp==100

def test_management_error_has_typed_http_response():
    import json
    from app.main import app,management_health_exception_handler
    error=ManagementHealthError('INVALID_HEALTH_INTEGER','max_hp_override')
    assert app.exception_handlers[ManagementHealthError] is management_health_exception_handler
    response=asyncio.run(management_health_exception_handler(None,error))
    assert response.status_code==409
    assert json.loads(response.body)['detail']['code']=='INVALID_HEALTH_INTEGER'

async def test_phoenix_rejects_before_payment_or_roll(async_session,test_user):
    original=test_user.balance
    with pytest.raises(HTTPException) as exc:
        await Phoenix(async_session).attempt_craft(1,test_user.id)
    await async_session.refresh(test_user)
    assert exc.value.detail["code"]=="LEGACY_LIFE_WRITE_RETIRED" and test_user.balance==original
