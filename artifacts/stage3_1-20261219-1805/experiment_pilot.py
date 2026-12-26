"""Feasibility only. No evaluation heroes, no tuning by defensive outcomes."""
from experiment_tools import *

def geometry(h,i,tag):
    slow=roster(1_810_000_001,1_810_000_001,'VANGUARD',12,10,9)
    fast=roster(1_810_000_002,1_810_000_002,'STRIKER',26,15,34)
    distance=(125,139,145,151,164,172,184,222,1150)[i%9]
    seed=digest(['pilot-31',tag,h['hero_id'],i])
    initial=legacy.drill_initial(h,dict(family='lateral',reverse=i%2==0,distance=distance,offset=i-22,
                                           pattern='approach',seed=seed))
    rawbot=initial.participants[1]
    bot=(slow if distance==125 else fast).model_copy(update={k:getattr(rawbot,k) for k in (
        'combatant_id','team_id','slot_index','spawn_x_cm','spawn_z_cm','spawn_facing_deg')})
    initial=initial.model_copy(update={'participants':[initial.participants[0],bot],
           'team_b_user_ids':[bot.user_id],'snapshot_checksum':digest([seed,h,bot.model_dump(mode='json')])})
    roster_map,_=CombatRuntimeFactory.create_runtime_roster(initial)
    a,b=roster_map['student'],roster_map['coach']
    if distance<=184:
        for j in range(128):
            ctx=NS(current_tick=0,battle_uuid=str(uuid5(NAMESPACE_URL,f'{seed}-{j}')),seed_fingerprint=seed[:16])
            first=preview_basic_attack_variant(context=ctx,attacker=a,target=b).variant
            ctx.current_tick=int(distance>130)
            second=preview_basic_attack_variant(context=ctx,attacker=b,target=a).variant
            if first=='jab' and second in ('hook','heavy'):
                initial=initial.model_copy(update={'battle_uuid':ctx.battle_uuid})
                break
    k=CombatV2SimulationKernel(max_ticks=8)
    k.drill_arm='explore'
    k.dodge_policies={h['hero_id']:None}
    k.observation=CombatObservation()
    sim=k.run_battle(initial)
    item=k.dodge_counters[str(h['hero_id'])]
    strikes=[[e.actor_combatant_id,e.tick,e.payload.get('attack_variant')] for e in sim.events
        if getattr(e.event_type,'value',e.event_type)=='ATTACK_START']
    return dict(hero=h['hero_id'],initiative=h['initiative'],coach=bot.initiative,seed=seed,
             distance=distance,attacks=strikes,ledger=item)

if __name__=='__main__':
    data=get('pilot-inputs.json')
    assert len(data)==4
    wall=time.perf_counter();cpu=time.process_time()
    rows=[]
    for h in data:
        rows.extend(geometry(h,i,'pre-A') for i in range(36))
    counts=Counter((x['distance'],x['ledger']['sample']['view']['ticks_to_contact']) for x in rows if x['ledger']['sample'])
    print(counts,flush=True)
    keep('experiment-pilot-short.json',dict(rows=rows,wall=time.perf_counter()-wall,cpu=time.process_time()-cpu))
    run=[]
    for i,(l,r) in enumerate(((0,1),(2,3),(1,3),(3,0))):
        h=data[l]; opponent=data[r]
        initial=ordinary(h,opponent,'a' if i%2==0 else 'b',31001000+i)
        kernel=CombatV2SimulationKernel()
        kernel.dodge_policies={h['hero_id']:model_stub(h['hero_id'])}
        start=time.perf_counter();before=time.process_time()
        out=kernel.run_battle(initial)
        row=dict(seed=initial.seed_fingerprint,battle=initial.battle_uuid,hero=h['hero_id'],
           opponent=opponent['hero_id'],ticks=out.total_ticks,events=out.total_events,
           ledger=kernel.dodge_counters[str(h["hero_id"])],wall=time.perf_counter()-start,cpu=time.process_time()-before)
        print(i,row['ledger']['opportunities'],row['ticks'],row['wall'],flush=True)
        run.append(row)
    keep('experiment-pilot-full.json',dict(platform=platform.platform(),cpu_model=platform.processor(),rows=run))
