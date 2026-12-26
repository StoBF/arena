"""Recount prior recorded trajectories only. No engine, fitting or policy imports.

The attack witness is forensic, never an input channel to a new policy. A
completed cancellation is retained with its actual type, not counted as a hit.
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OLD7 = ROOT / "artifacts/stage3_7-20261220-1839"
OLD8 = ROOT / "artifacts/stage3_8-20261220-1931"
PINS = {
    OLD7: ("4d75631682a0f1f201dfa7b0cd24acf24f4a3085636c3605ad59b45411f7fd09",
           "6184567263bdab0a433b0cbe2a97f5820b37ab32fa0abe7cb9683eba544964aa"),
    OLD8: ("e60bd3dc83cf9467adfa5fd8313e46c15ced5e330f55459933aec1d50372548e",
           "f1f301366c03aa9d43626107aebc6ece37ab86978559eed12a8b3a969b89e0c5"),
}
MODEL37 = "ab5d62279be507faa1fa4825f332821c738c0f706ec68a57bd79f15dbe804b47"


def _encode(obj):
    return json.dumps(obj,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()


def _digest(obj):
    return sha256(_encode(obj)).hexdigest()


def _source(folder):
    pin,protocol=PINS[folder]
    def checked(name,h):
        blob=(folder/name).read_bytes()
        if sha256(blob).hexdigest()!=h:raise ValueError(f"{folder.name}/{name}: file hash mismatch")
        return blob
    v=json.loads(checked("verification.json",pin))
    assert _digest(dict(v,verification_sha256=None))==v["verification_sha256"]
    hashes=dict(v["files"],**{"verification.json":pin})
    assert set(hashes)=={"REPORT_UK.md","learning_evidence.json","verification.json","changes.json"}
    checked("REPORT_UK.md",hashes["REPORT_UK.md"]).decode("utf8")
    c=json.loads(checked("changes.json",hashes["changes.json"]))
    e=json.loads(checked("learning_evidence.json",hashes["learning_evidence.json"]))
    p=e["protocol"]
    assert _digest(p)==protocol==e["protocol_sha256"]==v["protocol_sha256"]==c["protocol_sha256"]
    assert _digest(e["audit"])==p["audit_sha256" if folder==OLD8 else "coverage_sha256"]
    assert v["measured_sha256"]==hashes["learning_evidence.json"]
    assert v["model_sha256"]==MODEL37 and _digest(v["independent"])==v["independent_sha256"]
    assert v["protected_after"]==c["protected_sha256"]==_digest({k:x["after"]for k,x in c["protected"].items()})
    keys=("audit","protocol","protocol_sha256","schema")
    if folder==OLD7:
        keys+=("calibration_protocol","calibration_sha256","controls")
        assert _digest(e["calibration_protocol"])==v["calibration_sha256"]==e["calibration_sha256"]
        assert _digest(e["samples"])==v["samples_sha256"]==e["freeze_model"]["log"]
        assert _digest(e["fit"])==v["fit_sha256"]
        raw=e["serialized"]["final"].encode()
        assert raw==_encode(e["fit"]["final"]["model"])
    else:
        assert p["prior_protocol"]==PINS[OLD7][1]
        assert _digest(e["controls"])==v["controls_sha256"]
        assert _digest(e["screening"])==v["screening"] and _digest(e["recruitment"])==v["selection"]
        raw=p["serialized_model"].encode()
    assert sha256(raw).hexdigest()==MODEL37
    head=_encode({k:e[k] for k in keys})[:-1]+b',"records":[]}'
    assert sha256(head).hexdigest()==v["header_sha256"]
    for path,h in p["source_pins"].items():
        assert c["added_offline"][path]["after"]==h==sha256((ROOT/path).read_bytes()).hexdigest()
    assert len({s["id"] for s in p["inputs"]})==len(p["inputs"])
    for s in p["inputs"]:
        assert _digest(s["initial"])==s["input"]
        assert s["initial"]["seed_fingerprint"]==s["seed"] and s["initial"]["battle_uuid"]==s["battle"]
    assert len({r["id"] for r in e["records"]})==len(e["records"])
    assert all(r["status"]=="complete" for r in e["records"])
    return e,dict(directory=folder.name,files=hashes,protocol=protocol,header=v["header_sha256"],
        self_sha256=v["verification_sha256"],snapshots=len(p["inputs"]),records=len(e["records"]),
        lab_files=c["added_offline"],protected=c["protected_sha256"],model=MODEL37)


def _resolve(r,label):
    seen=set()
    while label in r["aliases"]:
        assert label not in seen and label not in r["arms"]
        seen.add(label)
        label=r["aliases"][label]
    return label,r["arms"][label]


def _openings(records,specs,tag):
    logical="A" if tag=="T" else "N"
    rows,missing=[],[]
    debits,credits=Counter(),Counter()
    for r in records:
        s=specs[r["id"]]
        physical,b=_resolve(r,logical)
        assert b["input"]==s["input"]==r["input"] and b["own"]==s["own"]==r["own"]
        w=b["focal"]
        if w is None:
            missing.append(r["id"])
            continue
        own,edge=b["own"],w["prefix_length"]
        assert w["own"]==own and w["target"]==s["enemy"] and w["applied"] and w["eligible"]
        starts=[a for a in b["attacks"] if a[3]==own]
        first=min(starts,key=lambda x:x[0])
        assert first[0]==w["start_seq"] and first[15]=="ordinary"
        assert edge<=w["charge_seq"]<first[0] and first[1]==w["tick"]
        actor=next(x for x in s["initial"]["participants"] if x["combatant_id"]==own)
        balance=actor["starting_stamina"]
        assert balance==actor["stamina_base"]==w["cap"]
        paid=[]
        for seq,t,who,reason,delta,before,after,_ in b["flow"]:
            if who!=own or seq>=edge:continue
            assert before==balance and after-before==delta and t<=w["tick"]
            balance=after
            paid.append([seq,t,reason,delta,before,after])
            (debits if delta<0 else credits)[reason]+=abs(delta)
        assert balance==w["sta"] and [f[1] for f in paid]==list(range(w["tick"]))
        assert all(f[2] in ("move_search","move_engage") and f[3]==-1 for f in paid)
        rows.append(dict(id=r["id"],logical=logical,physical=physical,input=s["input"],own=own,
            tick=w["tick"],cap=w["cap"],starting=actor["starting_stamina"],sta=balance,
            prefix_length=edge,prefix=w["prefix"],first_seq=first[0],flow=paid))
    exact=sum(x["cap"]-x["sta"]==x["tick"] for x in rows)
    assert exact==len(rows)=={"T":142,"E":48,"L":12,"R":95,"Q":12}[tag] and not credits
    return dict(n=len(rows),rooms=len(records),missing=missing,exact=exact,debits=dict(debits),
                credits=dict(credits),rows=rows)


def _native(records,specs):
    all_windows,firsts,proof=[],[],[]
    bands=[set(),set()]
    same=Counter()
    for r in records:
        name,b=_resolve(r,"N")
        own,target=r["own"],specs[r["id"]]["enemy"]
        starts={a[0]:a for a in b["attacks"]}
        paid={f[0]:f for f in b["flow"]}
        assert len(starts)==len(b["attacks"])
        resolved=[a for a in starts.values() if a[13] is not None]
        assert len({a[13] for a in resolved})==len(resolved)
        assert all(a[0]<a[13]<b["event_count"] and a[1]<=a[6] for a in resolved)
        assert all({a[3],a[4]}=={own,target} for a in starts.values())
        assert all((a[13] is None)==(a[6] is None) for a in starts.values())
        wins=[]
        found=False
        for w in b["windows"]:
            assert w["own"]==own and w["target"]==target and w["selected"]==w["native"]
            edge,t=w["prefix_length"],w["tick"]
            assert all((a[6]<=t if a[13]<edge else a[6]>=t)for a in resolved)
            before=sorted((a for a in resolved if a[13]<edge),key=lambda a:a[13])
            mine=[a[13] for a in before if a[3]==own]
            inbound=[a[13] for a in before if a[4]==own]
            match=bool(w["eligible"] and {"jab","cross"}<=set(w["legal"]) & set(w["pool"]) and mine and inbound)
            keys="tick prefix_length prefix own target sta cap eligible gate pool legal slots start_seq charge_seq realized authorization".split()
            z={k:w[k] for k in keys}
            z.update(prior_own=mine,prior_incoming=inbound,matches=match)
            wins.append(z)
            if not match:continue
            # A committed action is an ex-post check, never the filter.
            a,f=starts[w["start_seq"]],paid[w["charge_seq"]]
            assert a[3:6]==[own,target,w["realized"]] and a[15]==w["authorization"]=="ordinary"
            assert edge<=f[0]==a[21]<a[0] and f[1]==a[1]==t and f[2]==own
            assert f[5]==w["sta"] and abs(f[4]+a[14])<1e-8
            z["payment"]=f
            fraction=w["sta"]/w["cap"]
            all_windows.append(fraction)
            if not found:firsts.append(fraction)
            found=True
            for i,(lo,hi) in enumerate(((24,55),(64,95))):
                if lo<=t<=hi:bands[i].add(r["id"])
            relevant=[a for a in before if a[6]==t]
            same["windows"]+=bool(relevant)
            same["own"]+=sum(a[3]==own for a in relevant)
            same["incoming"]+=sum(a[4]==own for a in relevant)
            same["later_excluded"]+=sum(a[6]==t and a[13]>=edge for a in resolved)
        proof.append(dict(id=r["id"],own=own,target=target,physical=name,input=r["input"],
                         attacks=b["attacks"],windows=wins,event_count=b["event_count"]))
    summary=dict(windows=len(all_windows),rooms=len(firsts),below60=sum(x<.6 for x in all_windows),
        first_below60=sum(x<.6 for x in firsts),band_rooms=[len(b)for b in bands],
        overlap=len(bands[0]&bands[1]),union=len(bands[0]|bands[1]))
    assert len(records)==96 and summary==dict(windows=231,rooms=90,below60=33,first_below60=2,
                                               band_rooms=[72,75],overlap=61,union=86)
    return dict(summary,same_tick=dict(same),records=proof)


def collect():
    if not __debug__:raise ValueError("assertions required")
    seven,c7=_source(OLD7)
    eight,c8=_source(OLD8)
    assert eight["audit"]["source"]["files"]==c7["files"]
    openings={}
    for e,tags in ((seven,"TEL"),(eight,"RQ")):
        specs={s["id"]:s for s in e["protocol"]["inputs"]}
        for tag in tags:
            records=[r for r in e["records"] if r["id"].startswith(tag+":")]
            openings[tag]=_openings(records,specs,tag)
            if tag=="R":native=_native(records,specs)
    audit=dict(source={"3.7":c7,"3.8":c8},opening=openings,native_R=native,
        columns=dict(opening_flow="seq tick reason delta before after".split(),
             attacks=eight["protocol"]["columns"]["attacks"],payment=eight["protocol"]["columns"]["flow"]),
        interpretation="One actual opening per eligible room. T=A, others=N, aliases resolved. R all reported legal ordinary windows, not only 3.8 applied openings. Strict result_seq < prefix_length; forensic availability and payment are not evidence of actor awareness. No historical rows enter training.")
    return audit,seven,eight
