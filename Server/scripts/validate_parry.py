"""Natural AI parry matrix, repeated streams and isolated counterfactual audit."""
import copy
import json
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from app.services.combat_v2 import simulation_kernel as K
from app.services.combat_v2.damage_resolution import resolve_direct_damage
from app.services.combat_v2.effect_runtime import current_attack_power
from scripts.audit_defense_matrix import fixture

OUT=Path(__file__).resolve().parents[2]/'artifacts'/'parry-validation'


def run(state):
    prevented=[]
    original=K.try_resolve_parry
    def observe(**kw):
        result=original(**kw)
        if result:
            # Audit only, AFTER the decision and intercept. Isolated defender
            # has no guard; the pure damage query never applies HP or impact.
            target=copy.deepcopy(kw['target'])
            target.guard_active=False
            c=kw['context'];source=kw['source']
            resolution=resolve_direct_damage(context=c,source=source,target=target,
                raw_power=max(1,int(current_attack_power(source))),attack_type='basic')
            prevented.append(dict(tick=c.current_tick,source=source.snapshot.combatant_id,
                target=target.snapshot.combatant_id,damage=resolution.final_damage,outcome=resolution.outcome))
        return result
    with patch.object(K,'try_resolve_parry',observe):
        result=K.CombatV2SimulationKernel(max_ticks=1800).run_battle(state,enable_decision_trace=True)
    return result,prevented


def analyze(data,prevented):
    events=data['events'];rows=data['decision_trace']['rows'];counts=Counter(e['event_type'] for e in events)
    starts={e['payload']['attack_seq']:e for e in events if e['event_type']=='PARRY_START'}
    by=defaultdict(Counter);coverage={};opportunities=set();last_damage=0;longest=0
    for row in rows:
        p=row.get('raw_payload') or {}
        if row.get('reason')=='parry_decision':
            if p.get('parry_available'): opportunities.add((row['actor'],p['attack_seq'],p['observed_attack_variant']))
            if p.get('observed_attack_variant')=='jab' and p.get('parry_rejected_reason')=='too_late': coverage.setdefault('jab_too_fast',row['tick'])
    for _,_,variant in opportunities: by[variant]['opportunities']+=1
    for e in events:
        p=e['payload'];tick=e['tick'];kind=e['event_type']
        if kind in {'DAMAGE','HAZARD_DAMAGE'} and p.get('amount',0)>0:
            longest=max(longest,tick-last_damage);last_damage=tick
        if kind=='PARRY_START': by[p['attack_variant']]['attempts']+=1
        if kind=='PARRY':
            by[p['attack_variant']]['successes']+=1
            assert p['parry_start_tick']<tick==p['attack_active_tick']
            assert p['front_arc_valid'] and p['parry_window_valid']
            cancel=next(x for x in events if x['event_type']=='ATTACK_CANCELLED' and x['payload'].get('attack_seq')==p['attack_seq'])
            assert cancel['seq']>e['seq']
            assert not any(x['tick']==tick and x['actor_combatant_id']==p['source_id'] and x['event_type'] in {'ATTACK','DAMAGE','HIT_REACTION'} for x in events)
            coverage.setdefault('success_'+p['attack_variant'],tick)
        if kind=='PARRY_FAILED':
            by[starts[p['attack_seq']]['payload']['attack_variant']]['failures']+=1
            if any(x['event_type']=='DAMAGE' and x['payload'].get('target_id')==e['actor_combatant_id'] and tick<=x['tick']<=tick+12 for x in events):
                coverage.setdefault('failed_then_hit',tick)
        if kind in {'BLOCK','PERFECT_BLOCK'}: coverage.setdefault(kind.lower(),tick)
    post=[r for r in rows if r.get('reason')=='recovery_response' and (r.get('raw_payload') or {}).get('target_attack_outcome')=='parried']
    post_opps={(r['actor'],r['target'],r['raw_payload']['target_recovery_until_tick']) for r in post if r['raw_payload']['punish_window_available']}
    attempts=[r for r in post if r['raw_payload']['chosen_action']=='punish_attack']
    declines=[r for r in post if r['raw_payload'].get('punish_rejected_reason')=='tactical_preference']
    if attempts: coverage['post_parry_punish']=attempts[0]['tick']
    if declines: coverage['post_parry_decline']=declines[0]['tick']
    coverage={key:tick for key,tick in coverage.items() if any(e['event_type']=='ATTACK' and e['tick']>tick for e in events)}
    for v in ('jab','cross','hook','heavy'): by[v]
    for row in by.values():
        row['attempt_rate']=row['attempts']/row['opportunities'] if row['opportunities'] else None
        row['success_rate']=row['successes']/row['attempts'] if row['attempts'] else None
    return dict(ticks=data['total_ticks'],end_reason=data['end_reason'],parry_opportunities=len(opportunities),
        parry_attempts=counts['PARRY_START'],parry_successes=counts['PARRY'],parry_failures=counts['PARRY_FAILED'],
        damage_prevented_counterfactual=sum(p['damage'] for p in prevented),
        post_parry_punish_opportunities=len(post_opps),post_parry_punish_attempts=len(attempts),post_parry_declines=len(declines),
        guard_entries=counts['GUARD_ENTER'],normal_blocks=counts['BLOCK'],perfect_blocks=counts['PERFECT_BLOCK'],
        longest_no_damage_interval=longest,by_variant=dict(by),coverage=coverage),attempts,declines


