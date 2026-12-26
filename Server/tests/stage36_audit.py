"""Recount the sealed 3.5 receipts. Standard library and two data readers only.

The archive is exploratory. No engine import, draw generator or policy call.
An unresolved F path is None; the true zero for an unchanged path is distinct.
"""
from collections import Counter
import hashlib
import json
from math import isclose
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
OLD = ROOT / "artifacts/stage3_5-20261220-1624"
VERIFICATION = "bd8d5dbbe86c5cbb118d6ce477e1162a09049822ed278a1ddf2abdf860e17d01"
PROTOCOL = "06e25fd148b7540b62ddb55c47a6bb68eab01afd35c5a21e2996dd8fa7a26981"
COST = dict(jab=6, cross=7, hook=8)
CUTS = ("4", "12", "24", "t71")
MISSING = tuple(f"U:{i:03d}" for i in (0, 4, 7, 30, 31, 36, 43, 70, 79, 91, 100, 136))
PREFIX = ("own", "target", "tick", "previous_seq", "opened", "parent_result_seq",
          "prefix_length", "prefix", "state", "rng", "key_hash", "roll", "willingness",
          "proposed", "native", "sta", "view", "actors", "candidates")


def _digest(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                                     separators=(",", ":")).encode()).hexdigest()


def _checked(path, pin):
    raw = path.read_bytes()
    if hashlib.sha256(raw).hexdigest() != pin:
        raise ValueError(f"3.5 digest mismatch: {path.name}")
    return raw


def _receipt():
    return json.loads(_checked(OLD / "verification.json", VERIFICATION))


def checked_evidence():
    """Return original 3.5 evidence with canonical protocol and exact file pins verified."""
    manifest = _receipt()["files"]
    for name in ("REPORT_UK.md", "changes.json"):
        _checked(OLD / name, manifest[name])
    e = json.loads(_checked(OLD / "learning_evidence.json", manifest["learning_evidence.json"]))
    if _digest(e["protocol"]) != PROTOCOL or e["protocol_sha256"] != PROTOCOL:
        raise ValueError("unrecognized historical protocol")
    return e


def _provenance(e):
    receipt = _receipt()
    pins = dict(receipt["files"], **{"verification.json": VERIFICATION})
    changes = json.loads(_checked(OLD / "changes.json", pins["changes.json"]))
    _checked(OLD / "REPORT_UK.md", pins["REPORT_UK.md"])
    assert _digest(e) == pins["learning_evidence.json"]
    assert _digest(e["protocol"]) == PROTOCOL == e["protocol_sha256"] == receipt["protocol_sha256"]
    assert e["protocol"]["version"] == dict(flags=[False, False], migration="0062_dodge_lesson",
                                           mode="one_v_one", rules="pvp_legacy_r1_5")
    # Never import stale code from the archive or launch the combat application.
    for tool in ("stage35_verify.py", "stage35_check.py"):
        path = "Server/tests/" + tool
        _checked(ROOT / path, changes["added_offline"][path]["after"])
    from tests.stage35_verify import verify
    from tests.stage35_check import check
    assert verify(e) == receipt["independent"]
    assert check(e) == receipt["independent_thresholds"]
    return dict(files=pins, protocol=PROTOCOL, independent=receipt["independent"]["checked"],
                original_campaign_cost=receipt["including_cleanup"], root=OLD.name)


def _one(records, **matches):
    row, = [r for r in records if all(r[k] == value for k, value in matches.items())]
    return row


def _table(cols, arm, name):
    return [dict(zip(cols[name], data, strict=True)) for data in arm[name]]


