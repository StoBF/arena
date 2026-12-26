import copy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import pytest
from app.domain.management_health import health_reference
from app.services.combat_v2.hero_combat_input import capture_hero_combat_input, RaidProjectionContext
from app.services.combat_v2.hero_combat_resolver import resolve_hero_combat
from app.services.combat_v2.raid_profile_contract import RAID_FULL, CAPABILITIES, PRIMARY, RaidAdmissionError
from app.services.combat_v2.runtime_models import ActiveEffectRuntime
from app.services.combat_v2.simulation_context import SimulationContext
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.simulation_persistence import CombatV2SimulationPersistenceService
from app.services.combat_v2.periodic_runtime import resolve_due_periodic_ticks
from app.services.combat_v2.raid_outcome import settlement_projection
from app.services.combat_v2.replay_versioning import evaluate_manifest_compatibility
from app.services.combat_v2.anatomy_policy import ZONES
from app.schemas.combat_v2_replay import InitialBattleState, ReplayManifest, BattleSummary
from tests.perk_numeric_fixtures import hero_fixture, row, digest
from tests.test_combat_v2_skill_snapshot_diagnostics import _catalog

def hero(perks=(),equipment=False,ident=1):
    h=hero_fixture(perks,equipment=equipment,ident=ident)
    h.current_hp=0;h.max_hp_override=None
    h.is_dead=h.is_permadead=h.is_deleted=h.is_on_auction=False
    if equipment:
        from app.core.item_stat_map import ITEM_BONUS_STAT_MAP
        for k in ITEM_BONUS_STAT_MAP:
            if not hasattr(h.equipment_items[0].item,k):setattr(h.equipment_items[0].item,k,0)
    h.current_hp=health_reference(h).max_hp
    return h

def resolve(h):
    return resolve_hero_combat(capture_hero_combat_input(h,profile=RAID_FULL),RaidProjectionContext(0,None)).to_snapshot()

def state(*,legacy=False):
    left=resolve(hero([row({'defense':10,'defense_pct':.5})],equipment=True))
    right=resolve(hero(ident=2)).model_copy(update=dict(team_id='b',spawn_x_cm=900))
    participants=[left,right]
    if legacy: participants=[p.model_copy(update={'hero_stat_contract':None}) for p in participants]
    return InitialBattleState(schema_version=2 if legacy else 3,replay_schema_version=2 if legacy else 3,
        event_schema_version=2,checkpoint_schema_version=2,anatomy_version=2,zone_order=list(ZONES),
        **({} if legacy else dict(combat_profile=RAID_FULL,required_capabilities=list(CAPABILITIES))),
        battle_uuid='gate2a-synthetic',mode='raid',arena_id='arena_skirmish_v2',tick_rate=10,sim_version='combat_v2_phase1',
        seed_fingerprint='gate2a-fixed',snapshot_checksum=digest([p.model_dump(mode='json') for p in participants]),participants=participants)

def package(initial,result):
    persistence=CombatV2SimulationPersistenceService(None)
    checkpoints=persistence._build_checkpoints(initial_state=initial,simulation_result=result)
    prepared=ReplayManifest(**{k:getattr(initial,k) for k in ['schema_version','replay_schema_version','event_schema_version','checkpoint_schema_version','anatomy_version','combat_profile','required_capabilities','battle_uuid','mode','arena_id','arena_version','arena_checksum','sim_version','tick_rate','seed_fingerprint','snapshot_checksum']},
        initial_state=initial,summary=BattleSummary(battle_uuid=initial.battle_uuid,status='prepared'))
    manifest=persistence._build_completed_manifest(prepared_manifest=prepared,simulation_result=result,checkpoints=checkpoints)
    return dict(manifest=manifest.model_dump(mode='json'),initial_state=initial.model_dump(mode='json'),events=[e.model_dump(mode='json') for e in result.events],checkpoints=[c.model_dump(mode='json') for c in checkpoints],final_combatant_states=result.final_combatant_states)

def test_effective_once_and_runtime_consumers():
    p=resolve(hero([row({'defense':10,'defense_pct':.5,'stamina':10})],True))
    c=p.hero_stat_contract
    assert c['innate']['defense']==20 and c['equipment']['defense']==7
    assert c['effective']['defense']==p.defense_base==56
    assert p.stamina_base==p.starting_stamina==100
    assert p.equipment_bonus=={} and 'defense' not in p.perk_bonus
    from app.services.combat_v2.stat_formulas import _stat_total
    from app.services.combat_v2.stat_coupling import _stat_total as coupling_total
    for key in PRIMARY: assert _stat_total(p,key)==coupling_total(p,key)==c['effective'][key]

