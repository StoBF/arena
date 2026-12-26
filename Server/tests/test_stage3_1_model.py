"""Production 1v1 projection, class-specific support, v1 compatibility and real active window."""
from copy import deepcopy
from types import SimpleNamespace as NS

import pytest

from app.services.combat_v2 import dodge_curriculum as curriculum
from app.services.combat_v2 import dodge_learning as learning
from app.services.combat_v2.dodge_policy import choose, digest, validate_policy
from app.services.combat_v2.guard_runtime import can_dodge, choose_active_defense, enter_dodge
from app.services.combat_v2.hero_profile import preview_snapshot, primary_stats
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.observation import CombatObservation


def snapshot(agility,gear=None,hid=981,uid=982):
    items=[]
    if gear:
        template=NS(id=88,bonus_strength=gear[0],bonus_endurance=gear[1],bonus_agility=gear[2],
                    bonus_defense=0,bonus_speed=0,bonus_luck=0,bonus_health=0,bonus_intelligence=0,combat_metadata={})
        items=[NS(slot='helmet',item=template,item_instance_id=8801)]
    hero=NS(id=hid,owner_id=uid,name="Controlled",primary_role="STRIKER",secondary_role=None,
        stats=NS(health=100,stamina=100,defense=10,vision=10,speed=10,agility=agility,luck=5,willpower=5),
        hero_generation_level=1,current_hp=140,max_hp_override=None,equipment_items=items,skills=[],perks=[],tags=[])
    return preview_snapshot(hero,'pvp_legacy_r1_5')


def observed_reaction(hero):
    # Same geometric origin and hashed variant, no edited combatant attributes.
    initial=learning.drill_initial(hero.model_dump(mode="json"),learning.protocol()["episodes"][0])
    ctx=SimulationContext.from_initial_state(initial)
    actor,coach=ctx.combatants_by_id["student"],ctx.combatants_by_id["coach"]
    kernel=CombatV2SimulationKernel()
    ctx.observation=CombatObservation()
    ctx.observation.reset(initial.battle_uuid)
    ctx.perception_runtime.update_all(ctx)
    kernel._resolve_basic_attack(ctx,coach,actor,schedule_startup=True)
    ctx.current_tick=1
    ctx.perception_runtime.update_all(ctx)
    choose_active_defense(context=ctx,actor=actor)
    row=ctx.observation.export()["records"][0]
    return row


@pytest.mark.parametrize("agility,with_item,bound",[(9,False,3),(9,True,2),(10,False,2),(10,True,2)])
def test_agility_item_reaction_boundary(agility,with_item,bound):
    hero=snapshot(agility,(0,0,1) if with_item else None)
    stats=primary_stats(hero)
    assert stats['agility']['effective']==agility+int(with_item)
    event=observed_reaction(hero)
    assert event['delay_ticks']==bound


def test_stamina_projection_entry_reserve_and_exclusive_cooldown():
    h=snapshot(10,(5,3,0))
    assert primary_stats(h)['stamina']==dict(base=100,equipment=8,perks=0,effective=108)
    assert h.stamina_base==h.starting_stamina==100 and h.attack_power==11
    initial=learning.drill_initial(h.model_dump(mode="json"),learning.protocol()["episodes"][0])
    ctx=SimulationContext.from_initial_state(initial)
    player=ctx.combatants_by_id["student"]
    player.stamina=9
    assert not can_dodge(player,0)
    player.stamina=10
    assert can_dodge(player,0) and enter_dodge(context=ctx,actor=player)
    assert player.stamina==4 and player.dodge_until_tick==2 and player.dodge_cooldown_until_tick==12
    assert not can_dodge(player,2) and not can_dodge(player,12)
    player.stamina=12
    assert not can_dodge(player,11) and can_dodge(player,12)


