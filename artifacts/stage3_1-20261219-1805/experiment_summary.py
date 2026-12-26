"""Regenerate the generalization tables offline from each unique room response.
No model imports, networking, random search, settlement or hypothesis changes.
"""
from pathlib import Path
import math,hashlib,json,random
from statistics import mean,median
from collections import Counter
D=Path(__file__).resolve().parent
def read(p):return json.loads((D/p).read_bytes())
def sha(p):return hashlib.sha256((D/p).read_bytes()).hexdigest()
def digest(v):
    return hashlib.sha256(json.dumps(v,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def num(a,b):
    return round(a/b,6) if b else None
def sumstats(rows):
    if not rows:return None
    cols=('opportunities','opportunities_0','opportunities_1','attempts','confirmed','paired_confirmed','ambiguous_saves',
          'false_reactions','unknown','won','incoming','outgoing','all_sta','dodge_sta','ticks','guarded','displaced','stalled','baseline_attempts')
    totals={k:round(sum(row[k] for row in rows),6) for k in cols}
    totals.update(n=len(rows),zero_attempt_fights=sum(not row['attempts'] for row in rows),
        causal_per_opportunity=num(totals['paired_confirmed'],totals['opportunities']),
        causal_per_attempt=num(totals['paired_confirmed'],totals['attempts']),
        rate_won=num(totals['won'],len(rows)),
        avg_net_hp_after_sta=round(mean(row['utility'] for row in rows),6))
    return totals

def paired(fights,treatment,control,subset=None):
    if not fights:return None
    rows=[(r["spec"]["hero"],r["spec"]["opponent"],r["fights"][treatment],r["fights"][control]) for r in fights]
    students=sorted(set(x for x,_,_,_ in rows));opponents=sorted(set(y for _,y,_,_ in rows))
    values=[t['utility']-c['utility'] for x,y,t,c in rows]
    rng=random.Random(311219); estimates=[]
    for _ in range(2500):
        a=Counter(rng.choices(students,k=len(students)))
        b=Counter(rng.choices(opponents,k=len(opponents)))
        w=[a[x]*b[y] for x,y,_,_ in rows]
        if sum(w):estimates.append(sum(q*r for q,r in zip(w,values))/sum(w))
    estimates.sort()
    def quantile(p):
        return round(estimates[round(p*(len(estimates)-1))],6)
    costs={k:round(mean(t[k]-c[k] for _,_,t,c in rows),6) for k in (
        'ticks','outgoing','incoming','dodge_sta','won','false_reactions','stalled','displaced')}
    costs["relative_time_growth"]=round(mean((t["ticks"]-c["ticks"])/max(1,c["ticks"]) for _,_,t,c in rows),6)
    safe=(costs["relative_time_growth"]<=.05 and costs["outgoing"]>=-1 and costs["dodge_sta"]<=12
          and costs["stalled"]<=0 and costs["false_reactions"]<=0 and costs['displaced']<=0 and costs['won']>=0)
    return dict(control=control,treatment=treatment,students=len(students),opponents=len(opponents),pairs=len(rows),
                bootstrap_draws=2500,usable_cluster_draws=len(estimates),mean=round(mean(values),6),
                interval95=[quantile(.025),quantile(.975)],mean_cost_delta=costs,guardrails=safe,
                threshold_and_interval=mean(values)>=1 and quantile(.025)>0,
                per_hero={x:round(mean(t["utility"]-c["utility"] for k,_,t,c in rows if k==x),6) for x in students})
def frames_of(row):
    return [f for f in row["frames"] if "choice" in f]
def keys(frame):
    return tuple(frame[k] for k in ('tick','state_sha256','rng_sha256','prefix_length'))
def attribute(bundle,others):
    rows=bundle['observed']['rows']
    verifications=[]
    displaced=0
    for row in rows:
        charge=row['start']
        if not charge or not charge["policy"]:continue
        frame=next(f for f in frames_of(row) if f['tick']==charge['tick'])
        displaced+=int(frame["normal_choice"]!="no_guard")
        assert frame['dodge'] and frame['reserve'] and frame['visible'] and not frame['active_guard']
        assert charge['cost']==6 and math.isclose(charge['before']-charge['after'],6,rel_tol=0,abs_tol=1e-8)
        assert charge['until_exclusive']==charge['tick']+2 and charge['cooldown_until']==charge['tick']+12
        if not (row["outcome"] or {}).get('causal'):continue
        assert row["outcome"]["in_window"] and charge["tick"]<=row["outcome"]["tick"]<charge["until_exclusive"]
        matches=[]
        for other in others:
            for r in other['observed']['rows']:
                if (r['attack_seq']!=row['attack_seq'] or r['start'] or not r['outcome']
                    or r['outcome']['event']!='DAMAGE' or r['outcome']['damage']<=0):continue
                if any(keys(f)==keys(frame) and f['view']==frame['view'] and f['choice']=='baseline' for f in frames_of(r)):
                    if all(row["outcome"][k]==r["outcome"][k] for k in ('hit_key','hit_roll')):
                        matches.append((other['record']['arm'],r['outcome']['damage']))
        verifications.append(dict(seq=row["attack_seq"],tick=charge['tick'],witnesses=matches,
                 paired=bool(matches),draw=row['outcome']['hit_key'],predecision=keys(frame)))
    r=dict(bundle['record'])
    assert len(verifications)==r['confirmed']
    r["displaced"]=displaced
    r["paired_confirmed"]=sum(z['paired'] for z in verifications)
    r["ambiguous_saves"]=len(verifications)-r["paired_confirmed"]
    r["contact_checks"]=verifications
    return r
def describe(rows):
    return dict(count=len(rows),cpu=round(sum(r['cpu_s'] for r in rows),3),
        wall=round(sum(r['time_s'] for r in rows),3),max=round(max(r['time_s'] for r in rows),3),
        median=round(median(r['time_s'] for r in rows),3))

def compact_traces(files):
    out={}
    for path in files:
        t=read(path)["observed"]
        rows=[]
        for r in t["rows"]:
            # Preserve skipped signals and failed activations, not just successes.
            entry={k:v for k,v in r.items() if k not in ("run","target","battle","hero_id","frames")}
            entry["frames"]=[f for f in r["frames"] if f.get("choice") is not None]
            if not entry["frames"] and r["frames"]:
                entry["frames"]=[r["frames"][-1]]
            entry["uncondensed_frames"]=len(r["frames"])
            rows.append(entry)
        out[t["run"]]=dict(battle=t["battle"],hero=t["hero_id"],target=t["combatant"],
            comparator=t["comparator"],truncated=t["truncated"],rng=t["rng"],rows=rows)
    return out
def build():
    study=read('experiment-protocol.json')
    dev=read('experiment-development.json')
    lock=read('experiment-lock.json')
    assert lock['protocol']==sha('experiment-protocol.json') and lock['development']==digest(dev)
    assert lock['checks']['normalized_duplicates']==0
    assert sha('experiment-heroes.json')==study["source_order_sha256"]
    assert digest(study)==(D/'experiment-protocol.sha256').read_text().split()[0]
    lessons={}
    cells=Counter(); openings=Counter(); strata={}; selection_disagreements=0
    for i,seal in sorted(lock['seals'].items()):
        path=f"experiment-lessons/{i}/"
        measured=read(path+'seal.json')
        assert digest(measured)==seal
        rows=read(path+'pairs.json')
        assert digest(rows)==measured['report']['evidence_digest']
        assert digest(rows[:96])==measured["candidate"]["training_digest"]
        assert read(path+'selected.json')['seal']==measured['candidate']['checksum']
        assert measured['candidate']['protocol_digest']==sha(path+'curriculum.json')
        decisions=[]
        for key,cell in measured['candidate']['parameters'].items():
            if cell['n']>=8 and cell['saves']>=2 and cell['score']>cell['threshold']:decisions.append(key)
        for row in rows:
            base=row['base']
            if row["split"]=="selection":
                selection_disagreements+=int(row["v0"]["event_digest"]!=row["v1"]["event_digest"])
            openings[(row['split'],row['pattern'])]+=1
            for name in ('base','explore','rule','after'):
                if name not in row:continue
                v=row[name]
                k='/'.join((row["split"],row['pattern'],name))
                counts=strata.setdefault(k,Counter())
                counts["scheduled"]+=1
                if not row['valid']:
                    counts["excluded"]+=1
                    continue
                for col in ("eligible","attempts","confirmed","damage","stamina","late","guarded",
                            "insufficient_stamina","unknown","blocked","truncated","stalled","interrupted"):
                    counts[col]+=v[col]
                if v["attempts"]:
                    detail=v["detail"]
                    counts["activation_ttc_"+str(detail["view"]["ticks_to_contact"])]+=1
                    counts["paid_"+detail["outcome"]["event"]]+=1
                    counts["passive_paid_dodge"]+=int(detail["outcome"]["event"]=="DODGE" and not v["confirmed"])
            if row['valid'] and base['eligible']:
                s=base['detail']
                cells[(row['split'],row['variant'],s['active_tick']-s['opportunity_tick'])]+=1
            for arm in ('explore','v0','v1','after','rule'):
                v=row.get(arm)
                if v and row['valid'] and v['confirmed']:
                    assert v['detail']['outcome']['causal'] and v['detail']['draw']==base['detail']['draw']
                    assert base['detail']['outcome']['event']=='DAMAGE' and base['detail']['outcome']['damage']>0
                    assert base['damage']>v['damage']
        lessons[i]=dict(**measured,cost=read(path+'cost.json'),supported_choices=decisions,source=path+'pairs.json')
    final=read('experiment-final.json')['rows']
    assert [r['spec'] for r in final]==study['final']
    assert len(set(r['fights']['baseline']['normalized'] for r in final))==len(final)
    assert len(set(r['fights']['baseline']['seed'] for r in final))==len(final)
    assert not set(r['fights']['baseline']['seed'] for r in final)&set(r['fights']['baseline']['seed'] for r in dev['rows'])
    fights=[];traces={};reasons=Counter();timing_by_arm={};rolling={}
    for r in final:
        room=r['spec']['room'];bundles={}
        for arm in study['final_arms']:
            key=f'experiment-final/{room}-{arm}.json'
            entry=read(key)
            assert entry['record']==r['fights'][arm]
            assert not entry['observed']['truncated']
            assert entry['record']['battle']==entry['observed']['battle']
            bundles[arm]=entry
            traces[key]=sha(key)
            for row in entry['observed']['rows']:
                reasons.update(f['reason'] for f in row['frames'])
                if row["eligible"]:
                    by_arm=timing_by_arm.setdefault(arm,Counter())
                    context=row["variant"]+":"+str(row["first_view"]["ticks_to_contact"])
                    by_arm[context]+=1
                    if row["start"] and row["start"]["policy"]:
                        paid=rolling.setdefault(arm,Counter())
                        paid["attempts"]+=1
                        outcome=row["outcome"] or {}
                        paid[outcome.get("event","unresolved")]+=1
                        paid["activation_ttc_"+str(row["view"]["ticks_to_contact"])]+=1
                        paid["passive_dodge"]+=int(outcome.get('event')=='DODGE' and not outcome.get('causal'))
        paired_rows={key:attribute(v,[o for n,o in bundles.items() if n!=key]) for key,v in bundles.items()}
        for field in ('battle','seed','snapshot','hero','opponent','side','normalized'):
            assert len({v[field] for v in paired_rows.values()})==1
        for field in ('event_hash','terminal'):
            assert paired_rows['restored'][field]==paired_rows['baseline'][field]
        use=r['fights']['applied']
        assert use==('candidate' if lessons[str(r['spec']['hero'])]['promoted'] else 'baseline')
        paired_rows['applied']=paired_rows[use]
        fights.append(dict(spec=r['spec'],applied=use,fights=paired_rows))
    arms=study['final_arms']+['applied']
    subsets={}
    for label,group in [('all',fights),('promoted',[r for r in fights if r['applied']=='candidate'])]:
        totals={k:sumstats([r['fights'][k] for r in group]) for k in arms}
        deltas={treatment:{ref:paired(group,treatment,ref) for ref in ('baseline',dev["comparator"])}
                for treatment in ("applied","candidate","stage3")}
        subsets[label]={'rooms':len(group),'totals':totals,'comparisons':deltas}
    all_data=subsets['all'];baseline=all_data['totals']['baseline']
    covered=(len(lessons)>=7 and len({r['spec']['opponent'] for r in fights})>=7
            and min(baseline['opportunities_0'],baseline['opportunities_1'])>=10)
    outcome=(covered and all(v["threshold_and_interval"] and v["guardrails"] for v in all_data['comparisons']['applied'].values()))
    costs=dict(dev=describe([x for r in dev['rows'] for x in r['fights'].values()]),
               full=describe([r['fights'][a] for r in fights for a in study['final_arms']]),
               lessons=dict(wall=sum(r['cost']['seconds'] for r in lessons.values()),
                 cpu=sum(r['cost']['cpu'] for r in lessons.values()),
                 simulations=sum(r['shadow']['actual_kernel_runs_including_v2'] for r in lessons.values())))
    assert sum(c['wall'] for c in costs.values())<=study['budget']['wall_seconds']
    return dict(frozen=study,protocol_sha256=digest(study),lock=lock,
                sample_coverage=covered,added_value="PASS" if outcome else ("FAIL" if covered else "BLOCKED"),
                promoted_count=sum(x['promoted'] for x in lessons.values()),lessons=lessons,
                eligible_cells={'/'.join(map(str,k)):v for k,v in cells.items()},
                opening_counts={'/'.join(k):v for k,v in openings.items()},practice_strata=strata,
                natural_contexts=timing_by_arm,natural_payments=rolling,selection_disagreements=selection_disagreements,
                frame_reasons=dict(reasons),comparator=dev["comparator"],development=dev["scores"],costs=costs,
                interpretation="applied is the approved revision or ordinary defense on rejection; candidate is the unpublished shadow. Stage3 is v1 original fitting, gates and heavy comparator on personal inputs, not the same archived shared seeds. Every trace is a different simulator branch within one room, not independent observations. confirmed: engine branch; paired_confirmed: additionally matching pre-choice and no-charge hit draw, no credit otherwise.",
                units="Indices refer to the unfiltered personal stream. Lower intervals are descriptive. No aggregation of development and held-out fights. Candidate-only trials are non-canonical and never paid.",
                subsets=subsets,fights=fights,traces=traces)
if __name__=="__main__":
    result=build()
    out=D/'experiment-summary.json'
    body=json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2).encode()
    if out.exists():assert out.read_bytes()==body
    else:out.write_bytes(body)
    evidence=compact_traces(result["traces"])
    compact=D/'experiment-opportunities.json'
    raw=json.dumps(evidence,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
    if compact.exists():assert compact.read_bytes()==raw
    else:compact.write_bytes(raw)
    print(result['added_value'],result['promoted_count'],result['comparator'],result['costs'])
    for k,v in result['subsets']['all']['totals'].items():print(k,v)
