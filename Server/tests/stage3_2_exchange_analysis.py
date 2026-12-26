"""Read-only pilot reduction. No application, database, RNG, training or kernel imports."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
import math
from pathlib import Path
import random
from statistics import mean, median, stdev
import sys


def digest(obj):
    return hashlib.sha256(json.dumps(obj,ensure_ascii=False,allow_nan=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def ratio(n,d):
    return round(n/d,6) if d else None


def paired_json(cases,treatment,control):
    """Student/opponent product-weighted paired bootstrap. No fake independent arms."""
    if not cases:
        return None
    ids=sorted({x["spec"]["student"] for x in cases})
    opponents=sorted({x["spec"]["opponent"] for x in cases})
    pairs=[(x['spec']['student'],x['spec']['opponent'],x['arms'][treatment],x['arms'][control]) for x in cases]
    deltas=[a["score"]-b["score"] for _,_,a,b in pairs]
    rng=random.Random(32001219)
    boot=[]
    for _ in range(2500):
        u=Counter(rng.choices(ids,k=len(ids)));v=Counter(rng.choices(opponents,k=len(opponents)))
        weights=[u[i]*v[j] for i,j,_,_ in pairs]
        if sum(weights):
            boot.append(sum(d*w for d,w in zip(deltas,weights))/sum(weights))
    boot.sort()
    leave={str(i):mean(a["score"]-b["score"] for s,_,a,b in pairs if i!=s) for i in ids if len(ids)>1}
    change={k:mean(a[k]-b[k] for _,_,a,b in pairs) for k in (
        'incoming','outgoing','won','false_reactions','stalled','displaced','dodge_sta','tick_count')}
    change['relative_time']=mean(a['tick_count']/max(1,b['tick_count'])-1 for _,_,a,b in pairs)
    safe=(change['relative_time']<=.05 and change['won']>=0 and change['stalled']<=0 and
          change['false_reactions']<=0 and change['displaced']<=0 and change['dodge_sta']<=12 and change['outgoing']>=-1)
    ci=[boot[round(t*(len(boot)-1))] for t in (.025,.975)]
    return dict(control=control,treatment=treatment,learners=len(ids),opponents=len(opponents),n=len(deltas),
        mean=mean(deltas),interval95=ci,non_empty_draws=len(boot),delta=deltas,cost_delta=change,
        guardrails=safe,material_and_positive=mean(deltas)>=1 and ci[0]>0,
        leave_one_learner_out=leave,
        per_learner={str(i):mean(a["score"]-b["score"] for s,_,a,b in pairs if s==i) for i in ids})


def first_paid(sample):
    return next((d for d in sample["decisions"] if d["paid"]),None)


def attack(sample, seq):
    return next(r for r in sample["rows"] if r["attack_seq"]==seq)


def same_input(a,b):
    return all(a[k]==b[k] for k in ("tick","seq","state","rng","prefix","event_count","sta","ttl"))


def credit(sample, paid, arms):
    row=attack(sample,paid["seq"])
    event=row["outcome"] or {}
    start=row["start"]
    assert start["policy"] and start["tick"]==paid["tick"] and start["cost"]==6
    result=dict(seq=paid["seq"],tick=paid["tick"],variant=row["variant"],timing=paid["ttl"],
        start_sta=paid["sta"],hit_key=event.get("hit_key"),event=event.get("event"),branch=bool(event.get("causal")),
        confirmed=False,ambiguous=True,control=None,prevented=0)
    for name,other in arms.items():
        witness=next((x for x in other["decisions"] if not x["paid"] and same_input(x,paid)),None)
        if not witness:continue
        opposite=attack(other,paid["seq"])
        if opposite["start"]:continue
        alt=opposite["outcome"] or {}
        if event.get("hit_key") and all(alt.get(k)==event[k] for k in ("hit_key","hit_roll","tick")):
            confirmed=bool(event["causal"] and event["in_window"] and alt["event"]=="DAMAGE" and alt["damage"]>0)
            result.update(ambiguous=False,control=name,confirmed=confirmed,
                          untreated_event=alt["event"],untreated_damage=alt["damage"],
                          prevented=alt["damage"] if confirmed else 0)
            break
    return result


def compare_flow(a,b,t0,t1):
    """Same costs through just before the opportunity. Cap saturation may alter restoration."""
    def charges(x):
        return [(t,reason,amount) for t,seq,sign,reason,amount,_,_ in x["flow"]
                if t0<=t<t1 and sign<0 and not (t==t0 and reason=="dodge_attempt")]
    def contacts(x):
        return [(r['signal_tick'],r['variant'],r['outcome']['tick'],r['outcome']['event'],r['outcome']['damage'],
                 r['outcome'].get('hit_key')) for r in x['rows'] if r['outcome'] and t0<=r['outcome']['tick']<t1]
    return charges(a)==charges(b) and contacts(a)==contacts(b)


def chain(arms, key):
    """Evaluate now vs saving once. Do NOT infer resource mediation just from a winner."""
    b,now,later=arms['ordinary'],arms[key+'now'],arms[key+'defer']
    first=first_paid(now)
    if first is None:
        return None
    witness=next(x for x in b['decisions'] if same_input(first,x))
    assert not witness['paid'] and any(same_input(first,x) for x in later['decisions'])
    t0=first['tick']
    root=attack(now,first['seq'])
    reply=first_paid(later)
    assert not reply or reply['seq']!=first['seq']
    follow=next((r for r in b['rows'] if r['signal_tick']>root['signal_tick']),None)
    cap=min(b['totals']['tick_count'], now['totals']['tick_count'])
    def restoration(x,upper):
        return round(sum(p[4] for p in x['flow'] if t0<p[0]<=upper and p[2]>0),4)
    first_after=next((f[0] for f in now["balances"] if f[0]>t0
            and f[0]<len(b["balances"]) and abs(f[1]-b["balances"][f[0]][1])<.0001
            and f[3:]==b["balances"][f[0]][3:]),None)
    restored=bool(first_after is not None and
        math.isclose(restoration(now,first_after)-restoration(b,first_after),6,abs_tol=.001)
        and compare_flow(now,b,t0,first_after+1))
    out=dict(attack=first["seq"],token=[first[k] for k in ('tick','seq','event_count','prefix','state','rng')],
        first_timing=first["ttl"],margin=first["sta"]-12,window=[t0,t0+2],cooldown_until=t0+12,
        after_spend=root['start']['after'],first_outcome=credit(now,first,arms),
        ordinary_next_threat=follow['signal_tick'] if follow else None,
        before_next_threat_delta=None,baseline_flow_credit=restoration(b,cap),now_flow_credit=restoration(now,cap),
        fully_regenerated_at=first_after if restored else None,
        later_spend=(credit(later,reply,arms) if reply else None),second_reason="no_later_legal_opportunity",
        later_action_because_sta=[],total_score_delta_now_minus_skip=now["totals"]["score"]-b["totals"]["score"],
        total_score_delta_defer_minus_now=later["totals"]["score"]-now["totals"]["score"])
    if follow:
        t=follow["signal_tick"]-1
        if t>=0 and t<len(now['balances']) and t<len(b['balances']):
            out['before_next_threat_delta']=round(b['balances'][t][1]-now['balances'][t][1],4)
    # A deferred defense requires the same announced swing and identical
    # non-resource state before the later opportunity, not merely a later dodge.
    if reply:
        target=attack(later,reply['seq'])
        t=reply['tick']
        other=next((r for r in now['rows'] if r['signal_tick']==target['signal_tick']
            and r['variant']==target['variant'] and r['active_tick']==target['active_tick']),None)
        f=next((f for f in other['frames'] if f['tick']==t),None) if other else None
        g=next(f for f in target['frames'] if f['tick']==t)
        out['second_reason']='changed_path_or_unobserved'
        if f:
            same=bool(f['body']==g['body'] and f['stream']==g['stream'] and compare_flow(now,later,t0,t))
            out['second_window']=dict(t=t,other_lock=f["lock"],other_reason=f["reason"],
                paid_path_sta=f['stamina'],conserving_path_sta=g['stamina'],
                matched_non_resource=same,cooldown_active=f["cooldown_until"]>t)
            if same and f["cooldown_until"]>t:
                out['second_reason']="cooldown_not_sta" if f['stamina']>=12 else "both_sta_and_cooldown"
            elif same and g["stamina"]>=12 and f['stamina']<12 and f["lock"]=="sta" and f["visible"]:
                out['second_reason']="verified_sta"
                out['later_action_because_sta'].append(dict(kind="active_defense",tick=t,cost=6,
                    amount_available=g["stamina"],other=f["stamina"]))
            elif same and f.get('choice') is not None:
                out['second_reason']="still_legal_after_first"
    # No counterfactual action is inserted. Require a real rejected attack on
    # the paying path and a funded commitment at that exact tick on the other.
    for action in now["actions"]:
        t=action['tick']
        if t<=t0 or action['kind']!='low_resource':continue
        good=next((a for a in b["actions"] if a["kind"]=="paid" and all(a[k]==action[k] for k in
            ('tick','variant','body','rng','amount'))),None)
        if (good and good["sta"]>=action["amount"]>action["sta"] and compare_flow(now,b,t0,t)):
            out['later_action_because_sta'].append(dict(kind="basic_attack",tick=t,cost=good["amount"],
                    variant=action["variant"],amount_available=good['sta'],other=action['sta']))
    # Only a completely matched observed suffix can be labelled as no action cost.
    out['no_changed_later_attacks']=([(a['tick'],a['variant'],a['kind']) for a in now['actions'] if a['tick']>t0]
                                    ==[(a['tick'],a['variant'],a['kind']) for a in b['actions'] if a['tick']>t0])
    out['no_later_action_cost_observed']=bool(follow and out['no_changed_later_attacks'] and not out['later_action_because_sta']
        and cap>t0+12 and out['second_reason'] in ('no_later_legal_opportunity','still_legal_after_first')
        and compare_flow(now,b,t0,cap) and now["totals"]["tick_count"]==b["totals"]["tick_count"])
    return out


def compact(data):
    # All real decisions and their causal receipts, plus a compact row for each
    # different attack (including all failed contacts and missing observations).
    rows=[]
    for r in data['rows']:
        frames=[[f['tick'],f['remaining'],f['visible'],f['reason'],f['action'],f['lock'],round(f['stamina'],6),
            f.get('choice'),round(f['distance_cm'],3),f['range_cm'],f['cooldown_until'],f['recovery']] for f in r['frames']]
        rows.append(dict(attack=r["attack_seq"],signal=r["signal_tick"],active=r["active_tick"],variant=r["variant"],
                 observed=r["observed_tick"],delay=r["reaction_delay"],opportunity=r["opportunity_tick"],
                 decision=r["decision_tick"],activation=r["start"],outcome=r["outcome"],reason=r['reason'],frames=frames))
    return dict(rows=rows,decisions=data["decisions"],charges=data['flow'],
                strikes=[[x['tick'],x['variant'],x['kind'],round(x['sta'],6),x['amount']] for x in data["actions"]])

def reduce_case(spec,d,plan,stats):
    arms={}
    alias={}
    raw={}
    for name in [*plan["arms"],"restore"]:
        path=d/"exchange-raw"/(spec["key"]+'-'+name+".json")
        row=read(path)
        stats["files"][path.name]=digest(row)
        if 'alias' in row:
            alias[name]=row['alias']
            arms[name]=arms[row['alias']]
        else:
            arms[name]=row
            raw[name]=compact(row)
            stats[spec["kind"]].append([row["seconds"],row["cpu_s"]])
    b=arms["ordinary"]
    assert arms['restore']['totals']==b['totals'] and arms['restore']['decisions']==b['decisions']
    assert all(v["input"]==b["input"] for v in arms.values())
    arms.pop("restore")
    raw.pop("restore")
    for mode,sample in arms.items():
        sample['totals']["confirmed_checks"]=[credit(sample,item,arms) for item in sample['decisions'] if item['paid']]
        sample['totals']['paired_saves']=sum(int(p['confirmed']) for p in sample['totals']["confirmed_checks"])
        sample['totals']['ambiguous']=sum(int(p["ambiguous"]) for p in sample['totals']["confirmed_checks"])
        assert sample['totals']["displaced"]==0 and sample['totals']['dodge_sta']==6*(sample['totals']['attempts']+sample['totals']['baseline_attempts'])
    return dict(spec=spec,battle=b['battle'],learner=b['learner'],input=b['input'],restored=True,
        arms={name:value['totals'] for name,value in arms.items()},aliases=alias,
        first=chain(arms,''),low=chain(arms,'low_'),raw=raw)


def summarize(cases):
    frames=Counter(); variants=Counter(); eligibility=Counter(); activations=Counter(); delay=Counter()
    opportunities=Counter(); locks=Counter(); actions=Counter(); follow=Counter()
    for c in cases:
        for x in c["raw"]["ordinary"]["rows"]:
            variants[x["variant"]]+=1
            if x["delay"] is not None: delay[str(x["delay"])]+=1
            for f in x["frames"]:
                frames[f[3]]+=1
                locks[f[5] or "none"]+=1
                if f[6]<24:opportunities["observed_low_frames"]+=1
            if x["opportunity"] is not None:
                f=next(f for f in x['frames'] if f[0]==x['opportunity'])
                eligibility[f"{x['variant']}:{f[1]}"]+=1
                actions[f[4]]+=1
                opportunities["low" if f[6]<24 else "high"]+=1
                if f[1]==1 and any(z[1]==0 and z[7] for z in x["frames"]):
                    opportunities["early_also_legal_at_contact"]+=1
            if x["outcome"] is None:opportunities["unknown"]+=1
            elif x['outcome']['event']=='ATTACK_CANCELLED':
                opportunities["cancelled:"+str(x["outcome"].get("reason"))]+=1
            if not x["frames"]:opportunities["not_observed"]+=1
        for arm,v in c['arms'].items():
            for a in v["confirmed_checks"]:activations[f"{arm}:{a['variant']}:{a['timing']}"]+=1
        if c['first']:
            follow[c['first']['second_reason']]+=1
    totals={}
    for arm in cases[0]['arms']:
        samples=[row["arms"][arm] for row in cases]
        x={k:round(sum(s[k] for s in samples),6) for k in ('tick_count','incoming','outgoing','displaced','false_reactions',
            'guarded','attempts','opportunities','confirmed','paired_saves','ambiguous','unknown','dodge_sta','spent',
            'restored','student_attacks','threats','score')}
        x.update(n=len(samples),mean_score=x["score"]/len(samples),zero_opportunities=sum(r['opportunities']==0 for r in samples),
            zero_attempts=sum(r['attempts']==0 for r in samples),causal_per_opportunity=ratio(x["paired_saves"],x["opportunities"]),
            causal_per_attempt=ratio(x['paired_saves'],x['attempts']))
        if cases[0]["spec"]["kind"]=="ordinary":
            x.update(wins=sum(s['won'] for s in samples),stalls=sum(s['stalled'] for s in samples))
        totals[arm]=x
    support=Counter()
    for c in cases:
        for x in c["raw"]["ordinary"]["rows"]:
            if x["opportunity"] is None:continue
            f=next(f for f in x['frames'] if f[0]==x['opportunity'])
            support[f"{c['learner']}:{x['variant']}:{f[1]}:{'low' if f[6]<24 else 'high'}"]+=1
    return dict(n=len(cases),by_arm=totals,baseline=dict(attacks_by_variant=dict(variants),frames=dict(frames),
      locks=dict(locks),reaction_delays=dict(delay),first_eligible=dict(eligibility),first_action=dict(actions),
      reach=dict(opportunities),single_incoming=sum(c['arms']['ordinary']['threats']==1 for c in cases),
      multiple_incoming=sum(c['arms']['ordinary']['threats']>=2 for c in cases),
      own_and_multiple_incoming=sum(c['arms']['ordinary']['threats']>=2 and c['arms']['ordinary']['student_attacks']>0 for c in cases),
      no_incoming=sum(not c['arms']['ordinary']['threats'] for c in cases)),
      activation_ticks=dict(activations),later=dict(follow),personal_counts=dict(support))


def build(d):
    plan=read(d/'exchange-protocol.json')
    assert digest(plan)==(d/'exchange-protocol.sha256').read_text().split()[0]
    generated=read(d/'development-heroes.json')
    assert plan['profiles']==[digest(h) for h in generated]
    stats={"ordinary":[],"targeted":[],"files":{}}
    cases=[reduce_case(spec,d,plan,stats) for spec in plan['trials']]
    assert len({c['input'] for c in cases})==len({c['battle'] for c in cases})==48
    ordinary=[c for c in cases if c['spec']['kind']=='ordinary']
    targeted=[c for c in cases if c['spec']['kind']=='targeted']
    summaries={'ordinary':summarize(ordinary),'targeted':summarize(targeted)}
    comparisons={f"{t}-{c}":paired_json(ordinary,t,c) for t in plan['arms'] for c in ("ordinary","contact") if t!=c}
    pairs={};all_pairs={}
    for row in cases:
        for root in ("first","low"):
            outcome=row[root]
            if not outcome:continue
            k=row["spec"]["key"]+":"+str(outcome["attack"])
            all_pairs[k]=outcome
            if outcome['later_action_because_sta']:
                pairs[k]=row["learner"]
    by_feature=summaries['ordinary']['baseline']
    support=plan['feasibility']
    timing=[sum(v for k,v in by_feature['first_eligible'].items() if k.endswith(':'+str(t))) for t in (0,1)]
    gates=dict(students_with_mediated_actions=len(set(pairs.values()))>=support['min_learners_with_stamina_specific_consequence'],
        distinct_mediated_choices=len(pairs)>=support['min_distinct_paired_consequences'],
        both_reserves=all(by_feature["reach"].get(key,0)>=support['min_ordinary_opportunities_per_reserve_group'] for key in ('low','high')),
        both_timings=min(timing)>=support["min_timing_per_group"])
    assert not all(gates.values()),"New separate preregistration required if all gates pass"
    counts={}
    for name in ('ordinary','targeted'):
        records=stats[name]
        counts[name]=dict(calls=len(records),cpu_s=sum(x[1] for x in records),wall_s=sum(x[0] for x in records),
                          mean_cpu=mean(x[1] for x in records),median_wall=median(x[0] for x in records))
    assert sum(x['calls'] for x in counts.values())<=plan["budget"]["max_simulations"]
    assert sum(x['cpu_s'] for x in counts.values())<plan["budget"]["cpu_seconds"]
    assert sum(x['wall_s'] for x in counts.values())<plan["budget"]["wall_seconds"]
    # Conservative planning scenario, not an efficacy confidence interval.
    # Fresh independent pair designs avoid assuming games of the same
    # participant are independent. If the measured distribution is sparse,
    # this approximation cannot certify sufficient statistical power.
    control=comparisons["contact-ordinary"]
    sd=stdev(control["delta"])
    planning_n=max(2,math.ceil((2.8*sd)**2))
    mincpu=planning_n*3*counts["ordinary"]["mean_cpu"]
    planning=dict(reference="contact minus ordinary",paired_sd=sd,independent_nonrepeating_pairs=planning_n,
        independent_learners=planning_n,independent_opponents=planning_n,three_full_arms_cpu_s=mincpu,
        three_full_arms_serial_wall_s=planning_n*3*counts["ordinary"]["wall_s"]/counts["ordinary"]["calls"],
        cpu_cap=plan['budget']['future_study_cpu_limit'],fits_cpu_cap_without_lessons=mincpu<=plan['budget']['future_study_cpu_limit'],
        formula="Illustrative normal approximation ceil(((1.96+0.84)*sample_sd/1HP)^2) distinct pairs for one contrast. Three full branches. Does not include lessons, selection, both-control multiplicity or A/B/A. No prospective evidence for the variance of a trained model; a planning scenario, not a guarantee.",
        missing_support="No finite pilot-driven sample guarantee for a context with zero observed rate. Conditional 95% independent-room one-sided upper incidence 1-0.05^(1/12) is not a two-way population bound.")
    profile=[{k:h[k] for k in ("hero_id","primary_role","agility_base","vision_base","starting_stamina",
        "basic_attack_interval_ticks","basic_attack_range_cm","stamina_base","starting_hp")}
        |{"weapon":"none","loadout":"unequipped","snapshot":digest(h)} for h in generated]
    return dict(version=VERSION,protocol=plan,protocol_sha256=digest(plan),
        observations_sha256=digest(read(d/'exchange-observation-lock.json')),profile=profile,coverage=summaries,
        controls="Chronological natural baseline first; each arm starts its own complete simulation from the same immutable input unless every relevant lawfully visible decision matches an existing trajectory. Eligibility, distinct attacks and activation timing are separate. No reference to hidden state by the acting controller.",
        arms="now and defer: single intervention, first legal on first or NEXT DISTINCT windup. low_now and low_defer at first legal decision below 24. contact and reserve may act repeatedly. Deferred defense cannot see a future attack. No artificial charge, wait, regeneration or position change.",
        frame_columns=['tick','remaining','visible','reason','phase','lock','STA','choice','distance_cm','reach_cm','cooldown_until','attack_recovery_until'],
        strike_columns=['tick','variant','kind','STA_before','cost'],
        flow_columns=['tick','seq','sign','reason','amount','before','after'],
        prefix_columns=['tick','attack_seq','event_count','event_sha256','runtime_sha256','rng_sha256'],
        totals=dict(distinct_first_interventions=len(all_pairs),paired_stamina_actions=pairs,
             students_with_stamina_mediation=len(set(pairs.values())),
             fully_regenerated=sum(x['fully_regenerated_at'] is not None for x in all_pairs.values()),
             no_later_action_cost_observed=sum(x['no_later_action_cost_observed'] for x in all_pairs.values()),
             later_reasons=dict(Counter(x["second_reason"] for x in all_pairs.values())),
             illustrative_chain=next(iter(pairs),None),counterexample=next((k for k,x in all_pairs.items() if x["no_later_action_cost_observed"]),None)),
        economics=planning,costs=counts,gates=gates,recommendation="STOP before fitting or unseen efficacy campaign. The observed contact-only rule cannot establish added value of saving STA. First test an earlier commitment decision, without changing defense priority.",
        development_all=scope(comparisons),supported_subset=None,
        supported_reason="No fitted model: necessary pilot gates failed. Fresh heroes have no v2 approval. The deployed v2 and untrained clone fall back to ordinary defense; a trained clone comparison is NOT RUN. No copied old score or practical promotion.",
        mode="No DB, XP, reward, policy, promotion or entitlement writes. Never rerun or rescore v2 acceptance here.",
        kernels=stats['files'],cases=cases)


def scope(pairs):
    return {"bootstrap":"paired room differences; 2500 two-way independent student and opponent resamples, 32001219, product weights; skip empty; percentile 95% intervals. Descriptive only.","pairs":pairs}


def reserve_checks(cases):
    """Keep the repeated contact-vs-reserve manipulation separate from interventions at the first opportunity."""
    roots=[]
    comparable=Counter()
    low_contexts=Counter()
    seen_low=Counter()
    blocked=Counter()
    for cell in cases:
        def branch(name):
            while name in cell["aliases"]:name=cell["aliases"][name]
            return cell["raw"][name]
        for a,b in (("ordinary","now"),("ordinary","low_now"),("reserve","contact")):
            normal,early=branch(a),branch(b)
            if a=="reserve":
                for branch_label,branch_data in ((a,normal),(b,early)):
                    unique={r["seq"] for r in branch_data["decisions"] if r["sta"]<24}
                    low_contexts[cell["spec"]["kind"]+"/"+branch_label]+=len(unique)
                    seen_low[cell["spec"]["kind"]+"/"+branch_label]+=int(bool(unique))
            root=next(((x,y) for x,y in zip(normal["decisions"],early["decisions"])
                       if x["paid"]!=y["paid"]),None)
            if not root:
                assert cell["arms"][a]["public_digest"]==cell["arms"][b]["public_digest"]
                continue
            x,y=root
            assert not x["paid"] and y["paid"] and same_input(x,y)
            t=x["tick"]
            if a=="reserve":
                assert x["sta"]<24 and x["ttl"]==0
                stopped=next(r for r in normal["rows"] if r["attack"]==x["seq"])
                attempted=next(r for r in early["rows"] if r["attack"]==x["seq"])
                one,two=stopped["outcome"],attempted["outcome"]
                roots.append(dict(case=cell['spec']['key'],prefix=x,
                    same_draw=bool(one and two and one.get("hit_key") and one['hit_key']==two.get("hit_key")),
                    omitted_defense=one,paid_defense=two,
                    delta=cell["arms"][a]["score"]-cell["arms"][b]["score"],
                    first_next_attack_without_cost=next((v for v in normal["strikes"] if v[0]>t),None),
                    first_next_attack_when_paid=next((v for v in early["strikes"] if v[0]>t),None)))
            for attack in normal["rows"]:
                if attack["signal"]<=t:continue
                other=next((o for o in early["rows"] if o["signal"]==attack["signal"] and
                            o["variant"]==attack["variant"] and o["active"]==attack["active"]),None)
                if not other:continue
                for frame in attack["frames"]:
                    if frame[1] not in (0,1) or frame[3] not in (
                            "normal_defense","selected","protected_defense","protected_parry"):continue
                    second=next((f for f in other["frames"] if frame[0]==f[0]),None)
                    if not second:continue
                    comparable[frame[3]+"/"+second[3]]+=1
                    if second[3] in ("cooldown","insufficient_stamina","exhausted_reserve"):
                        blocked[second[3]]+=1
    return dict(scope="Repeated rules can create low STA contexts absent on ordinary branch. Distinct by room and attack sequence within each branch. These are exploratory, not additional ordinary observations.",
        thresholds=dict(minimum_dodge=10,ledger_reserve=12,fixed_rule=24),
        low_by_policy=dict(low_contexts),rooms_with_low=dict(seen_low),first_reserve_divergence=roots,
        later_frame_comparison="Matched announced source, variant, windup and due ticks in each omitted-vs-paid path. Only for diagnostic screening. Different events and paths remain unknown; later decisions or changed variants do not prove an STA-mediated effect.",
        later_frame_denominators=dict(comparable),later_frames_explained_by_cost_or_cooldown=dict(blocked))


VERSION="offline_exchange_pilot_v3_2"
if __name__=="__main__":
    d=Path(sys.argv[1]).resolve()
    assert d.parent==Path(__file__).resolve().parents[2]/"artifacts" and d.name.startswith('stage3_2-')
    r=build(d)
    first=json.dumps(r,sort_keys=True,allow_nan=False,ensure_ascii=False,separators=(',',':')).encode()
    r["reserve_sensitivity"]=reserve_checks(r["cases"])
    r["frozen_heroes"]=read(d/"development-heroes.json")
    r["role_basis"]="All twelve SUPPORT are unfiltered and unequipped. Support's live basic attack pool has no heavy variant; targeted coach classes are separate. No synthetic arm is included in natural incidence."
    r["phase_checks"]=dict(observed_first=True,fit=False,approval=False,saved_profiles=False,
        prior_policy="No fresh learner owned an approved v2 policy. Its actual fallback is ordinary. No v2 score fitted after failed research feasibility.",
        compact_accounting="counts include zero-opportunity cases. Consequences use distinct first roots from ordinary, not all branches' events. Ambiguous later same-draw effects are not credited. Restore equals ordinary after every case, not an extra observation.")
    raw=json.dumps(r,sort_keys=True,allow_nan=False,ensure_ascii=False,separators=(',',':')).encode()
    file=d/"exchange.json"
    if file.exists():
        old=file.read_bytes()
        if old!=raw:
            assert old==first,"Do not change any existing result"
            original=d/"exchange-reduction-v0.json"
            with original.open("xb") as out:out.write(old)
            file.write_bytes(raw)
    else:file.write_bytes(raw)
    print(r["gates"],r["totals"],r["costs"],r["economics"],file.name,len(raw),hashlib.sha256(raw).hexdigest())
