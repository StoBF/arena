"""Paired ordinary rooms. Practice and ordinary rooms never call a publisher."""
from experiment_tools import *
from tests.stage3_1_trace import install_trace
from statistics import mean

protocol=get('experiment-protocol.json')
heroes=get('experiment-heroes.json')
assert digest(protocol)==(D/'experiment-protocol.sha256').read_text().split()[0]
assert [digest(h) for h in heroes]==protocol["snapshots_sha256"]
def fight(spec,arm,policy=None,stage='development',suppress=None):
    hero=heroes[spec["hero"]]
    initial=ordinary(hero,heroes[spec["opponent"]],spec["side"],spec["room"])
    name=str(spec["room"])+'-'+arm
    kernel=CombatV2SimulationKernel()
    if policy:kernel.dodge_policies={hero['hero_id']:policy}
    rule=arm if arm in ('always','hook','heavy','contact') else None
    trace=install_trace(kernel,run=name,hero_id=hero["hero_id"],comparator=rule,suppress=suppress)
    t=time.perf_counter();cpu=time.process_time()
    sim=kernel.run_battle(initial)
    tf=time.perf_counter()-t; cpuf=time.process_time()-cpu
    logged=trace.export(sim)
    events=[e.model_dump(mode='json') for e in sim.events]
    holder=logged['combatant']
    incoming=sum(e['payload']['amount'] for e in events if e['event_type']=='DAMAGE' and holder in e['target_ids'])
    outgoing=sum(e['payload']['amount'] for e in events if e['event_type']=='DAMAGE' and holder==e['actor_combatant_id'])
    total=logged['totals']
    spent=sum(e['payload']['amount'] for e in events if e['event_type']=='STAMINA_SPENT' and holder==e['actor_combatant_id'])
    active=sum(e['payload']['amount'] for e in events if e['event_type']=='STAMINA_SPENT' and holder==e['actor_combatant_id'] and e['payload']['reason']=='dodge_attempt')
    value=outgoing-incoming-legacy.STAMINA_PRICE*active
    record=dict(arm=arm,room=spec['room'],hero=spec['hero'],opponent=spec['opponent'],side=spec['side'],seed=initial.seed_fingerprint,
      battle=initial.battle_uuid,snapshot=initial.snapshot_checksum,normalized=digest([s.model_dump(mode='json') for s in initial.participants]),
      policy=policy['checksum'] if policy else None,events=len(events),ticks=sim.total_ticks,
      event_hash=digest(events),terminal=digest([r.model_dump(mode="json") if hasattr(r,"model_dump") else r for r in sim.final_combatant_states]),
      incoming=incoming,outgoing=outgoing,all_sta=spent,dodge_sta=active,utility=value,
      won=int(sim.winner_team==spec['side']),stalled=int(sim.total_ticks>=kernel.max_ticks),
      time_s=tf,cpu_s=cpuf,**total)
    for k in (0,1):
        record['opportunities_'+str(k)]=sum(r['eligible'] and r['first_view']['ticks_to_contact']==k for r in logged['rows'])
    return record,logged,events

def run(stage):
    lives=[]
    if stage=='final':
        frozen=get('experiment-lock.json')
        assert frozen['protocol']==digest(protocol)
        assert sorted(frozen['seals'])==sorted(str(i) for i in range(10,17))
        assert digest(get("experiment-development.json"))==frozen["development"]
    t=time.perf_counter()
    for spec in protocol[stage]:
        prepared={}
        if stage=='final':
            prep=get(f"experiment-lessons/{spec['hero']}/seal.json")
            assert digest(prep)==frozen["seals"][str(spec['hero'])]
            prepared=dict(stage3=prep['stage3'],candidate=prep['candidate'])
        fights={}
        for arm in protocol['control_arms' if stage=='development' else 'final_arms']:
            key=f"experiment-{stage}/{spec['room']}-{arm}.json"
            if (D/key).exists():
                bundle=get(key)
                assert bundle['record']['room']==spec['room'] and bundle['record']['arm']==arm
                record=bundle['record']
            else:
                record,observed,_=fight(spec,arm,prepared.get(arm),stage)
                keep(key,dict(record=record,observed=observed))
            fights[arm]=record
            print(stage,record['room'],arm,record['opportunities'],record['attempts'],record['confirmed'],record['ticks'],round(record['time_s'],2),flush=True)
            if time.perf_counter()-t>protocol['budget']['wall_seconds']:raise TimeoutError('protocol budget')
        if stage=='final':
            for key in ('event_hash','terminal'):
                assert fights['restored'][key]==fights['baseline'][key]
            fights['applied']='candidate' if prep['promoted'] else 'baseline'
        lives.append(dict(spec=spec,fights=fights))
    if stage=='development':
        scores={arm:mean(x['fights'][arm]['utility'] for x in lives) for arm in protocol['control_arms'][1:]}
        print(scores)
        out=dict(comparator=max(scores,key=scores.get),scores=scores,rows=lives)
    else:
        out=dict(rows=lives)
    keep('experiment-'+stage+'.json',out)
if __name__=='__main__':run(sys.argv[1])
