"""Reconstruct address ownership directly from the ordered gameplay receipts.

No engine, hook or selector imports. Observational reads never allocate keys.
The first request for a native byte string determines its namespace, not the
event's eventual resolution tick. This matters for repeated threat previews.
"""
from collections import Counter
from hashlib import sha256
import json
import re


DOMAINS = {
    "hit": ("damage_resolution",), "crit": ("damage_resolution",),
    "hit_location": ("hit_location_runtime","rational_location"),
    "defense": ("guard_runtime","qualified_ai"), "parry": ("parry_runtime","qualified_ai"),
    "injury_tactics": ("injury_ai_runtime","qualified_ai"),
    "chain": ("chain_runtime",), "punish": ("recovery_runtime","tactical_ai"),
}
OBSERVERS = {"stage3_1_trace","stage34c_kernel","stage3_4d_arms","stage37_kernel"}
LIMBS = {"ARMS":"ARM","LEGS":"LEG"}
ZONES = ("HEAD","TORSO","ARMS","LEGS")


def _key(*parts):
    return "|".join(map(str,parts))


def _compact(values):
    return json.dumps(values,ensure_ascii=True,separators=(",",":"))


def _word(raw,offset=0):
    return int.from_bytes(raw[offset:offset+8],"big")


def _unit(raw,offset=0):
    return _word(raw,offset)/(1<<64)


def _address(module,native,seed,battle,actors,replacement):
    """Validate the producer and every invariant component before rehashing."""
    if module=="anatomy_policy":
        args=json.loads(native)
        assert _compact(args)==native and len(args)==9
        assert args[:3]==["anatomical_side_v1",seed,battle] and set(args[4:6])==actors
        assert type(args[3]) is int and type(args[6]) is int and args[8] in LIMBS
        args[1]=replacement
        return "side",_compact(args)
    a=native.split("|")
    assert a[0]==seed
    category=a[-1]
    if module=="movement_runtime":
        assert len(a)==5 and a[1]==battle and a[2].isdigit() and a[3] in actors
        assert category in ("jitter_angle","jitter_radius")
        category="movement"
    elif module=="search_runtime":
        assert len(a)==7 and a[1]==battle and a[2].isdigit() and a[3] in actors
        assert a[4].isdigit() and a[5].isdigit()
        assert category.startswith(("search_angle:","search_radius:","waypoint:","anchor:"))
        category="search"
    elif module=="attack_variant_runtime":
        assert len(a)==7 and a[1]==battle and a[2].isdigit() and set(a[3:5])==actors
        assert str(int(a[5]))==a[5]
        category="variant"
    else:
        assert module in DOMAINS[category]
        if category in ("hit","crit","hit_location"):
            assert a[1]==battle and a[2].isdigit() and set(a[3:5])==actors
            if category=="hit_location":
                assert len(a)==8 and str(int(a[5]))==a[5]
            else:
                assert len(a)==9 and a[5]=="basic" and a[6] in ("counter","basic") and a[7]==""
        else:
            assert a[1] in actors
            if category=="injury_tactics":
                assert len(a)==5 and a[2] in ("movement","variant")
            elif category in ("defense","punish"):
                assert len(a)==4 and a[2].split(":")[0] in actors-{a[1]}
                assert len(a[2].split(":"))==(2 if category=="defense" else 3)
            else:
                assert len(a)==4 and str(int(a[2]))==a[2]
    return category,"|".join([replacement,*a[1:]])


def _tape(spec,receipt,counts):
    seed,battle=spec["seed"],spec["battle"]
    actors={spec["own"],spec["enemy"]}
    mode,label=receipt["mode"],receipt["label"]
    cut,queries=receipt["prefix_count"],receipt["queries"]
    assert mode in ("sample","identity")
    assert type(cut) is int and 0<=cut<=len(queries)
    if mode=="sample":
        assert isinstance(label,str) and re.fullmatch("[a-f0-9]{16}",label) and label!=seed
        assert 0<cut<len(queries) and receipt["boundary"] is not None
    else:
        assert label is None
    binding={}
    assigned=set()
    for i,(module,raw,effective,hexdigest,first) in enumerate(queries):
        assert type(first) is int
        if raw not in binding:
            assert first==i and effective not in assigned
            assigned.add(effective)
            binding[raw]=(first,sha256(effective.encode("utf-8")).digest())
            counts["distinct"]+=1
            if i>=cut:counts["fresh"]+=1
        else:
            assert first==binding[raw][0]
            counts["repeats"]+=1
            if first<cut<=i:counts["frozen_reuse"]+=1
        expected=label if mode=="sample" and first>=cut else seed
        category,address=_address(module,raw,seed,battle,actors,expected)
        assert effective==address and binding[raw][1].hex()==hexdigest
        counts["domain_"+category]+=1
        counts["prefix_queries" if i<cut else "post_queries"]+=1
        counts["renamed"]+=int(raw!=effective)
    if mode=="sample":assert counts["fresh"] and counts["renamed"]
    obs=receipt["observers"]
    assert set(obs)<=OBSERVERS and all(type(n) is int and n>=0 for n in obs.values())
    counts["observer_reads"]=sum(obs.values())
    counts["queries"]=len(queries)
    return binding