@pytest.mark.parametrize('key',PRIMARY)
def test_valid_zero_not_default(key):
    h=hero();setattr(h.stats,key,0);h.current_hp=0;h.current_hp=health_reference(h).max_hp
    assert getattr(resolve(h),key+'_base')==0

@pytest.mark.parametrize('bad',[None,True,'12',1.5,float('nan'),float('inf'),10**78])
def test_bad_numeric_admission(bad):
    h=hero();h.stats.stamina=bad
    with pytest.raises(RaidAdmissionError):resolve(h)

def test_high_generation_and_override():
    h=hero();h.hero_generation_level=10000;h.stats.health=1000000;h.current_hp=0;h.current_hp=health_reference(h).max_hp
    p=resolve(h);assert p.max_hp>1000000 and p.health_base==1000000
    h.max_hp_override=80;h.current_hp=80
    assert resolve(h).max_hp==resolve(h).starting_hp==80

def skill():
    catalog=_catalog('fixture_bolt');catalog.metadata_json={'range_cm':1200}
    return NS(id=101,skill_code='fixture_bolt',slot_index=0,is_active=True,source_type='GENERATION',payload_json={},power_value=18,
        cooldown_value=1.0,stamina_cost_value=5,radius_value=0,duration_value=0,catalog_entry=catalog,
        effects=[NS(id=11,effect_type='damage',effect_target='health',effect_value=18,effect_scaling_json={})])

def test_required_skill_preserved_and_unknown_rejected():
    h=hero();h.skills=[skill()];p=resolve(h)
    assert len(p.skills)==1 and p.skills[0].skill_instance_id==101 and p.skills[0].effects[0].magnitude==18
    h.skills[0].effects[0].effect_type='limb_regeneration'
    with pytest.raises(RaidAdmissionError,match='REQUIRED_SKILL'):resolve(h)

@pytest.mark.parametrize('bad',[True,'10',float('nan'),float('inf'),10**78,-1])
def test_required_numeric_skill_never_coerced_or_clamped(bad):
    h=hero();h.skills=[skill()];h.skills[0].stamina_cost_value=bad
    with pytest.raises(RaidAdmissionError):resolve(h)

def test_source_freeze_and_consumer_copies():
    h=hero([row({'health':10})],True)
    captured=capture_hero_combat_input(h,profile=RAID_FULL)
    context=RaidProjectionContext(0,None)
    resolved=resolve_hero_combat(captured,context)
    before=resolved.to_snapshot().model_dump(mode='json')
    h.stats.health=100000;h.perks[0].perk.modifiers.clear();h.equipment_items.clear()
    assert resolve_hero_combat(captured,context)==resolved
    resolved.to_snapshot().hero_stat_contract['effective']['health']=0
    assert resolved.to_snapshot().model_dump(mode='json')==before

def test_unloaded_and_inactive_capabilities():
    h=hero();h.skills=None
    with pytest.raises(RaidAdmissionError,match='LOADOUT'):resolve(h)
    h.skills=[skill()];h.skills[0].effects=None
    with pytest.raises(RaidAdmissionError,match='LOADOUT'):resolve(h)
    h.skills[0].is_active=False
    assert resolve(h).skills==[]

@pytest.mark.parametrize('modifiers',[{'future_perk':1},{'attack':float('inf')},{'defense_pct':-1}])
def test_unsupported_required_perk_rejects(modifiers):
    with pytest.raises(RaidAdmissionError,match='REQUIRED_PERK'):resolve(hero([row(modifiers)]))

