"""Causal audit of two already executed trajectories; never read by the action rule.

All event numbers are branch-local pointers. Timing/candidate diagnostics below
are retrospective and must not be used by a chooser or by seed enrollment.
"""
from collections import Counter, defaultdict
from itertools import zip_longest

SCHEMA = {
    "first": "[ordinal, reference, comparison] or null; after the within-tick decision boundary",
    "decision": "tick parent native selected realized debit".split(),
    "rng": "tick channel actor key local_seq".split(),
    "timing": "tick actor phase recovery next_basic chain_until".split(),
    "stance": "tick actor order_stance ai_state guard parry_target".split(),
    "matched_attacks": "reference_seq comparison_seq hit_key_and_roll_equal zone_key_and_roll_equal".split(),
    "unmatched": "path seq reason".split(),
    "own": "reference_seq comparison_seq status start_delay damage_delta".split(),
    "defenses": "tick actor event reason".split(),
    "resource": "tick action threshold reference_sta comparison_sta supported_path vetoes start_or_debit_seq damage".split(),
    "crossings": "tick threshold reference_sta comparison_sta equal_nonresource_posture".split(),
    "action": "tick actor target type variant due cost".split(),
    "identity": "actor target attack_type variant windup_tick contact_due".split(),
    "notes": "null = absent or unresolved, not zero. Signed deltas comparison minus reference. "
             "An absent or changed later attack is not a direct rescue. A delayed next start "
             "is descriptive and does not imply the original action survived.",
}


def _first(a,b,key=lambda x:x):
    for i,(x,y) in enumerate(zip_longest(a,b)):
        if x is None or y is None or key(x)!=key(y):
            return [i,x,y]
    return None


def _identity(a):
    return a[3],a[4],"counter" if a[15]=="counter" else "basic",a[5],a[1],a[2]


def _signature_index(attacks):
    index=defaultdict(list)
    for a in attacks:
        index[_identity(a)].append(a)
    return index


def _window(row,own,t):
    choices=[w for w in row["windows"] if w["own"]==own and w["tick"]==t]
    return choices[0] if len(choices)==1 else None


def _same_prefix(a,b,x,y):
    if not x or not y or a.get("input")!=b.get("input") or not a.get("input"):
        return False
    if not all(x.get(k) is not None and x[k]==y.get(k) for k in (
            "tick","own","target","previous_seq","prefix_length","prefix","state","rng","key_hash","roll")):
        return False
    n=x["prefix_length"]
    return a["order"]==b["order"] and all(len(r["event_log"])>=n for r in (a,b)) and (
        a["event_log"][:n]==b["event_log"][:n])


def _decision(w):
    return [w[k] for k in ("tick","previous_seq","native","selected","realized","cost")]


def _stream(row,t,edge):
    # A hit belongs to the impact, not to the start, and an in-flight
    # threat may already be present when the choice is made.
    hits=[[a[6],"hit",a[3],a[9],a[0]] for a in row["attacks"]
          if a[9] and a[13] is not None and a[13]>=edge]
    zones=[[z[1],"zone",z[2],z[5],z[0]] for z in row["zones"] if z[1]>t]
    parry=[[p[0],"parry",p[1],p[3],p[2]] for p in row["draws"] if p[0]>t]
    chain=[[c[0],"chain",c[1],c[12],c[3]] for c in row["chains"] if c[0]>=t and c[12]]
    return dict(hit=hits,zone=zones,parry=parry,chain=chain)


def _divergences(a,b,t,edges):
    left,right=edges
    def series(row,edge):
        return dict(event=row["event_log"][edge:],
            decision=[_decision(w) for w in row["windows"] if w["tick"]>=t],
            action=[[x[i] for i in (1,3,4,15,5,2,14)] for x in row["attacks"] if x[0]>=edge],
            resources=[x for x in row["flow"] if x[0]>=edge],
            timing=[x[:2]+x[4:8] for x in row["posture"] if x[0]>=t],
            stance=[x[:4]+x[10:12] for x in row["posture"] if x[0]>=t],
            defenses=[x[1:5] for x in row["defense"] if x[0]>=edge])
    x,y=series(a,left),series(b,right)
    result={k:_first(v,y[k]) for k,v in x.items()}
    result["resources"]=_first(x["resources"],y["resources"],lambda z:z[1:])
    l,r=_stream(a,t,left),_stream(b,t,right)
    for k in l:
        # A local event index can move without changing a direct hit key.
        result[k]=_first(l[k],r[k],lambda z:z[:4])
    differences=[(min(q[0] for q in result[k][1:] if q is not None),i,k)
                 for i,k in enumerate(("parry","hit","zone","chain")) if result[k] is not None]
    result["rng"]=min(differences)[2] if differences else None
    return result