def _metrics(cols, arm, start, end):
    """start is the exclusive count BEFORE the decision, hence the inclusive first result_seq."""
    own = arm["own"]
    done = [q for q in _table(cols, arm, "attacks") if q["result_seq"] is not None
            and q["result_seq"] >= start and q["result_tick"] is not None and q["result_tick"] <= end]
    spent = [x for x in _table(cols, arm, "flow")
             if x["actor"] == own and x["seq"] >= start and x["tick"] <= end]
    dodge = -sum(x["delta"] for x in spent if x["reason"] == "dodge_attempt")
    sent = sum(x["damage"] for x in done if x["actor"] == own)
    taken = sum(x["damage"] for x in done if x["target"] == own)
    return dict(outgoing=sent, incoming=taken, hp_dealt=sum(x["hp_loss"] for x in done if x["actor"] == own),
                hp_lost=sum(x["hp_loss"] for x in done if x["target"] == own), dodge_sta=round(dodge, 8),
                spent=round(-sum(min(x["delta"], 0) for x in spent), 8),
                regen=round(sum(max(x["delta"], 0) for x in spent), 8), score=round(sent-taken-.02*dodge, 8))


def _recount(cols, record, name):
    arm = record["arms"][name]
    w = arm["focal"]
    whole = _metrics(cols, arm, 0, arm["timeline"][-1][0])
    assert all(isclose(v, record["outcomes"][name]["whole"][k], abs_tol=1.e-6) for k,v in whole.items())
    if record["group"] == "full":
        return whole
    assert arm["ticks"] == 72 and arm["timeline"][-1][0] == 71
    assert arm["end"] == "time_limit" and arm["win"] is None
    if not w:
        # No invented focal point. Full-path values are only used to check
        # identical-arm differences for those fighting without an opportunity.
        return {k:whole for k in CUTS}
    out = {}
    for k in CUTS:
        end = 71 if k == "t71" else w["tick"] + int(k)
        out[k] = _metrics(cols,arm,w["prefix_length"],end)
        if k != "t71":
            assert all(isclose(v, record["outcomes"][name][k][key], abs_tol=1.e-6)
                       for key,v in out[k].items())
    return out


def _decision(cols, spec, arm):
    """Require the original hit and native tactical decision, not a random replacement."""
    assert arm["input"] == spec["input"] and arm["own"] == spec["own"]
    matches = [w for w in arm["windows"] if w["tick"] <= 47]
    w = arm["focal"]
    assert (matches[0] if matches else None) == w
    for later in arm["windows"]:
        if later != w:
            assert not later["applied"] and later["request"] is None
            assert later["selected"] == later["realized"] == later["native"]
    if not w:
        return None
    assert w["applied"] and w["line"] and w["target"] == spec["enemy"]
    assert w["candidates"] == list(COST) and w["opened"] == w["tick"]-1 < w["until"]-1
    parent = _one(_table(cols,arm,"attacks"), seq=w["previous_seq"], actor=w["own"], target=w["target"])
    assert parent["variant"] == "jab" and parent["outcome"] == "hit" and parent["type"]!="counter"
    assert parent["result_tick"] == w["tick"]-1
    assert parent["result_seq"] == w["parent_result_seq"] < w["prefix_length"]
    decision = _one(_table(cols,arm,"chains"), tick=w["tick"], actor=w["own"],
                    target=w["target"], previous_seq=w["previous_seq"])
    assert decision["available"] and decision["candidates"] == w["candidates"]
    assert decision["sta"] == w["sta"] and decision["key"] == w["key_hash"]
    raw = hashlib.sha256(f'{spec["seed"]}|{w["own"]}|{w["previous_seq"]}|chain'.encode()).digest()
    assert raw.hex() == w["key_hash"]
    assert w["roll"] == int.from_bytes(raw[:8],"big") / 2**64
    assert w["proposed"] == w["candidates"][int.from_bytes(raw[8:16],"big")%3]
    assert w["native"] == (decision["selected"] or "stop")
    assert (w["native"] == "stop") == (decision["reason"] == "tactical_preference")
    assert w["native"] == (w["proposed"] if w["roll"] < w["willingness"] else "stop")
    if w["realized"] == "stop":
        assert w["cost"] == 0 and w["start_seq"] is None and w["charge_seq"] is None
    else:
        shot = _one(_table(cols,arm,"attacks"), seq=w["start_seq"], actor=w["own"], target=w["target"])
        debit = _one(_table(cols,arm,"flow"),seq=w["charge_seq"],actor=w["own"])
        assert w["prefix_length"] <= debit["seq"] < shot["seq"]
        assert shot["variant"] == w["realized"] and shot["type"] == "chain"
        assert shot["start"] == debit["tick"] == w["tick"]
        assert shot["cost"] == w["cost"] == COST[w["realized"]] and isclose(-debit["delta"],w["cost"])
        assert debit["reason"]=="basic_attack_"+w["realized"] and isclose(debit["before"],w["sta"])
    return w


