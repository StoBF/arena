"""Recount the sealed 3.9 data, never import an engine, learner, or prior runner.

Scores and all new aggregates use cross minus jab. The old signs are inverted
only at the assertion against the historical integer-centipoint labels.
"""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5


ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "artifacts/stage3_9-20261220-2020"
VERIFICATION_PIN = "c360e57de295b269f4540916447f623fee03680e97234cd3b9e31b2e0769d790"
PROTOCOL_PIN = "c0d8de1ed0002c22f2445868ac268f2ecc79babe44781b278650dcba3176a8e6"
ACTION_FIELDS = {"request", "selected", "realized", "refusal", "charge_seq", "start_seq", "cost", "authorization"}


def _encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def digest(obj):
    return sha256(_encode(obj)).hexdigest()


def _read(name, pin):
    raw = (OLD/name).read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError(f"3.9 artifact mismatch: {name}")
    return raw


def _snapshot(s):
    state = s["initial"]
    assert digest(state) == s["input"]
    keys = "room_id mode arena_id arena_version arena_checksum tick_rate sim_version team_directives participants"
    x = {k:state[k] for k in keys.split()}
    assert not any(state["team_directives"].values()) and not any(a["team_directive"] for a in state["participants"])
    if state.get("required_capabilities"):
        x["required_capabilities"] = state["required_capabilities"]
    checksum = sha256(json.dumps(x, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert checksum == s["snapshot"] == state["snapshot_checksum"]
    key = f"{state['sim_version']}:{state['room_id']}:{checksum}"
    seed = sha256(key.encode()).hexdigest()[:16]
    assert seed == s["seed"] == state["seed_fingerprint"]
    assert str(uuid5(NAMESPACE_URL, f"combat-v2:{key}:{seed}")) == s["battle"] == state["battle_uuid"]


def _original():
    v = json.loads(_read("verification.json", VERIFICATION_PIN))
    assert digest(dict(v, verification_sha256=None)) == v["verification_sha256"]
    assert set(v["files"]) == {"REPORT_UK.md","learning_evidence.json","changes.json"}
    files = dict(v["files"], **{"verification.json":VERIFICATION_PIN})
    _read("REPORT_UK.md", files["REPORT_UK.md"]).decode("utf8")
    c = json.loads(_read("changes.json", files["changes.json"]))
    e = json.loads(_read("learning_evidence.json", files["learning_evidence.json"]))
    p = e["protocol"]
    assert digest(p) == PROTOCOL_PIN == v["protocol_sha256"] == c["protocol_sha256"] == e["protocol_sha256"]
    assert v["measured_sha256"] == files["learning_evidence.json"]
    assert digest(v["independent"]) == v["independent_sha256"]
    assert digest(e["audit"]) == p["audit_sha256"]
    assert digest(dict(initial=c["initial"])) == c["initial_file_sha256"] == p["initial_sha256"]
    header = _encode({k:e[k] for k in ("schema","protocol","protocol_sha256","audit")})[:-1]+b',"records":['
    assert len(header) == v["header_size"] and sha256(header+b"]}").hexdigest() == v["header_sha256"]
    assert v["at_freeze"]["short"] == v["at_freeze"]["full"] == 0
    assert v["frozen"] <= v["first_call"] <= v["first_practice"]
    assert v["state"] == "practice_stop" and e["practice_gate"] == {"proceed":False,"reason":"constant"}
    assert p["rules"] == dict(mode="one_v_one",ruleset="pvp_legacy_r1_5",migration="0062_dodge_lesson",
                              ARENA_TRAINING_ENABLED=False,ARENA_LEARNED_DODGE_ENABLED=False)
    assert digest({k:x["after"] for k,x in c["protected"].items()}) == c["protected_sha256"] == p["protected_sha256"]
    assert all(c["added_offline"][k]["after"] == h for k,h in p["source_pins"].items())
    for k,x in c["added_offline"].items():
        assert sha256((ROOT/k).read_bytes()).hexdigest() == x["after"]
    assert digest(e["samples"]) == e["freeze_model"]["samples"] == v["sample_sha256"]
    assert e["freeze_model"]["hashes"] == v["model_hashes"]
    for name in "FS":
        assert _encode(e["models"][name]) == e["serialized"][name].encode()
        assert digest(e["models"][name]) == v["model_hashes"][name]
    assert len(p["inputs"]) == 156
    for s in p["inputs"]+[p["calibration"]]:
        _snapshot(s)
    for key in ("id","battle","seed","input"):
        assert len({s[key] for s in p["inputs"]}) == len(p["inputs"])
    return e, dict(directory=OLD.name, date=p["frozen"], files=files, verification_self_sha256=v["verification_sha256"],
                   protocol=PROTOCOL_PIN, header=v["header_sha256"], models=v["model_hashes"],
                   protected=p["protected_sha256"], source_pins=p["source_pins"], inputs=156, calibration_inputs=1)


def _known(b, spec):
    """Reconstruct the first opportunity using completion sequence, never later damage."""
    own, other = spec["own"], spec["enemy"]
    assert b["input"] == spec["input"] and b["own"] == own and b["band"] == spec["band"]
    assert b["end"] == "time_limit" and b["ticks"] == 144 and b["win"] is None
    assert len(b["raw_events"]) == b["event_count"]
    assert all(t["seq"] == i for i,t in enumerate(b["raw_events"]))
    played = None
    for w in b["windows"]:
        assert (w["own"],w["target"]) == (own,other)
        edge = w["prefix_length"]
        def latest(src,dst):
            return max((a for a in b["attacks"] if (a[3],a[4]) == (src,dst) and a[13] is not None
                        and a[13] < edge), key=lambda a:a[13], default=None)
        mine, theirs = latest(own,other),latest(other,own)
        assert [w["own_result"],w["incoming_result"]] == [x[0] if x else None for x in (mine,theirs)]
        both = mine is not None and theirs is not None
        assert both == w["exchanged"] and w["in_band"] == (spec["band"][0]<=w["tick"]<=spec["band"][1])
        assert w["eligible"] == (w["gate"] is None)
        assert w["applied"] == (played is None and both and w["eligible"] and w["in_band"])
        if not w["applied"]:
            assert w["request"] is None and w["selected"] == w["native"]
            continue
        assert {"jab","cross"} <= set(w["legal"]) & set(w["pool"]) & set(w["slots"])
        assert mine[6] <= w["tick"] and theirs[6] <= w["tick"]
        src, = [z for z in b["resolutions"] if z["seq"] == mine[0]]
        assert (src["actor"],src["target"],src["result_seq"]) == (own,other,mine[13])
        known = (other in src["seen_before"] and other in src["seen_after"] and src["type"]!="counter"
                 and src["available_tick"] is not None and src["available_tick"]<=w["tick"]
                 and src["outcome"] in ("hit","block","miss","dodge","parried","interrupted","whiff"))
        assert w["feedback"] is ((mine[8]>0) if known else None)
        assert w["actor_observation"]["feedback"] is w["feedback"]
        played = w
    assert b["focal"] == played
    return played


def _cut(b, w, until):
    own, edge = w["own"], w["prefix_length"]
    assert b["timeline"][-1][0] >= until
    impacts = [a for a in b["attacks"] if a[13] is not None and a[13]>=edge and a[6]<=until]
    for a in impacts:
        raw = b["raw_events"][a[13]]
        assert raw["tick"] == a[6] >= w["tick"] and raw["event_type"] == a[7]
        if a[7] in ("DAMAGE","MISS","DODGE"):
            assert raw["actor_combatant_id"] == a[3] and raw["target_ids"] == [a[4]]
            assert raw["payload"]["amount"] == a[8]
        else:
            assert a[8] == 0
    flow = [x for x in b["flow"] if x[0]>=edge and x[1]<=until and x[2]==own]
    sent = sum(a[8] for a in impacts if a[3]==own)
    taken = sum(a[8] for a in impacts if a[4]==own)
    active = -sum(x[4] for x in flow if x[3]=="dodge_attempt")
    return dict(outgoing=sent,incoming=taken,score=round(sent-taken-.02*active,8),
                hp_dealt=sum(a[12] for a in impacts if a[3]==own),hp_lost=sum(a[12] for a in impacts if a[4]==own),
                dodge_sta=active,spent=round(sum(max(0,-x[4]) for x in flow),8),
                regen=round(sum(max(0,x[4]) for x in flow),8))


def _attack(b, spec, variant):
    w, events = b["focal"], b["raw_events"]
    t,edge = w["tick"],w["prefix_length"]
    own,enemy = w["own"],w["target"]
    a, = [x for x in b["attacks"] if (x[0],x[3],x[4]) == (w["start_seq"],own,enemy)]
    assert a[15]=="ordinary" and w["request"]==w["selected"]==w["realized"]==a[5]==variant
    assert a[1]==t and a[2]==a[6]==t+(1 if variant=="jab" else 2) and a[13] > a[0]
    assert edge<=a[21]==w["charge_seq"]<a[0]
    payment, = [x for x in b["flow"] if x[0]==a[21]]
    assert payment[1:4]==[t,own,"basic_attack_"+variant] and payment[5]==w["sta"]
    assert abs(payment[4]+a[14])<1e-8 and w["cost"]==a[14]==(6 if variant=="jab" else 7)
    debit,start,end=(events[x] for x in (a[21],a[0],a[13]))
    assert debit["event_type"]=="STAMINA_SPENT" and debit["payload"]["amount"]==a[14]
    assert start["event_type"]=="ATTACK_START" and start["payload"]["attack_variant"]==variant
    assert start["tick"]==debit["tick"]==t and start["actor_combatant_id"]==debit["actor_combatant_id"]==own
    assert start["target_ids"]==[enemy] and end["payload"]["attack_variant"]==variant
    # Ordinary direct-hit addresses contain resolution tick, not strike label or local event number.
    address=[spec["seed"],spec["battle"],a[6],own,enemy,"basic","basic","","hit"]
    key=sha256("|".join(map(str,address)).encode()).digest()
    roll=round(int.from_bytes(key[:8],"big")/(1<<64),12)
    assert a[9]==key.hex() and a[10]==roll==end["payload"]["hit_roll"]
    assert a[16]==end["payload"]["hit_chance"] and a[16] is not None
    cuts={str(lag):_cut(b,w,t+lag) for lag in (24,48)}
    for cut in cuts.values():
        cut.update(direct=a[8],later_outgoing=cut["outgoing"]-a[8],exchange_without_direct=cut["score"]-a[8])
    return dict(start_seq=a[0],charge_seq=a[21],price=a[14],variant=variant,actual=a[5],outcome=a[18],
                damage=a[8],hp_loss=a[12],result_tick=a[6],result_seq=a[13],chance=a[16],hit_key=a[9],
                hit_roll=a[10],crit_roll=a[17],cuts=cuts,events=b["events"],terminal=b["terminal"],rng=b["rng"])


def _pair(r,s):
    left,right=(r["arms"][k]for k in "AB")
    x,y=left["focal"],right["focal"]
    assert left["order"]==right["order"] and left["rng"]["initial"]==right["rng"]["initial"]
    common={k:z for k,z in x.items()if k not in ACTION_FIELDS}
    assert common=={k:z for k,z in y.items()if k not in ACTION_FIELDS}
    edge=x["prefix_length"]
    prefix=left["raw_events"][:edge]
    assert prefix==right["raw_events"][:edge] and digest(prefix)==x["prefix"]
    assert all(x[k] for k in ("prefix","state","rng","key_hash","actor_observation"))
    assert x["native_index_calls"]==1 and x["rng_stable"]
    a,b=_attack(left,s,"jab"),_attack(right,s,"cross")
    assert a["chance"]==b["chance"] and a["hit_key"]!=b["hit_key"] and a["hit_roll"]!=b["hit_roll"]
    assert b["result_tick"]==a["result_tick"]+1 and b["price"]==a["price"]+1
    delta={k:round(b["cuts"][k]["score"]-a["cuts"][k]["score"],8) for k in ("24","48")}
    assert delta["24"]==-r["paired"]["A-B"]["24"]["score"]==-r["sample"]["delta_cp"]/100
    tag=("both" if a["damage"] else "cross_only") if b["damage"] else ("jab_only" if a["damage"] else "neither")
    pending=[q[0]for q in left["attacks"]if q[0]<edge and (q[13] is None or q[13]>=edge)]
    assert pending==[q[0]for q in right["attacks"]if q[0]<edge and (q[13] is None or q[13]>=edge)]
    return dict(id=r["id"],learner=s["learner"],opponent=s["opponent"],side=s["side"],band=s["band"],
                input=s["input"],own=x["own"],target=x["target"],tick=x["tick"],sta=x["sta"],cap=x["cap"],
                prefix=x["prefix"],prefix_length=edge,state=x["state"],rng=x["rng"],native=x["native"],
                key_hash=x["key_hash"],actor_observation=x["actor_observation"],own_result=x["own_result"],
                incoming_result=x["incoming_result"],pending=pending,prechoice_sha256=digest(common),
                A=a,B=b,delta=delta,direct_group=tag)


def _summary(pairs,cut):
    values=[x["delta"][cut]for x in pairs]
    return dict(n=len(values),cross=sum(v>0 for v in values),jab=sum(v<0 for v in values),
                ties=values.count(0),total=round(sum(values),8),mean=round(sum(values)/len(values),8) if values else None)


def collect():
    if not __debug__:raise ValueError("assertions required")
    e,source=_original()
    specs={x["id"]:x for x in e["protocol"]["inputs"] if x["group"]=="practice"}
    assert len(e["records"])==len(specs)==96 and [r["id"]for r in e["records"]]==list(specs)
    pairs,excluded={},{}
    for r in e["records"]:
        key=r["id"]
        assert r["status"]=="complete" and r["input"]==specs[key]["input"]
        windows=[_known(b,specs[key])for b in r["arms"].values()]
        if windows==[None]:
            assert r["aliases"]=={"B":"A"}
            excluded[key]="no_opportunity"
        else:
            assert set(r["arms"])==set("AB") and not r["aliases"] and all(windows)
            assert windows[0]["feedback"] is windows[1]["feedback"]
            if windows[0]["feedback"] is None:excluded[key]="unknown"
            else:pairs[key]=_pair(r,specs[key])
        assert r["excluded"]==excluded.get(key) and (r["sample"] is not None)==(key in pairs)
    assert Counter(excluded.values())==dict(unknown=8,no_opportunity=26)
    assert [r["sample"]for r in e["records"]if r["sample"]]==e["samples"]
    values=list(pairs.values())
    tables={}
    for label,table in e["models"].items():
        tables[label]={}
        for cell,stat in table["cells"].items():
            members=[pairs[x["id"]] for x in e["samples"]if x[label]==cell]
            row=tables[label][cell]=_summary(members,"24")
            assert row["n"]==stat["n"] and row["total"]==-stat["sum_cp"]/100
            assert stat["supported"] and stat["action"]=="cross" and row["total"]>0
            row["stored_choice"]=stat["action"]
    primary=_summary(values,"24")
    assert (primary["n"],primary["cross"],primary["jab"],primary["ties"],primary["total"])==(62,30,18,14,140)
    direct={tag:_summary([x for x in values if x["direct_group"]==tag],"24")
            for tag in ("cross_only","jab_only","both","neither")}
    assert [x["n"] for x in direct.values()]==[21,8,21,12]
    assert direct["jab_only"]["total"]+direct["cross_only"]["total"]==131
    persistence=_summary(values,"48")
    decisive=[r["delta"]for r in values if r["delta"]["24"]!=0]
    retained=sum(x["24"]*x["48"]>0 for x in decisive)
    reversed_n=sum(x["24"]*x["48"]<0 for x in decisive)
    tied=sum(x["48"]==0 for x in decisive)
    assert (persistence["total"],len(decisive),retained,reversed_n,tied)==(97,48,30,13,5)
    persistence.update(decisive=len(decisive),retained=retained,reversed=reversed_n,new_ties=tied,
                       original_ties=_summary([r for r in values if not r["delta"]["24"]],"48"))
    return dict(source=source,eligible=sorted(pairs),pairs=pairs,excluded=excluded,primary=primary,
                persistence=persistence,tables=tables,direct_groups=direct,
                checks=dict(equal_chances=len(pairs),different_keys=len(pairs),different_rolls=len(pairs),
                            extra_tick_and_sta=len(pairs),pending=sum(bool(x["pending"])for x in values)),
                scope="Historical only. All signed effects are cross minus jab. Direct groups are retrospective, not eligibility or ranking features."),e