def _select_contact(row,seq):
    values=[v for v in row["contact_state"] if v[0]==seq]
    return values[0] if len(values)==1 else None


def _protection(a,b,x,y,edges,prefix,hit,zone):
    """Credit only an already committed matching threat and an actual defense.

    The focal choice can change readiness/guard and own stamina. The opponent,
    the earlier exposure, any independent intermediate impact and the remaining
    contact preconditions may not change. A parry has no comparable hit roll.
    """
    u,v=_select_contact(a,x[0]),_select_contact(b,y[0])
    before=bool(x[0]<edges[0] and y[0]<edges[1])
    fields=(1,2,3,4,5,6,7,8,9,10,18,19)
    body=bool(u and v and all(u[k]==v[k] for k in fields) and u[6] and u[7]>0 and u[8]>0)
    def impacts(row,edge,attack):
        if attack[13] is None:return []
        return [s[0] for s in row["attacks"] if s[13] is not None and edge<=s[13]<attack[13]]
    isolated=not impacts(a,edges[0],x) and not impacts(b,edges[1],y)
    def guard_view(row,seq):
        return [(f[1],f[13],f[14],f[15],f[22],f[23]) for f in row["frames"] if f[0]==seq]
    guard=guard_view(a,x[0])
    same_guard=bool(guard and guard==guard_view(b,y[0]))
    def avoided(attack,contact):
        if not contact:return False
        return bool((contact[13] and attack[18] in ("block","perfect_block"))
                    or (attack[20] and attack[7]=="DODGE" and attack[19] is not None
                        and attack[10] is not None and attack[10]<attack[19]))
    diff=x[12]-y[12] if x[6] is not None and y[6] is not None else None
    checks=dict(prefix=prefix,committed_before=before,hit=hit,body=body,
                uncontaminated=isolated,guard_draw=same_guard,
                zone=bool(zone if x[7]==y[7]=="DAMAGE" else True))
    comparable=all(checks.values())
    protected=bool(comparable and diff and diff>0 and avoided(y,v) and not avoided(x,u))
    lost=bool(comparable and diff and diff<0 and avoided(x,u) and not avoided(y,v))
    return dict(seq=[x[0],y[0]],tick=x[2],outcome=[x[18],y[18]],checks=checks,
        hp_loss=[x[12],y[12]],comparable=comparable,strict=protected and y[12]==0,
        saved_hp=diff if protected else 0,lost_hp=-diff if lost else 0)


def _attack_delta(a,b,own,t,edges,prefix):
    matched,collisions,unmatched,defense=[],[],[],[]
    ls,rs=[_signature_index(r["attacks"]) for r in (a,b)]
    zones=[{z[0]:z for z in row["zones"]} for row in (a,b)]
    for key in sorted(ls.keys()|rs.keys()):
        l,r=ls.get(key,[]),rs.get(key,[])
        if all(z[0]<edge and z[13] is not None and z[13]<edge for group,edge in zip((l,r),edges) for z in group):
            continue
        if len(l)>1 or len(r)>1:
            collisions.append([list(key),[z[0] for z in l],[z[0] for z in r]])
            continue
        if not l or not r:
            unmatched.append(["reference" if l else "comparison",(l or r)[0][0],"not_present_on_other_path"])
            continue
        x,y=l[0],r[0]
        hit=bool(x[9] and x[10] is not None and x[9:11]==y[9:11] and x[6]==y[6]==x[2])
        zx,zy=zones[0].get(x[0]),zones[1].get(y[0])
        zone=bool(zx[5:7]==zy[5:7]) if zx and zy else None
        matched.append([x[0],y[0],hit,zone])
        if x[4]==own:
            defense.append(_protection(a,b,x,y,edges,prefix,hit,zone))
    starts=[]
    for row,edge in zip((a,b),edges):
        starts.append([x for x in row["attacks"] if x[3]==own and x[0]>=edge])
    deltas=[]
    for x,y in zip_longest(*starts):
        if x is None:kind="added"
        elif y is None:kind="not_seen"
        elif x[1]!=y[1]:kind="later" if x[1]<y[1] else "earlier"
        elif _identity(x)!=_identity(y):kind="changed"
        else:kind="same"
        delay=y[1]-x[1] if x and y else None
        damage=y[8]-x[8] if x and y and x[6] is not None and y[6] is not None else None
        deltas.append([x[0] if x else None,y[0] if y else None,kind,delay,damage])
    return dict(matched_attacks=matched,collisions=collisions,unmatched=unmatched,protection=defense,own=deltas,
                strict_rescues=sum(d["strict"] for d in defense),saved_hp=sum(d["saved_hp"] for d in defense),
                lost_hp=sum(d["lost_hp"] for d in defense))