@pytest.mark.parametrize('legacy',[False,True])
@pytest.mark.parametrize('kind',['heal','damage'])
def test_periodic_amounts_and_missing_hp(legacy,kind):
    ctx=SimulationContext.from_initial_state(state(legacy=legacy));target=ctx.combatants_by_id['hero:1'];target.hp-=50
    target.active_effects.append(ActiveEffectRuntime('periodic','hero:2','hero:1',101,kind,'health','buff' if kind=='heal' else 'debuff',20,1,0,10,next_tick_at=1,payload={'tick_interval_ticks':2}))
    ctx.current_tick=1;before=target.hp
    ticks=resolve_due_periodic_ticks(context=ctx)
    from app.services.combat_v2.stat_coupling import mitigate_periodic_damage
    expected=20 if not legacy and kind=='heal' else mitigate_periodic_damage(20,target=target.snapshot,true_damage=False)
    assert ticks[0].applied_amount==expected
    assert ctx.events[-1].payload['amount']==expected
    assert target.hp==before+(expected if kind=='heal' else -expected)
    assert target.active_effects[0].next_tick_at==3 and target.active_effects[0].expires_at_tick==10
    if kind=='heal':
        target.hp=target.snapshot.max_hp-1;ctx.current_tick=3
        assert resolve_due_periodic_ticks(context=ctx)[0].applied_amount==1

@pytest.mark.parametrize('mode,winner',[('timeout','b'),('boss_dead','a'),('raiders_dead','b'),('both_dead','a'),('technical',None)])
def test_outcomes_consistent_everywhere(monkeypatch,mode,winner):
    initial=state();kernel=CombatV2SimulationKernel(max_ticks=1)
    if mode!='timeout':
        def tick(ctx):
            if mode=='technical':raise RuntimeError('synthetic worker failure')
            for actor in ctx.combatants_by_id.values():
                if mode=='both_dead' or (mode=='boss_dead')==(actor.snapshot.team_id=='b'): actor.hp=0;actor.state='dead'
        monkeypatch.setattr(kernel,'_process_tick',tick)
    result=kernel.run_battle(initial);assert result.winner_team==winner
    data=package(initial,result);manifest=ReplayManifest.model_validate(data['manifest'])
    assert data['events'][-1]['payload']['winner_team']==manifest.summary.winner_team==winner
    projection=settlement_projection(initial,result,manifest)
    assert projection['combat_valid']==(mode!='technical') and not projection['progression_authorized']

def test_new_contract_roundtrip_and_rejections():
    initial=state();result=CombatV2SimulationKernel(max_ticks=30).run_battle(initial);data=package(initial,result)
    assert evaluate_manifest_compatibility(data['manifest']).ok
    assert ReplayManifest.model_validate(data['manifest']).model_dump(mode='json')==data['manifest']
    for mutation in [dict(replay_schema_version=4),dict(event_schema_version=3),dict(required_capabilities=['future']),dict(combat_profile='future')]:
        bad=copy.deepcopy(data['manifest']);bad.update(mutation)
        assert not evaluate_manifest_compatibility(bad).ok
        with pytest.raises(ValueError):ReplayManifest.model_validate(bad)
    out=Path(__file__).resolve().parents[2]/'artifacts/canon-reconciliation/r2c-gate2a'
    (out/'new-profile-replay.json').write_text(json.dumps(data,sort_keys=True),encoding='utf-8')

def test_persisted_reader_and_prepared_builder():
    from app.services.combat_v2.room_bridge import CombatV2RoomBridge
    from app.services.combat_v2.replay_versioning import evaluate_persisted_compatibility
    initial=state();manifest=CombatV2RoomBridge(None)._build_prepared_manifest(initial)
    raw=manifest.model_dump(mode='json')
    row=NS(**{k:raw[k] for k in ('replay_schema_version','event_schema_version','checkpoint_schema_version','arena_schema_version','engine_version','battle_uuid')})
    assert evaluate_persisted_compatibility(row,raw).ok
    assert not evaluate_persisted_compatibility(row).ok
    bad=copy.deepcopy(raw);bad['initial_state']['participants'][0]['hero_stat_contract']['version']=99
    assert not evaluate_persisted_compatibility(row,bad).ok
    row.event_schema_version=1
    assert not evaluate_persisted_compatibility(row,raw).ok

def test_exceptional_hero_executes_without_normalizing_innate():
    h=hero();h.hero_generation_level=10000;h.stats.health=1000000;h.current_hp=0;h.current_hp=health_reference(h).max_hp
    rare=resolve(h);initial=state().model_copy(update={'participants':[rare,state().participants[1]]})
    result=CombatV2SimulationKernel(max_ticks=60).run_battle(initial)
    assert result.end_reason!='technical_failure' and rare.hero_stat_contract['innate']['health']==1000000