def _boundary(spec,b,binding,counts):
    r=b["random"]
    w,at=b.get("focal"),r["boundary"]
    if at is None:
        assert w is None and r["mode"]=="identity" and r["prefix_count"]==len(r["queries"])
        return
    assert at["seed"]==spec["seed"] and at["battle"]==spec["battle"]
    assert at["own"]==spec["own"] and at["target"]==spec["enemy"]
    assert at["order"]==b["order"] and set(at["actors"])==set(at["order"])
    assert all(w[k]==at[k]for k in ("own","target","tick","native","prefix_length","state","rng"))
    assert at["rng"]==b["rng"]["initial"]==b["rng"]["terminal"]
    assert at["actors"][w["own"]]["stamina"]==w["sta"]
    edge=w["prefix_length"]
    for actor,body in at["actors"].items():
        pending=body["pending"]
        rows=[a for a in b["attacks"] if a[3]==actor and a[0]<edge and (a[13] is None or a[13]>=edge)]
        if pending is None:
            assert not rows
            continue
        a,=rows
        assert body["attack_start_seq"]==a[0] and body["attack_active_tick"]==a[2]
        assert pending["target_id"]==a[4] and pending["attack_variant"]==a[5]
        assert pending["recovery_until_tick"]==body["attack_recovery_until_tick"]
        counts["pending"]+=1
        for key in (_key(spec["seed"],a[4],a[0],"parry"),
                    _key(spec["seed"],a[4],f"{actor}:{a[1]}","defense")):
            if key in binding and binding[key][0]<r["prefix_count"]:
                counts["pending_prior_addresses"]+=1


def _impacts(spec,b,binding,counts):
    seed,battle=spec["seed"],spec["battle"]
    events=b["raw_events"]
    locations={z[0]:z for z in b["zones"]}
    assert len(locations)==len(b["zones"])
    for a in b["attacks"]:
        seq,t,actor,enemy,variant=a[0],a[6],a[3],a[4],a[5]
        if a[9] is None:
            assert a[10] is None and a[17] is None and seq not in locations
            continue
        payload=events[a[13]]["payload"]
        category="counter" if a[15]=="counter" else "basic"
        base=(seed,battle,t,actor,enemy,"basic",category,"")
        hit=binding[_key(*base,"hit")][1]
        assert a[9]==hit.hex() and a[10]==payload["hit_roll"]==round(_unit(hit),12)
        assert a[16]==payload["hit_chance"]
        counts["hit_keys"]+=1
        if a[17] is None:
            assert seq not in locations and payload.get("crit_roll") is None
            continue
        crit=binding[_key(*base,"crit")][1]
        assert a[17]==payload["crit_roll"]==round(_unit(crit),12)
        counts["crit_keys"]+=1
        # A counter is not assigned a new basic attack pointer. The actor-local
        # ordinal used for anatomy, on the other hand, counts both types.
        pointer=b["counter_sources"].get(str(seq),seq)
        z=locations[seq]
        assert z[1:5]==[t,actor,enemy,variant]
        loc=binding[_key(seed,battle,t,actor,enemy,pointer,variant,"hit_location")][1]
        assert loc.hex()==z[5] and _unit(loc)==z[6]
        assert abs(z[6]-payload["hit_zone_roll"])<1e-9 and z[7]==payload["hit_zone"]
        weights=payload["hit_zone_weights"]
        q=z[6]*sum(weights.values())
        family=ZONES[-1]
        for zone in ZONES:
            q-=weights[zone]
            if q<0:
                family=zone
                break
        assert family==payload["hit_zone_family"]
        counts["zone_keys"]+=1
        if family in LIMBS:
            idx=sum(x[3]==actor and x[0]<a[13] for x in b["attacks"])
            assert idx==payload["anatomical_attack_index"]
            side_key=_compact(["anatomical_side_v1",seed,battle,t,actor,enemy,idx,variant,family])
            value=binding[side_key][1]
            assert z[8]==value[:8].hex()==payload["hit_side_digest"]
            assert z[7]==("LEFT_" if _word(value)<2**63 else "RIGHT_")+LIMBS[family]
            counts["side_keys"]+=1
        else:
            assert z[8] is None and z[7]==family


def check(spec,branch):
    """Check all provider keys, then every recorded action-specific draw."""
    counts=Counter()
    seed,battle=spec["seed"],spec["battle"]
    r=branch["random"]
    binding=_tape(spec,r,counts)
    _boundary(spec,branch,binding,counts)
    if "windows" not in branch:
        assert r["mode"]=="identity" and r["boundary"] is None
        return dict(counts)
    _impacts(spec,branch,binding,counts)
    for w in branch["windows"]:
        if len(w["pool"])<=1:
            assert w["key_hash"] is None and w["index"]==0
            continue
        key=_key(seed,battle,w["tick"],w["own"],w["target"],w["deadline"],w["previous"] or "")
        index,value=binding[key]
        assert w["key_hash"]==value.hex() and w["index"]==_word(value)%len(w["pool"])
        if w["applied"]:
            assert index<r["prefix_count"]
            assert any(row[0]=="attack_variant_runtime" and row[1]==key for row in r["queries"][:r["prefix_count"]])
        counts["variant_keys"]+=1
    for d in branch["draws"]:
        value=binding[_key(seed,d[1],d[2],"parry")][1]
        assert value.hex()==d[3] and _unit(value)==d[5] and _unit(value,8)==d[6]
        counts["parry_keys"]+=1
    for d in branch["chains"]:
        if not d[12]:continue
        value=binding[_key(seed,d[1],d[3],"chain")][1]
        assert d[9] and d[12]==value.hex() and d[11]==_unit(value)
        offer=d[5][_word(value,8)%len(d[5])]
        assert d[6]==(offer if d[11]<d[10] else None)
        counts["chain_keys"]+=1
    return dict(counts)