def _sumrows(items):
    if not items:
        return None
    return {key:round(sum(r[key] for r in items),8) for key in items[0]}


def _delta(vals, name, reference):
    if vals[name] is None or vals[reference] is None:
        return None
    return [round(vals[name][k]["score"]-vals[reference][k]["score"],8) for k in CUTS]


def _short(cols, record, spec):
    native = record["arms"]["native"]
    w = _decision(cols,spec,native)
    assert record["tick"] == (w["tick"] if w else None)
    if w:
        assert w["selected"] == w["realized"] == w["native"]
    declines = bool(w and w["native"]=="stop")
    cost = COST[w["proposed"]] if w else None
    mask = bool(declines and w["sta"] - cost >= 12)
    paths = dict(N="native",F="native",J="native")
    physical = {}
    for key, arm in record["arms"].items():
        match = _decision(cols,spec,arm)
        assert arm["order"] == native["order"] and arm["rng"]["initial"] == native["rng"]["initial"]
        if match:
            assert all(match[k] == w[k] for k in PREFIX)
            assert match["selected"] == match["realized"]
            if mask:
                for alias,action in (("F",w["proposed"]),("J","jab")):
                    if match["realized"]==action:
                        paths[alias]=key
        else:
            assert w is None and key=="native"
        physical[key] = _recount(cols,record,key)
    if mask:
        assert paths["J"]!="native"
        if paths["F"]=="native":
            paths["F"]=None
    if record["group"]=="fresh":
        paths.update(rule=record["surfaces"]["choice"]["rule"], jab=record["surfaces"]["choice"]["constant"])
    data={name:physical.get(path) for name,path in paths.items()}
    return dict(id=record["case_id"],learner=spec["learner"],opponent=spec["opponent"],side=spec["side"],
                input=spec["input"],tick=record["tick"],previous_seq=w["previous_seq"] if w else None,
                proposed=w["proposed"] if w else None,native=w["native"] if w else None,
                sta=w["sta"] if w else None,cost=cost,mask=mask,paths=paths,
                proof=digest_prefix(w),delta_F_N=_delta(data,"F","N"),delta_J_N=_delta(data,"J","N"),
                delta_J_F=_delta(data,"J","F"),
                delta_rule_N=_delta(data,"rule","N") if "rule" in data else None,
                delta_jab_N=_delta(data,"jab","N") if "jab" in data else None,
                delta_rule_jab=_delta(data,"rule","jab") if "rule" in data else None,
                physical={k:dict(stamp={n:arm[n] for n in ("events","terminal","ticks","end","rng")},
                                 metrics=physical[k]) for k,arm in record["arms"].items()})


def digest_prefix(w):
    return _digest({k:w[k] for k in PREFIX}) if w else None


def _totals(records,key):
    return [round(sum(r[key][i] for r in records),8) for i in range(len(CUTS))] if records else None


