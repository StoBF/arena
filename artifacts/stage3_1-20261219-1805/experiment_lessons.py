"""One immutable receipt per scheduled hero. Never fit from a final fight."""
from experiment_tools import *
from copy import deepcopy
from app.services.combat_v2 import dodge_curriculum as curriculum
from app.services.combat_v2 import dodge_policy
from importlib.metadata import version

study=get('experiment-protocol.json')
heroes=get('experiment-heroes.json')
assert digest(study)==(D/'experiment-protocol.sha256').read_text().split()[0]
assert [digest(h) for h in heroes]==study["snapshots_sha256"]
dev=get('experiment-development.json')
assert dev['comparator']==curriculum.CONTROL
run=D/'experiment-lessons'
run.mkdir(exist_ok=True)
from datetime import datetime,timezone

def v1_shadow(h,plan,rows):
    """Old, unmodified fit, selection and decision gate on matched personal samples.
    A diagnostic, never a publishable decision or substitute for an archived version.
    """
    base=legacy.protocol()
    train=rows[:96]
    h_id=h['hero_id']
    versions=[legacy._fit(train,h_id,digest(train),k) for k in (0,8)]
    calls=864
    def trial(spec,policy,base):
        nonlocal calls
        # A v1 policy is variant-only for *both* ticks. With no opportunity
        # or one known declined variant the trajectory must remain unchanged.
        sample=base["detail"]
        if not base["eligible"] or (base["eligible"]==1 and sample and
                not (dodge_policy.choose(policy,sample["view"]) if policy else
                     sample["view"]["variant"]=="heavy")):
            return base
        calls+=1
        if calls>study["budget"]["max_practice_kernel_runs_per_hero"]:
            raise RuntimeError("Kernel budget exhausted")
        init=legacy.drill_initial(h,spec)
        return legacy.episode(init,'candidate' if policy else 'rule',policy,
                              ticks=8 if spec['pattern'] in ('step','approach') else 6,verify_pair=True)
    selection=[]
    for j in range(96,128):
        r=rows[j]
        spec=plan["episodes"][j]
        selection.append(dict(r,v0=trial(spec,versions[0],r["base"]),v1=trial(spec,versions[1],r["base"])))
    scores=[legacy._selection_score(selection,key) for key in ('v0','v1')]
    selected=versions[int(scores[1]>scores[0])]
    keep(f"experiment-lessons/{h_id-1}/shadow-selected.json",dict(candidate=selected,scores=scores))
    held=[]
    for j in range(128,320):
        spec=plan["episodes"][j]
        candidate=trial(spec,selected,rows[j]["base"])
        heavy=trial(spec,None,rows[j]["base"])
        r=dict(rows[j],rule=heavy,after=candidate)
        for t in (heavy,candidate):
            if t['unknown'] or t["attempts"]!=t["activated"] or t["prefix"]!=r["base"]["prefix"]:
                r['valid']=False
            if t['attempts'] and (not t["detail"] or not r["base"]["detail"] or
                    t['detail'].get("draw")!=r["base"]["detail"].get("draw")):
                r['valid']=False
        held.append(r)
    shadow=train+selection+held
    report=legacy._report(shadow,selected,base)
    keep(f'experiment-lessons/{h_id-1}/shadow-pairs.json',shadow)
    return dict(candidate=selected,measured_report=report,promoted=report["promoted"],selection=scores,
                actual_kernel_runs_including_v2=calls)

def one(i):
    h=heroes[i]
    root=f'experiment-lessons/{i}/'
    assert h['hero_id']==i+1
    if (D/(root+'seal.json')).exists():
        return get(root+'seal.json')
    plan=legacy.lesson_protocol(h)
    keep(root+'curriculum.json',plan)
    state=None; metrics=[]
    for block in range(plan["blocks"]):
        start=time.perf_counter();cpu=time.process_time()
        state=legacy.run_block(h,h['hero_id'],plan,state)
        metrics.append(dict(seconds=time.perf_counter()-start,cpu=time.process_time()-cpu))
        if block==15:
            assert len(state['rows'])==128 and not state["complete"]
            keep(root+'selected.json',dict(consumed=len(state['rows']),selection=state['selection_scores'],
                                          candidate=state['candidate'],seal=state['seal']))
        if block>=16:
            assert get(root+'selected.json')['seal']==state['candidate']['checksum']
        if (block+1)%10==0:print('personal lesson',i,block+1,flush=True)
    assert state["complete"]
    rows=state["rows"]
    report=state['report']
    assert digest(rows)==report["evidence_digest"]
    assert report==legacy._report(rows,state['candidate'],plan)
    assert validate_policy(state["candidate"],h["hero_id"])
    assert state['candidate']['training_digest']==digest(rows[:96])
    keep(root+'pairs.json',rows)
    keep(root+'v2-measurements.json',dict(candidate=state['candidate'],report=report))
    previous=v1_shadow(h,plan,rows)
    keep(root+'shadow.json',previous)
    timing={}
    for split in ('train','selection','sealed'):
        valid=[r for r in rows if r['valid'] and r['split']==split and r['base']['eligible']]
        timing[split]=dict(Counter(f"{r['variant']}:{r['base']['detail']['active_tick']-r['base']['detail']['opportunity_tick']}" for r in valid))
    seal=dict(hero=i,profile=digest(h),study=digest(study),plan=digest(plan),
              candidate=state["candidate"],promoted=report["promoted"],delivered=report["delivered"],
              timing=timing,reason=report["reason"],report=report,shadow=previous,
              stage3=previous["candidate"] if previous["promoted"] else None,
              note="shadow v1 controller not published; v2 assessed against development contact rule; no individual v1 result carried across heroes")
    keep(root+'seal.json',seal)
    if not (D/(root+'metrics.json')).exists():keep(root+'metrics.json',metrics)
    print("sealed",i,report['reason'],timing,flush=True)
    return seal

def main():
    before=time.perf_counter()
    files={}
    for i in sorted(set(t['hero'] for t in study["final"])):
        start=time.perf_counter();c=time.process_time()
        result=one(i)
        files[str(i)]=digest(result)
        path=f'experiment-lessons/{i}/cost.json'
        if not (D/path).exists():keep(path,dict(seconds=time.perf_counter()-start,cpu=time.process_time()-c))
        assert time.perf_counter()-before<study['budget']['wall_seconds']
    checks={}
    for key in ('seed','battle_uuid','input_digest'):
        seq=[r[key] for i in files for r in get(f'experiment-lessons/{i}/pairs.json')]
        assert len(seq)==len(set(seq))==2240
        checks[key]=len(set(seq))
    normalized=[]
    for i in files:
        h=heroes[int(i)]
        for spec in legacy.lesson_protocol(h)['episodes']:
            a=legacy.drill_initial(h,spec)
            normalized.append(digest([p.model_dump(mode='json',exclude={'display_name','hero_id','combatant_id','user_id'}) for p in a.participants]))
    dup=len(normalized)-len(set(normalized))
    checks["normalized_distinct_excluding_seed_name_and_all_ids"]=len(set(normalized))
    checks["normalized_duplicates"]=dup
    assert dup==0
    lock=dict(protocol=digest(study),development=digest(dev),seals=files,checks=checks,
              frozen_at=datetime.now(timezone.utc).isoformat())
    print('lock',keep('experiment-lock.json',lock),flush=True)

if __name__=='__main__':main()