def _resource_link(a,b,own,t,edges,prefix):
    """Distinguish a crossed threshold from a justified incremental payment.

    A debit needs an otherwise equivalent failed request, not simply low STA.
    Clock, readiness, previous results and position can already have diverged.
    """
    posture=[{q[0]:q for q in row["posture"] if q[1]==own and q[0]>t} for row in (a,b)]
    frames=[{(q[0],q[1]):q for q in row["frames"]} for row in (a,b)]
    cross=[]
    for tick in sorted(posture[0].keys() & posture[1].keys()):
        l,r=posture[0][tick],posture[1][tick]
        for cost in (4,6,7,8,10,12):
            if l[8]>=cost>r[8]:
                cross.append([tick,cost,l[8],r[8],l[:8]+l[9:]==r[:8]+r[9:]])
    links=[]
    paid=[x for x in a["attacks"] if x[3]==own and x[1]>t]
    rejected=[p for p in b["proposals"] if p[1]==own and p[0]>t and p[3]=="insufficient_sta"]
    for shot in paid:
        tick=shot[1]
        l,r=[p.get(tick) for p in posture]
        if not (l and r and l[8]>=shot[14]>r[8]):continue
        reason=[]
        if not prefix:reason.append("different_prefix")
        if l[:8]+l[9:]!=r[:8]+r[9:]:reason.append("posture_or_deadline")
        candidate=[p for p in rejected if (p[0],p[2],p[10],p[11])==(tick,shot[4],shot[5],shot[14])]
        if len(candidate)!=1:reason.append("no_same_rejected_request")
        if shot[15]!="ordinary":reason.append("different_phase")
        def prior(row):
            return [q[:1]+q[2:] for q in row["timeline"] if t<=q[0]<tick]
        if prior(a)!=prior(b):reason.append("nonresource_path")
        links.append([tick,shot[5],shot[14],l[8],r[8],not reason,reason,shot[0],shot[8] if shot[6] is not None else None])
    # Guard/parry take place before the planner. Compare exact balances from
    # their own phase; the planner's later regeneration is not spendable yet.
    for charge in a["flow"]:
        if charge[1]<=t or charge[2]!=own or charge[3] not in ("guard_enter","parry","dodge_attempt"):continue
        tick=charge[1]
        left=next((x for x in frames[0].values() if x[1]==tick),None)
        if not left:continue
        attack=next((x for x in a["attacks"] if x[0]==left[0]),None)
        if not attack:continue
        matches=[x for x in b["attacks"] if _identity(x)==_identity(attack)]
        if len(matches)!=1:continue
        right=frames[1].get((matches[0][0],tick))
        need=max(-charge[4],10) if charge[3]!="parry" else -charge[4]
        if not right or not left[2]>=need>right[2]:continue
        why=[]
        if not prefix or left[9]!=right[9]:why.append("nonresource_path")
        if left[13:18]!=right[13:18] or left[22:24]!=right[22:24]:why.append("perception_or_guard")
        if set(right[5])-{"floor","reserve","timing","unsupported","normal:guard","normal:perfect_block_attempt"}:
            why.append("other_veto")
        if charge[3]!="guard_enter":why.append("choice_not_proven")
        if left[4] not in ("guard","perfect_block_attempt"):why.append("not_a_matched_guard")
        if not right[9] or not left[9]:why.append("unknown_body")
        # A guard-availability change alone is not a cause of the incoming roll.
        links.append([tick,charge[3],need,left[2],right[2],not why,why,charge[0],None])
    return dict(crossings=cross,actions=links,verified=sum(r[5] for r in links),
                first_verified=next((x for x in sorted(links) if x[5]),None))


def compare(native,branch,own,tick):
    """Compare raw same-input trajectories before event_log compaction."""
    if tick is None:
        tick=next((x["tick"] for x in native["windows"] if x["own"]==own),0)
    a,b=native,branch
    left,right=(_window(row,own,tick) for row in (a,b))
    prefix=_same_prefix(a,b,left,right)
    def edge(row,w):
        if w is not None:return w["prefix_length"]
        return next((e[0] for e in row["event_log"] if e[1]>=tick),len(row["event_log"]))
    edges=[edge(a,left),edge(b,right)]
    def actions(row,cursor):
        return dict(Counter(x[3] for x in row["defense"] if x[0]>=cursor))
    return dict(prefix_equal=prefix,decision=[_decision(w) if w else None for w in (left,right)],
                first=_divergences(a,b,tick,edges),defenses=[actions(r,n) for r,n in zip((a,b),edges)],
                resource_link=_resource_link(a,b,own,tick,edges,prefix),
                **_attack_delta(a,b,own,tick,edges,prefix))