def _full(record_set,specs,cols,receipt):
    by_room = {x["case_id"]:x for x in record_set}
    planned = [c for c in specs.values() if c["group"]=="full"]
    assert len(planned)==12 and all(x["kind"]=="short" for x in planned)
    schedule = [a for a in receipt["attempts"] if a[0]=="full"]
    assert len(schedule)==receipt["including_cleanup"]["full"]==33
    assert len(by_room)==len(record_set)==11 and all(a[3]==1200 for a in schedule)
    assert {s["id"] for s in planned} - set(by_room)=={"P:011"}
    assert not any(a[1]=="P:011" for a in schedule)
    assert {(a[1],a[2]) for a in schedule}=={(k,z) for k in by_room for z in ("native","constant","rule")}
    outcomes=[]
    decisions=[]
    scores={}
    for record in record_set:
        key=record["case_id"]
        spec=specs[key]
        scores[key]={}
        for name, arm in record["arms"].items():
            end=arm["timeline"][-1]
            assert arm["end"]=="elimination" and arm["ticks"]==end[0]<1200
            assert end[2]==arm["final_hp"][spec["own"]] and end[4]==arm["final_hp"][spec["enemy"]]
            assert (end[2]<=0)!=(end[4]<=0)
            assert arm["win"]==int(end[2]>0)
            result = _recount(cols,record,name)
            scores[key][name]=result["score"]
            terminal_attacks=[r for r in _table(cols,arm,"attacks") if r["result_tick"]==end[0]
                              and r["result_seq"] is not None and r["hp_loss"]>0]
            assert terminal_attacks
            outcomes.append(dict(id=key,arm=name,horizon=1200,end=arm["end"],terminal_tick=end[0],
                elapsed_ticks=end[0]+1,final_hp=[end[2],end[4]],win=arm["win"],metrics=result,
                lethal_tick=[[q["seq"],q["result_seq"],q["actor"],q["damage"],q["hp_loss"]] for q in terminal_attacks],
                events=arm["events"],terminal=arm["terminal"]))
            if name!="rule":continue
            for w in arm["windows"]:
                assert w["applied"]
                obs=w["threat_diag"]
                mature=bool(obs and obs["visible"] and obs["first_seen"] is not None and
                            obs["first_seen"]+obs["delay"]<=w["tick"] and obs["remaining"]>0)
                assert bool(w["view"]["threat"])==mature
                assert not (mature and obs["variant"]in("hook","heavy")and obs["remaining"] in (2,3))
                sta,cap=w["sta"],w["view"]["cap"]
                # This is the old contextual rule stripped of threat handling.
                # It is NOT the old 12-STA-only 'stamina' comparator.
                predicted=("stop" if sta-6<12 else "jab" if sta-7<12 or (sta-7)/cap<.60 else "cross")
                assert predicted==w["selected"]==w["realized"]
                decisions.append(dict(id=key,tick=w["tick"],previous_seq=w["previous_seq"],sta=sta,cap=cap,
                    predicted=predicted,actual=w["realized"],proposed=w["proposed"],warning=obs,mature=mature,
                    after_jab=sta-6,after_cross=sta-7))
    assert len(decisions)==58 and sum(w["actual"]=="stop"for w in decisions)==8
    improved={person for person in {specs[k]["learner"] for k in by_room}
              if all(sum(s["rule"]-s[z] for k,s in scores.items() if specs[k]["learner"]==person)>0
                     for z in ("native","constant"))}
    assert improved=={"P00","P03","P05"} and specs["P:011"]["learner"] in improved
    totals={}
    for arm in ("native","constant","rule"):
        these=[r for r in outcomes if r["arm"]==arm]
        totals[arm]=dict(wins=sum(x["win"] for x in these),totals=_sumrows([x["metrics"]for x in these]),
                         terminal_tick_sum=sum(r["terminal_tick"]for r in these))
    return dict(executions=len(outcomes),template_kind="short",executed_group="full",cutoff=1200,
                unplayed="P:011",unplayed_learner=specs["P:011"]["learner"],improved=sorted(improved),
                best_possible_improved=len(improved),totals=totals,terminal_rows=outcomes,
                rule_actions=dict(Counter(w["actual"]for w in decisions)),rule_rows=decisions,
                warnings=dict(Counter("none" if not w["warning"] else "mature" if w["mature"] else "immature"
                                      for w in decisions)),
                note_uk="kind=short — позначка шаблону. Усі виконані траєкторії є повними боями. "
                        "58/58 дій відтворені лише за STA та місткістю, включно з межею 60%; це не старий "
                        "компаратор лише з резервом 12. Усі 8 відмов лишали б після jab менше 12 STA. "
                        "P:011 стосується P05, вже кращого за обидва контролі, тож четвертого учня не додасть.")