def main():
    OUT.mkdir(exist_ok=True);summary=[];covered=set();written=set()
    # Two seeds per fixture; adversarial multi-source failures are exercised by
    # find_parry_failure_demo.py, rather than silently injecting a failed event.
    for number in range(8):
        case=('high_agility_defender','fast_vs_heavy','counter_defender','mixed_5v5')[number%4]
        state=fixture(case,f'parry-demo-{number:03}')
        if case!='mixed_5v5':
            actors=[a.model_copy(update={'max_hp':700,'starting_hp':700,'agility_base':45,'vision_base':30,
                'stamina_base':180,'starting_stamina':180,'attack_power':18,
                'basic_attack_interval_ticks':8,'primary_role':'VANGUARD' if i==0 else 'STRIKER'}) for i,a in enumerate(state.participants)]
            state=state.model_copy(update={'participants':actors})
        a,prevented=run(state);b,again=run(state)
        assert a.model_dump(mode='json',exclude={'decision_trace'})==b.model_dump(mode='json',exclude={'decision_trace'})
        assert a.decision_trace.to_dict()==b.decision_trace.to_dict() and prevented==again
        data=a.model_dump(mode='json',exclude={'decision_trace'})
        data.update(initial_state=state.model_dump(mode='json'),decision_trace=a.decision_trace.to_dict())
        name=f'{case}-{number:02}'
        result,attempts,declines=analyze(data,prevented)
        result.update(replay=name,deterministic=True)
        summary.append(result);covered.update(result['coverage'])
        (OUT/f'{name}-replay.json').write_text(json.dumps(data,indent=2))
        (OUT/f'{name}-prevented.json').write_text(json.dumps(prevented,indent=2))
        (OUT/'metrics.json').write_text(json.dumps(summary,indent=2))
        for label,sample in [('parry',next((e for e in data['events'] if e['event_type']=='PARRY'),None)),
            ('failed',next((e for e in data['events'] if e['event_type']=='PARRY_FAILED'),None)),
            ('punish',attempts[0] if attempts else None),('decline',declines[0] if declines else None)]:
            if sample and label not in written:
                (OUT/f'sample-{label}.json').write_text(json.dumps({'replay':name,**sample},indent=2))
                written.add(label)
        print(name,json.dumps(result),flush=True)
        if number>=7 and {'success_hook','success_heavy','jab_too_fast','failed_then_hit','post_parry_punish','post_parry_decline','block','perfect_block'}<=covered: break
    assert {'success_hook','success_heavy','jab_too_fast','post_parry_punish','post_parry_decline','block','perfect_block'}<=covered,covered


if __name__=='__main__': main()
