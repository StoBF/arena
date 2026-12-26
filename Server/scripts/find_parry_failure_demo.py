"""Crowded multi-opponent fixture; legal AI only, no forced failure."""
import json
from scripts.audit_defense_matrix import fixture
from scripts.validate_parry import OUT,run,analyze
from tests.test_combat_v2_phase3a import _skill
from app.services.combat_v2.runtime_models import CompiledEffect


def main():
    for number in range(20):
        state=fixture('mixed_5v5',f'parry-crowded-{number:03}')
        actors=[];slots={'a':0,'b':0}
        for actor in state.participants:
            team=actor.team_id;i=slots[team];slots[team]+=1
            skills=[]
            if i==2:
                skills=[_skill(skill_instance_id=900+(0 if team=='a' else 1),skill_code='pressure_projectile',
                    cast_type='CAST',cast_time_ticks=2,cooldown_ticks=9,stamina_cost=7,range_cm=900,
                    base_power=30,effects=[CompiledEffect(effect_row_id=1,effect_type='damage',effect_target='health',magnitude=30)],
                    metadata={'uses_projectile':True,'projectile_speed_cm_per_tick':160,'impact_multiplier':1.0})]
            actors.append(actor.model_copy(update={'max_hp':800,'starting_hp':800,'attack_power':35,'defense_base':0,
                'agility_base':45,'vision_base':40,'stamina_base':180,'starting_stamina':180,
                'primary_role':'SUPPORT' if skills else 'STRIKER' if i%2 else 'VANGUARD','skills':skills,
                'preferred_range_cm':700 if skills else 130,
                'basic_attack_interval_ticks':8+i%3,'spawn_x_cm':(-650 if team=='a' else 150) if skills else (-300 if team=='a' else -200),
                'spawn_z_cm':-1200+i*80,'spawn_facing_deg':0 if team=='a' else 180}))
        state=state.model_copy(update={'participants':actors})
        a,prevented=run(state)
        data=a.model_dump(mode='json',exclude={'decision_trace'})
        data.update(initial_state=state.model_dump(mode='json'),decision_trace=a.decision_trace.to_dict())
        metrics,attempts,declines=analyze(data,prevented)
        print(number,metrics['parry_attempts'],metrics['parry_failures'],metrics['coverage'],flush=True)
        if 'failed_then_hit' not in metrics['coverage']: continue
        b,repeated=run(state)
        assert a.model_dump(mode='json',exclude={'decision_trace'})==b.model_dump(mode='json',exclude={'decision_trace'})
        assert a.decision_trace.to_dict()==b.decision_trace.to_dict() and prevented==repeated
        name=f'crowded-{number:02}'
        metrics.update(replay=name,deterministic=True)
        (OUT/f'{name}-replay.json').write_text(json.dumps(data,indent=2))
        (OUT/'crowded-metrics.json').write_text(json.dumps(metrics,indent=2))
        (OUT/f'{name}-prevented.json').write_text(json.dumps(prevented,indent=2))
        sample=next(e for e in data['events'] if e['event_type']=='PARRY_FAILED' and e['tick']==metrics['coverage']['failed_then_hit'])
        (OUT/'sample-failed.json').write_text(json.dumps({'replay':name,**sample},indent=2))
        return
    raise AssertionError('No failed parry followed by an incoming hit in bounded search')


if __name__=='__main__': main()