@pytest.mark.parametrize("paid_at,active",[(2,False),(3,True),(4,True)])
def test_contact_edge_changes_only_the_active_modifier_not_the_roll(paid_at,active):
    from app.services.combat_v2.damage_resolution import resolve_direct_damage
    h=snapshot(10)
    initial=learning.drill_initial(h.model_dump(mode="json"),learning.protocol()["episodes"][0])
    results=[]
    for paid in (False,True):
        ctx=SimulationContext.from_initial_state(initial)
        student,coach=ctx.combatants_by_id["student"],ctx.combatants_by_id["coach"]
        ctx.current_tick=paid_at
        if paid:
            assert enter_dodge(context=ctx,actor=student)
            assert student.stamina==94 and student.dodge_until_tick==paid_at+2
        ctx.current_tick=4
        results.append(resolve_direct_damage(context=ctx,source=coach,target=student,
                                             raw_power=coach.snapshot.attack_power,attack_type="basic"))
    ordinary,attempt=results
    assert ordinary.hit_roll==attempt.hit_roll
    if active:
        assert attempt.evasion>ordinary.evasion and attempt.hit_chance<ordinary.hit_chance
    else:
        assert (ordinary.evasion,ordinary.hit_chance,ordinary.outcome)==(
            attempt.evasion,attempt.hit_chance,attempt.outcome)


def practice_pairs(saves,n=10):
    # Pure fit fixture: it never causes an attack, server write or promotion.
    return [dict(valid=True,base=dict(eligible=1,damage=8,stamina=0),
                 explore=dict(attempts=1,confirmed=int(i<saves),damage=0 if i<saves else 8,stamina=6,
                              detail=dict(view=dict(variant='hook',ticks_to_contact=0)))) for i in range(n)]


@pytest.mark.parametrize("n,saves,wanted",[(7,3,False),(8,1,False),(10,2,True)])
def test_action_has_own_paired_support_not_one_lucky_save(n,saves,wanted):
    rows=practice_pairs(saves,n)
    p=curriculum.fit(rows,42,digest(rows),0.20,digest(["controlled"]))
    assert validate_policy(p,42) and not validate_policy(p,43)
    view=dict(variant="hook",ticks_to_contact=0,reserve=True,in_reach=True)
    assert choose(p,view) is wanted
    for change in (dict(variant="heavy"),dict(ticks_to_contact=1),dict(reserve=False),dict(in_reach=False)):
        assert not choose(p,{**view,**change})
    for key,value in (('n',True),('saves',n+1),('threshold',-1)):
        altered=deepcopy(p)
        altered['parameters']['hook:0'][key]=value
        del altered["checksum"]
        altered["checksum"]=digest(altered)
        assert not validate_policy(altered,42)


def test_separated_curricula_and_frozen_v1():
    s=snapshot(10).model_dump(mode="json")
    other=snapshot(10,hid=990).model_dump(mode="json")
    v1=learning.protocol()
    assert digest(v1)=='6bebecfc04c8720e409826428d7049348665514cb9485157b1883e0e758f2a41'
    a,b=learning.lesson_protocol(s),learning.lesson_protocol(other)
    assert a==learning.lesson_protocol(s)
    assert len({r["seed"] for p in (v1,a,b) for r in p["episodes"]})==960
    assert {r["coach_pool"] for r in a["episodes"]}=={0,1,2}
    with pytest.raises(ValueError,match="BINDING"):
        learning.run_block(s,s["hero_id"],b,None)
    with pytest.raises(ValueError,match="BINDING"):
        learning.run_block(s,s["hero_id"],{**a,"minimum_saves":0},None)


def test_previously_sealed_v1_block_and_v2_continuation_do_not_cross():
    s=snapshot(10).model_dump(mode="json")
    old=learning.run_block(s,s["hero_id"],learning.protocol(),None)
    assert old["next_block"]==1 and not old["complete"]
    with pytest.raises(ValueError,match="CONTINUATION"):
        learning.run_block(s,s["hero_id"],learning.lesson_protocol(s),old)