def collect(e=None):
    if not __debug__:
        raise RuntimeError("run without -O")
    if e is None:
        e=checked_evidence()
    source=_provenance(e)
    plan=e["protocol"]
    specs={s["id"]:s for s in plan["inputs"]}
    cols=plan["columns"]
    assert all(r["status"]=="complete" for r in e["records"])
    def short(group):
        return [_short(cols,r,specs[r["case_id"]]) for r in e["records"] if r["group"]==group and r["first"]]
    u=short("fresh")
    assert len(u)==144 and {r["id"]for r in u}=={f"U:{i:03}" for i in range(144)}
    empty=[r for r in u if r["tick"] is None]
    declined=[r for r in u if r["native"]=="stop"]
    paid=[r for r in u if r["native"] in COST]
    assert (len(empty),len(declined),len(paid))==(85,25,34)
    assert all(x["mask"] for x in declined)
    assert all(not any(r["delta_rule_N"]) and not any(r["delta_jab_N"]) for r in empty)
    missing=[r["id"] for r in u if r["paths"]["F"] is None]
    assert tuple(missing)==MISSING
    available=[r for r in declined if r["paths"]["F"] is not None]
    assert len(available)==13 and _totals(available,"delta_F_N")==[70,59,66,-11]
    rule_counts=Counter(r["arms"][r["surfaces"]["choice"]["rule"]]["focal"]["realized"]
                        for r in e["records"] if r["group"]=="fresh" and r["tick"] is not None)
    assert rule_counts=={"cross":56,"jab":3}
    assert _totals(declined,"delta_rule_N")[2]==150 and _totals(paid,"delta_rule_N")[2]==-31
    assert _totals(u,"delta_rule_jab")[2:]==[3,-16]
    development=short("dev")
    first=[r for r in development if r["mask"]]
    hooks=[r for r in first if r["proposed"]=="hook"]
    assert len(development)==35 and len(first)==15 and len(hooks)==6
    assert _totals(first,"delta_F_N")[2]==-23 and _totals(hooks,"delta_F_N")[2]==-38
    return dict(source=source,cuts=list(CUTS),missing_hook=missing,old_u=u,
        u=dict(n=len(u),empty=len(empty),declines=len(declined),continued=len(paid),rule=dict(rule_counts),
            declined_proposals=dict(Counter(r["proposed"]for r in declined)),
            delta_rule_N_on_declines=_totals(declined,"delta_rule_N"),
            delta_rule_N_on_continuations=_totals(paid,"delta_rule_N"),
            delta_rule_jab=_totals(u,"delta_rule_jab"),delta_J_N=_totals(u,"delta_J_N"),
            available_only_F_N=_totals(available,"delta_F_N"),available_only_J_F=_totals(available,"delta_J_F")),
        dev=dict(n=len(development),declines=len(first),hooks=len(hooks),rows=first,
                 delta_F_N=_totals(first,"delta_F_N"),delta_F_N_hooks=_totals(hooks,"delta_F_N")),
        full=_full([r for r in e["records"] if r["group"]=="full"],specs,cols,_receipt()),
        notes_uk="Усі старі дані лише описові. Фізичні ключі paths адресують матеріалізовані гілки 3.5. "
                 "null — відсутнє спостереження, не нуль. Зрізи від межі подій до t+4/+12/+24 і до t71 "
                 "включно. За відсутності вікна збережено однакові цілі траєкторії, парна різниця нуль.")
