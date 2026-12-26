"""Stage 3.5 data-only audit. No application import, kernel, service or database."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
ART = ROOT / "artifacts"
D = ART / "stage3_4d-20261220-1352"
C = ART / "stage3_4c-20261220-1229"
A = ART / "stage3_3_v2-20261220-0700"
D_PIN = "8061564493291349fd892f54e9ebdc7b6995bab2c06e28546256536aa1a30a90"
TRIPLE = ["jab", "cross", "hook"]
COST = dict(jab=6, cross=7, hook=8)
HISTORY_COLUMNS = "seq start due kind variant outcome damage cost sta_before previous contact result_event reach distance".split()


def _digest(obj):
    data = json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    return sha256(data).hexdigest()


def _checked(path, pin):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != pin:
        raise ValueError(f"prior SHA-256 mismatch: {path.name}")
    return raw


def _prior():
    from tests.stage3_4d_verify import verify as verify_d
    from tests.stage34c_verify import verify as verify_c
    receipt = json.loads(_checked(D / "verification.json", D_PIN))
    self_pin = receipt["files"]["verification.json"]
    receipt["files"]["verification.json"] = None
    assert _digest(receipt) == self_pin
    receipt["files"]["verification.json"] = D_PIN
    for name,pin in receipt["files"].items():
        _checked(D/name,pin)
    data = json.loads((D/"learning_evidence.json").read_bytes())
    p = data["protocol"]
    assert _digest(p)==data["protocol_sha256"]==receipt["protocol_sha256"]
    assert verify_d(data)==receipt["independent"]
    for path,pin in p["prior"]["c_files"].items():
        _checked(ROOT/path,pin)
    cc = json.loads((C/"learning_evidence.json").read_bytes())
    vc = json.loads((C/"verification.json").read_bytes())
    assert _digest(cc["protocol"])==cc["protocol_sha256"]==p["prior"]["c_protocol"]==vc["protocol_sha256"]
    assert _digest(cc["census"])==cc["protocol"]["census_sha256"]
    assert verify_c(cc)==vc["independent"]
    for case in cc["protocol"]["cases"]:
        assert _digest(case["initial"])==case["input"]
    for path,pin in p["prior"]["c_prior"]["stage33"].items():
        _checked(A/path,pin)
    prev = json.loads((A/"learning_evidence.json").read_bytes())
    raw_pins = json.loads((A/"verification.json").read_bytes())["evidence_sha256"]
    for path,pin in raw_pins.items():
        _checked(A/path,pin)
    assert prev["protocol_sha256"]==raw_pins["protocol.json"] and prev["protocol"]==json.loads((A/"protocol.json").read_bytes())
    assert prev["attacks"]["plan_sha256"]==raw_pins["strike-plan.json"]
    assert prev["doses"]["protocol_sha256"]==raw_pins["dose-protocol.json"]
    assert prev["attacks"]["plan"]==json.loads((A/"strike-plan.json").read_bytes())
    assert prev["doses"]["protocol"]==json.loads((A/"dose-protocol.json").read_bytes())
    source_drift={}
    for path,pin in p["source_sha256"].items():
        actual=sha256((ROOT/path).read_bytes()).hexdigest() if (ROOT/path).is_file() else None
        if actual!=pin:
            source_drift[path]=[pin,actual]
            assert path.startswith(("ARENA_SERVER_ONE_LUNCHER/", "Server/app/services/control_center", "Server/tests/test_scc"))
    pins=dict(stage34d=receipt["files"],protocol34d=data["protocol_sha256"],stage34c=p["prior"]["c_files"],
        protocol34c=cc["protocol_sha256"],stage33=p["prior"]["c_prior"]["stage33"],
        protocols33={name:raw_pins[name] for name in ("protocol.json","strike-plan.json","dose-protocol.json")},
        raw33=len(raw_pins),inputs34c=len(cc["protocol"]["cases"]),inputs34d=len(p["cases"]),
        checked34c=vc["independent"]["checked"],checked34d=receipt["independent"]["checked"],source_drift=source_drift)
    return data, cc["census"], prev, pins


def _by(rows, field):
    d={row[field]:row for row in rows}
    assert len(d)==len(rows)
    return d


def _records(columns,rows):
    return [dict(zip(columns,x,strict=True)) for x in rows]


def _ordinary(case):
    name="ordinary"
    used=set()
    while name in case["aliases"]:
        if name in used or name in case["arms"]:
            raise ValueError("ambiguous/cyclic replay alias")
        used.add(name)
        name=case["aliases"][name]
    return case["arms"][name]


def _size(rows):
    return dict(n=len(rows),with_window=sum(bool(r["triple"]) for r in rows),
                decisions=sum(r["triple"] for r in rows),fights=[r["id"] for r in rows])


def _coverage(rows):
    out={}
    for field in ("side","learner","opponent","speed","agility","interval","acts_first","start_sta","role"):
        groups=defaultdict(list)
        for row in rows:
            groups[str(row[field])].append(row)
        out[field]={k:_size(v) for k,v in groups.items()}
    return out


def _store(roster, name, participant, level, earned=None, equipment=None):
    skip={"combatant_id","team_id","slot_index","spawn_x_cm","spawn_z_cm","spawn_facing_deg","display_name",
          "hero_id","user_id","snapshot_diagnostics"}
    card={k:v for k,v in participant.items() if k not in skip}
    assert level == participant["initiative"]-3*participant["speed_base"]-2*participant["agility_base"]-participant["vision_base"]
    item=dict(snapshot=card, hero_id=participant["hero_id"], generation_Q=level, earned_level=earned,
              equipment=equipment, loadout=participant["snapshot_diagnostics"].get("loadout_source"),
              initial_attributes_sha256=_digest(card))
    assert roster.setdefault(name,item)==item


def _funnel(attacks):
    jabs=[x for x in attacks if x["variant"]=="jab"]
    return dict(own_starts=len(attacks), jab_starts=len(jabs),
                resolved_jabs=sum(x["outcome"] in ("hit","miss","passive_dodge","block","perfect_block","parried") for x in jabs),
                hits=sum(x["outcome"]=="hit" for x in jabs),
                blocked_jabs=sum(x["outcome"] in ("block","perfect_block") for x in jabs),
                jab_outcomes=dict(Counter(x["outcome"] for x in jabs)))


def _held(case,spec,cols,roster):
    tag=case["id"]
    initial=spec["initial"]
    assert _digest(initial)==spec["input"]==case["input"]
    assert initial["battle_uuid"]==spec["battle"] and initial["seed_fingerprint"]==spec["seed"]
    row=_ordinary(case)
    own,other=spec["own"],spec["enemy"]
    people=_by(initial["participants"],"combatant_id")
    left,right=people[own],people[other]
    assert own==row["own"] and left["team_id"]==spec["side"] and left["hero_id"]==spec["learner"]
    assert right["hero_id"]==spec["opponent"] and left["team_id"]!=right["team_id"]
    assert row["input"]==case["input"] and row["ticks"]==48
    fresh=case["cohort"]=="fresh"
    prefix="N" if fresh else "M"
    i,j=spec["learner"]%100,spec["opponent"]%100
    learner,opponent=f"{prefix}{i:02}",f"{prefix}O{j:02}"
    _store(roster,learner,left,1 if fresh else 1+(i//4)%2,equipment=[])
    _store(roster,opponent,right,1 if fresh else 1+j//4,equipment=[])
    context=dict(id=tag,input=spec["input"],battle=spec["battle"],own=own,target=other,cohort=case["cohort"],
                 side=spec["side"],learner=learner,opponent=opponent)
    def get(table):return _records(cols[table],row[table])
    def relation(field):
        return "higher" if left[field]>right[field] else "lower" if left[field]<right[field] else "equal"
    attacks=_by(get("attacks"),"seq")
    timeline=_by(get("timeline"),"tick")
    chain=get("chains")
    cadence=_by(get("cadence"),"seq")
    frames=get("frames")
    starts=[a for a in attacks.values() if a["actor"]==own]
    selected=[]
    exclusions=[]
    chain_for={c["previous_seq"] for c in chain if c["actor"]==own}
    assert len(chain_for)==sum(c["actor"]==own for c in chain)
    for x in starts:
        if x["variant"]=="jab" and x["outcome"]=="hit" and x["seq"] not in chain_for:
            why=("max_depth" if x["type"]=="chain" else "no_next_tick" if x["result_tick"]==47 else "no_callback")
            exclusions.append([x["seq"],x["result_tick"],why])
    for y in chain:
        parent=attacks[y["previous_seq"]]
        t=y["tick"]
        own_turn=y["actor"]==own
        delta=t-parent["result_tick"] if parent["result_tick"] is not None else None
        why=("opponent" if not own_turn else "mismatch" if (parent["actor"],parent["target"],y["target"])!=(own,other,other)
             else "stale" if delta!=1 else "after_cross" if parent["variant"]=="cross"
             else "blocked" if parent["outcome"] in ("block","perfect_block") else "not_landed_jab"
             if parent["variant"]!="jab" or parent["outcome"]!="hit" or parent["result_kind"]!="DAMAGE"
             else "unavailable" if not y["available"] else "partial_set" if y["candidates"]!=TRIPLE else None)
        if why:
            exclusions.append([parent["seq"],t,why,y["reason"],y["candidates"],y["selected"],parent["variant"],parent["outcome"]])
            continue
        assert parent["type"]!="chain" and parent["due"]==t-1 and parent["target"]==other
        assert y["sta"]>=max(COST.values()) and y["sta"]==timeline[t-1]["sta"]
        action=y["selected"] or "stop"
        children=[x for x in starts if x["start"]==t and x["type"]=="chain"]
        child=children[0] if children else None
        assert len(children)==int(action!="stop")
        if child:
            assert child["target"]==other and child["cost"]==COST[action] and child["variant"]==action
            assert cadence[child["seq"]]["previous"]==parent["seq"] and cadence[child["seq"]]["authorized"]
        token=f'{spec["seed"]}|{own}|{parent["seq"]}|chain'
        key=sha256(token.encode()).digest()
        assert key.hex()==y["key"] and y["roll"]==int.from_bytes(key[:8],"big")/2**64
        proposed=TRIPLE[int.from_bytes(key[8:16],"big")%3]
        assert action==(proposed if y["roll"]<y["willingness"] else "stop")
        incoming=[]
        for f in frames:
            if f["tick"]!=t or not f["visible"] or f["remaining"] not in (2,3):continue
            shot=attacks[f["seq"]]
            if shot["variant"] not in ("hook","heavy"):continue
            assert shot["actor"]==other and shot["target"]==own and shot["due"]==t+f["remaining"]
            assert f["first_seen"] is not None
            mature=t>=f["first_seen"]+f["delay"]
            assert ("reaction" not in f["vetoes"])==mature
            incoming.append(dict(seq=f["seq"],variant=shot["variant"],due=shot["due"],remaining=f["remaining"],
                                 seen=f["first_seen"],delay=f["delay"],mature=mature))
        # The timeline is end-of-tick, not a policy input. Fold in any direct
        # contacts at t before the chain phase, not later t counters.
        prior=timeline[t-1]
        hp={own:prior["hp"],other:prior["other_hp"]}
        for attack in attacks.values():
            if attack["result_tick"]==t and attack["type"]!="counter":
                hp[attack["target"]]-=attack["hp_loss"]
        selected.append(dict(context,index=len(selected),tick=t,previous_seq=parent["seq"],sta=y["sta"],native=action,
            order=row["order"],roll=y["roll"],willingness=y["willingness"],proposed=proposed,candidates=y["candidates"],
            key=y["key"],native_action=y["action"],incoming=incoming,hp=hp[own],other_hp=hp[other],
            last_xy=[prior[k] for k in ("x","z","other_x","other_z")],parent=[parent["start"],parent["result_tick"],parent["damage"]],
            child_seq=child["seq"] if child else None,child_result=child["outcome"] if child else None,
            child_damage=child["damage"] if child and child["result_tick"] is not None else None,
            previous_recovery=prior["recover"],previous_basic=prior["next_basic"],injuries_at_t=None,effects_at_t=None))
    results=dict(context,**_funnel(starts),triple=len(selected),eligible=sum(x["available"] and x["actor"]==own for x in chain),
        role=left["primary_role"],start_sta=left["starting_stamina"],speed=relation("speed_base"),agility=relation("agility_base"),
        interval=relation("basic_attack_interval_ticks"),acts_first=row["order"][0]==own,excluded=exclusions,
        events=row["events"],terminal=row["terminal"],rng=row["rng"],native_actions=[x["native"] for x in selected])
    return results,selected


def _history(data,census,prev,roster):
    strikes=prev["attacks"]
    full={}
    cohorts={"archive":ART/"stage3_2-20261219-1954/development-heroes.json","fresh":A/"roster.json"}
    people={key:json.loads(_checked(f,strikes["plan"]["rosters"]["archived" if key=="archive" else key]))
            for key,f in cohorts.items()}
    for key,batch in people.items():
        for actor,meta in zip(batch,prev["cohorts"][key],strict=True):
            assert _digest(actor)==meta["snapshot_digest"]
            _store(roster,meta["alias"],actor,meta["Q"],meta["earned_level"],meta["equipped"])
    prior=_by([x for x in data["history"]["units"] if x["cohort"]=="duels"],"id")
    replays=_by([x for x in data["cases"] if x["cohort"]=="inspected_full"],"id")
    template=next(s["initial"] for s in data["protocol"]["cases"] if s["id"]=="room-4-0")
    columns=data["protocol"]["columns"]
    for entry in census["duels"]:
        key, spec, own = entry["id"],entry["spec"],entry["learner"]
        seen=prior[key]
        assert seen["own"]==own and all(seen[k]==entry[k] for k in ("input","battle","seed","snapshot","events","terminal","order"))
        cohort="archive" if key.startswith("room-") else "fresh"
        aliases=prev["cohorts"][cohort]
        actors=[]
        for i,side in enumerate(("a","b")):
            j=spec["student" if spec["side"]==side else "opponent"]
            hero=people[cohort][j]
            placement={k:template["participants"][i][k] for k in ("spawn_x_cm","spawn_z_cm","spawn_facing_deg","slot_index")}
            actors.append(dict(hero,**placement,team_id=side,combatant_id=f"{side}-0-hero-{hero['hero_id']}"))
        initial=dict(template,participants=actors,room_id=spec["room"],battle_uuid=entry["battle"],
                     seed_fingerprint=entry["seed"],snapshot_checksum=entry["snapshot"],
                     team_a_user_ids=[actors[0]["user_id"]],team_b_user_ids=[actors[1]["user_id"]])
        assert _digest(initial)==entry["input"]
        assert next(x["combatant_id"] for x in actors if x["team_id"]==spec["side"])==own
        other,=[x["combatant_id"] for x in actors if x["combatant_id"]!=own]
        if entry["trace_key"]:
            paired=prev["doses"]["paired_actions"][key]
            trace_key=paired["mapping"]["ordinary"]["trace_key"]
            raw=json.loads((A/"dose-raw"/f"room-{key}-ordinary.json").read_bytes())
            assert trace_key==entry["trace_key"]==_digest(paired["traces"][trace_key])
            assert raw["trace"]==dict(paired["traces"][trace_key],run=f"dose:{key}:ordinary")
            assert raw["input"]==entry["input"]
            proof=raw
        else:
            raw=json.loads((A/"strike-raw"/f"{key}-ordinary.json").read_bytes())
            linked,=[r for r in strikes["rooms"] if r["id"]==key and r["arm"]=="ordinary"]
            assert raw["input_sha256"]==entry["input"]==linked["sha256"]
            proof=raw["proof"]
            assert proof==linked["instrumented"]==linked["control"]["proof"]
            packed=_records(linked["actions"]["columns"],linked["actions"]["rows"])
            assert len(packed)==len(raw["trace"]["attacks"])
            for p,r in zip(packed,raw["trace"]["attacks"],strict=True):
                assert all(p[k]==r[k] for k in ("actor","target","seq","previous","tick","due","damage","outcome"))
        assert all(proof[k]==entry[k] for k in ("events","terminal","rng"))
        trace=raw["trace"]
        assert trace["battle"]==entry["battle"] and trace["order"]==entry["order"]
        attacks=[x for x in trace["attacks"] if x["actor"]==own]
        index=_by(attacks,"seq")
        compact=[]
        payments=[]
        for x,old in zip(attacks,seen["own_starts"],strict=True):
            assert [x[k] for k in ("seq","tick","due","kind","variant","outcome","damage","cost","sta_before")]==old
            compact.append(old+[x.get(k) for k in ("previous","contact","result_event","reach","start_cm")])
            if x["kind"]!="chain":
                continue
            parent=index[x["previous"]]
            assert x["actor"]==parent["actor"]==own and x["target"]==parent["target"]==other
            assert parent["contact"]==x["tick"]-1 and parent["outcome"]=="hit"
            if parent["variant"]!="jab":
                assert parent["variant"]=="cross" and x["variant"]=="hook"
                continue
            assert x["sta_before"]>=8 and x["cost"]==COST[x["variant"]]
            payments.append(x["seq"])
        stops=[]
        if key in replays:
            rerun=_ordinary(replays[key])
            assert all(rerun[k]==entry[k] for k in ("events","terminal","rng","input","order"))
            repeat=_records(columns["chains"],rerun["chains"])
            rshots=_by(_records(columns["attacks"],rerun["attacks"]),"seq")
            duplicate=[]
            for y in repeat:
                if y["actor"]!=own or y["candidates"]!=TRIPLE:continue
                parent=index[y["previous_seq"]]
                assert y["target"]==other and y["available"] and parent["variant"]=="jab"
                assert parent["outcome"]=="hit" and parent["contact"]==y["tick"]-1
                if y["selected"]:
                    x,=[x for x in attacks if x["previous"]==parent["seq"] and x["kind"]=="chain"]
                    assert y["selected"]==x["variant"] and x["damage"]==rshots[x["seq"]]["damage"]
                    duplicate.append(x["seq"])
                else:
                    stops.append([y["tick"],y["previous_seq"],y["sta"],y["action"],y["roll"],y["willingness"]])
            assert duplicate==payments
        full[key]=dict(learner=aliases[spec["student"]]["alias"],opponent=aliases[spec["opponent"]]["alias"],
            side=spec["side"],own=own,target=other,starts=compact,paid=payments,stops=stops if key in replays else None,
            distinct_known_triples=len(payments)+len(stops),funnel=_funnel(attacks),
            **{k:entry[k] for k in ("battle","seed","input","snapshot","events","terminal","order","trace_key")})
    assert len({x["input"] for x in full.values()})==len(full)==30
    variants=defaultdict(Counter)
    for x in full.values():
        for shot in _records(HISTORY_COLUMNS,x["starts"]):
            if shot["seq"] in x["paid"]:
                v=variants[shot["variant"]]
                v.update(n=1,damage=shot["damage"],zero_damage=int(not shot["damage"]))
                v.update([shot["outcome"]])
    return dict(duels=full,columns=HISTORY_COLUMNS,per_variant={k:dict(v) for k,v in variants.items()},
                stop_columns="tick previous_seq sta action roll willingness".split(),paid=sum(len(f["paid"]) for f in full.values()),
                repeated_inputs=sorted(replays),deduplicated_paid=sum(len(full[k]["paid"]) for k in replays),
                extra_stops=sum(len(full[k]["stops"]) for k in replays),unreported_stops=len(full)-len(replays),
                funnel={k:sum(r["funnel"][k] for r in full.values()) for k in ("own_starts","jab_starts","resolved_jabs","hits")})


def _summary(fights,windows):
    selected=[x for x in windows if x["cohort"]==fights[0]["cohort"]]
    result={k:sum(z[k] for z in fights) for k in ("own_starts","jab_starts","resolved_jabs","hits","blocked_jabs","eligible","triple")}
    den=Counter(z["triple"] for z in fights)
    incoming=[q for y in selected for q in y["incoming"]]
    result.update(fights=len(fights),with_triple=sum(bool(z["triple"]) for z in fights),
        decisions_per_fight={str(n):v for n,v in den.items()},by=_coverage(fights),native=dict(Counter(x["native"] for x in selected)),
        min_sta=min(y["sta"] for y in selected),max_sta=max(y["sta"] for y in selected),
        below24=sum(y["sta"]<24 for y in selected),in18_20=sum(18<=y["sta"]<20 for y in selected),
        visible_2_3=len(incoming),mature_2_3=sum(q["mature"] for q in incoming),missing_4=sum(y["tick"]+4>47 for y in selected),
        missing_12=sum(y["tick"]+12>47 for y in selected),missing_24=sum(y["tick"]+24>47 for y in selected),
        truncated_paid=sum(y["child_result"]=="truncated" for y in selected),
        exclusions=dict(Counter(x[2] for y in fights for x in y["excluded"])),
        no_triple=[k for k,y in _coverage(fights)["learner"].items() if not y["decisions"]])
    return result


def collect():
    if not __debug__:raise ValueError("assertions required")
    data,census,prev,pins=_prior()
    plan=data["protocol"]
    specs=_by(plan["cases"],"id")
    roster,fights,windows={},[],[]
    for case in data["cases"]:
        if case["cohort"] not in ("mechanics","fresh"):continue
        row, offered=_held(case,specs[case["id"]],plan["columns"],roster)
        fights.append(row)
        windows.extend(offered)
    summary={name:_summary([x for x in fights if x["cohort"]==name],windows) for name in ("fresh","mechanics")}
    history=_history(data,census,prev,roster)
    baseline={k:sorted({r["snapshot"][k] for n,r in roster.items() if n.startswith("N")})
              for k in ("starting_hp","starting_stamina","attack_power","defense_base")}
    return dict(pins=pins,windows=windows,fights=fights,summary=summary,history=history,roster=roster,
        natural_common=baseline,
        schema_uk="Один рядок на рішення: id + input + battle + own + target + previous_seq + tick. "
            "N/M — учень, NO/MO — суперник у природній/контрольній групі. A/R — окремі раніші когорти. "
            "Індекс рішення в бою від нуля. Ознаки зіставлення в by — з боку учня. incoming — лише видимі "
            "hook/heavy із залишком 2–3 такти; mature означає завершену реакцію. Наявність загрози до реакції "
            "не можна використовувати. parent = [старт, контакт, шкода]. last_xy — чотири координати на t−1. "
            "HP за архівом: залишок t−1 мінус прямі влучання до рішення у t. STA — точна з callback. "
            "null — відсутнє поле, не нуль. Архів окремо не зберіг карту травм і ефектів на кожному рішенні. "
            "Q — якість генерації, не набутий рівень. У history 27 боїв без відомостей про відмови; "
            "повторні 3 бої звірено за хешами і локальними стартами, оплачено лише раз. "
            "excluded: [seq,контакт,причина] або [seq,t,категорія,вето,варіанти,вибір,попередній варіант,наслідок].")


if __name__=="__main__":
    report=collect()
    print({k:{field:v for field,v in d.items() if field!="by"} for k,d in report["summary"].items()})
    print(report["history"]["per_variant"])
