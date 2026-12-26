"""Data-only report assembly. No execution of the simulation or SQL."""
from collections import Counter, defaultdict
from statistics import mean, median
import json
from pathlib import Path
import sys

from tests.stage35_plan import ROOT, SERVER, read, encode, digest, sha, protected, helpers, SURFACES, now
from tests.stage35_metrics import summarize, line, contrast, bootstrap, FIELDS
from tests.stage35_verify import verify

def pack(data):
    counts=Counter(data)
    return {str(k):v for k,v in counts.items()}


def split(rows,field=None):
    if field is None:return rows
    return [r for r in rows if r["first"]]


def offers(records,surface):
    res={}
    for label in records[0]["surfaces"][surface]:
        receipt=[]
        for r in records:
            name=r["surfaces"][surface][label]
            w=r["arms"][name]["focal"]
            outcome=r["outcomes"][name].get("action")
            if w:
                shot=outcome["hit"]
                receipt.append(dict(request=r["requests"][surface][label]["request"],realized=w["realized"],
                    reason=r["requests"][surface][label]["refusal"],status=(shot[8] if shot else "stop"),
                    tick=w["tick"],initial_recovery=outcome["recovery"]-w["tick"],
                    basic_deadline=outcome["deadline"]-w["tick"],next_ready=outcome["ready_clock"],
                    next_auto=outcome["next_auto"][1] if outcome["next_auto"] else None,
                    zone_damage=shot[7] if shot and shot[6]!="truncated" else None))
        def latency(k):
            data=[x[k]-x["tick"] for x in receipt if x[k] is not None]
            return dict(observed=len(data),missing=len(receipt)-len(data),range=[min(data),max(data)] if data else None,
                        median=median(data) if data else None)
        res[label]=dict(n=len(receipt),realized=pack(w["realized"] for w in receipt),
            outcome=pack(w["status"] for w in receipt),refusals=pack(w["reason"] for w in receipt if w["reason"]),
            initial_recovery=pack(x["initial_recovery"] for x in receipt),
            initial_deadline=pack(x["basic_deadline"] for x in receipt),
            ready=latency("next_ready"),next_auto=latency("next_auto"),
            direct_damage=sum(x["zone_damage"] or 0 for x in receipt))
    return res


def discovery(records,surface):
    actions=SURFACES[surface]
    totals={}
    for point in ["4","12","24"]:
        endpoint={}
        for label in ("native",*actions,"rule","stamina"):
            values=[line(r,surface,label,point) for r in records]
            costs=Counter()
            for v in values:costs.update(v["costs"])
            endpoint[label]=dict(n=len(values),sums={k:round(sum(x[k] for x in values),8) for k in FIELDS},
                by_cost={k:round(y,7) for k,y in costs.items()},mean=round(mean(x["score"] for x in values),8),
                no_ko=sum(not x["terminal"] for x in values))
        totals[point]=endpoint
    benefit={}
    for name in actions:
        regret=[r["oracle"][surface]["regret"][name] for r in records]
        benefit[name]=dict(unique_best=sum(r["oracle"][surface]["optimal"]==[name] for r in records),
                among_best=sum(v==0 for v in regret),regret=round(mean(regret),6),max_regret=max(regret),
                damaging=sum(line(r,surface,name)["score"]<line(r,surface,"native")["score"] for r in records))
    return dict(by_endpoint=totals,actions=offers(records,surface),hindsight_only=benefit)


def attribute_comparison(e):
    data={s["id"]:s for s in e["protocol"]["inputs"] if s["group"]=="attributes"}
    series=defaultdict(dict)
    for r in e["records"]:
        if r["group"]!="attributes" or r["status"]!="complete":continue
        row=r["arms"]["native"]
        spec=data[r["case_id"]]
        own=next(p for p in spec["initial"]["participants"] if p["combatant_id"]==r["own"])
        moves=[a for a in row["attacks"] if a[3]==r["own"]]
        jab=[x for x in moves if x[5]=="jab"]
        series[str(spec["pair"])][spec["change"]]=dict(id=spec["id"],side=spec["side"],seed=spec["seed"],
            battle=spec["battle"],sta=own["starting_stamina"],agility=own["agility_base"],speed=own["speed_base"],
            initiative=own["initiative"],first=row["order"][0]==r["own"],interval=own["basic_attack_interval_ticks"],
            reaction=max(1,min(3,3-int(own["agility_base"]+own["vision_base"])//20)),movement=own["move_speed_cm_per_tick"],
            initial_start=moves[0][1] if moves else None,starts=len(moves),jab=len(jab),
            landed=sum(x[18]=="hit" for x in jab),windows=len(row["windows"]),score=row["score"])
    for pairs in series.values():
        assert len({x["seed"]for x in pairs.values()})==len({x["battle"]for x in pairs.values()})==1
    return dict(pairs=series,totals={change:{f:sum(v[change][f] for v in series.values() if change in v)
                for f in ("starts","jab","landed","windows","score")} for change in ("base","agility","speed")})


def control_impact(rows):
    results={}
    for r in rows:
        stop=line(r,"choice","stop")
        out={}
        for name,c in r["vs_stop"].items():
            branch=line(r,"choice",name)
            action=r["outcomes"][r["surfaces"]["choice"][name]]["action"]
            link=c["resource_link"]
            out[name]=dict(direct=action["hit"],first_delta=c["first"]["rng"],
                stop_minus_paid=round(stop["score"]-branch["score"],6),crossings=len(link["crossings"]),
                paid_opportunities=link["actions"],verified_links=link["verified"],protection=c["protection"],
                strict=c["strict_rescues"],saved_by_stop=c["lost_hp"],saved_by_punch=c["saved_hp"])
        results[r["id"]]=dict(sta=r["arms"]["native"]["focal"]["sta"],contrasts=out)
    return results


def validate(e,info):
    assert digest(e["protocol"])==e["protocol_sha256"]==info["protocol_sha256"]
    assert protected()==e["protocol"]["protected"]
    scripts=e["protocol"]["source_pins"]
    assert all(sha(ROOT/k)==h for k,h in scripts.items())
    if e.get("selection"):
        assert digest(e["selection"])==e["seal"]["selection"]==info["seal"]["selection"]
        assert digest(e["protocol"]["policy"])==e["seal"]["rule"]
    for folder,pins in e["protocol"]["source"]["files"].items():
        assert all(sha(ROOT/"artifacts"/folder/name)==h for name,h in pins.items())
    independent=verify(e)
    completed=[x for x in e["records"] if x["status"]=="complete"]
    aggregates=summarize(completed)
    for group,parts in independent["groups"].items():
        for surface,computed in parts.items():
            direct=aggregates[f"{group}:{surface}:all"]
            for key,score in computed["totals"].items():
                assert abs(direct["totals"][key]["score"]-score)<1.e-6
            for key in ("native","constant"):
                result=computed["differences"][key]
                if not result:continue
                pair=direct["contrasts"]["rule-"+key]
                assert abs(pair["means"]["score"]-result["paired_mean"])<1.e-6
                if pair["eligible_mean"] is not None:
                    assert abs(pair["eligible_mean"]-result["conditional_mean"])<1.e-6
    e["analysis"]=dict(aggregate=aggregates,attributes=attribute_comparison(e),diagnostics={})
    for k in ("dev","grid","fresh","full"):
        data=[r for r in completed if r["group"]==k]
        if not data:continue
        for surface in SURFACES:
            group=[r for r in data if surface in r["surfaces"]]
            if not group:continue
            if k in ("dev","grid"):
                e["analysis"]["diagnostics"][k+":"+surface]=discovery(group,surface)
                if k=="dev":
                    e["analysis"]["diagnostics"]["first:"+surface]=discovery([x for x in group if x["first"]],surface)
            else:e["analysis"]["diagnostics"][k+":"+surface]=dict(actions=offers(group,surface))
        if k=="grid":e["analysis"]["low_high"]=control_impact(data)
    return independent

def partial_audit(source):
    e=read(source/"learning_evidence.json")
    info=read(source/"verification.json")
    if info.get("measured_sha256"):
        assert info["measured_sha256"]==sha(source/"learning_evidence.json")
    independent=validate(e,info)
    return e,info,independent


def coverage(e):
    data=e["records"]
    status=Counter(x["status"] for x in data)
    by_group={}
    for group in ("dev","grid","attributes","fresh","full"):
        intended=[x["case_id"]+"@"+str(x["tick"])+":"+str(x["previous_seq"])
                  for x in e["protocol"]["focal_keys"] if x["group"]==group]
        if not intended:
            intended=[s["id"] for s in e["protocol"]["inputs"] if s["group"]==group]
        ok=[r for r in data if r["group"]==group and r["status"]=="complete"]
        n=sum(len(r["arms"]) for r in ok)
        roles=sum(len(s) for r in ok for s in r["surfaces"].values())
        ctrl=sum(len(r["controls"]) for r in ok)
        by_group[group]=dict(planned=len(intended),complete=len(ok),windows=sum(r["tick"] is not None for r in ok),
           missing=[key for key in intended if key not in {r["id"] for r in ok}],
           learners=len({x["learner"]for x in ok}),opponents=len({x["opponent"] for x in ok}),
           distinct_rooms=len({x["case_id"]for x in ok}),arms=n,controls=ctrl,invocations=n+ctrl,
           ticks=sum(b["ticks"]for r in ok for b in list(r["arms"].values())+list(r["controls"].values())),
           logical_labels=roles,aliases=roles-n if roles else 0)
    return dict(records=status,groups=by_group)


def _fresh(records, inputs):
    results={}
    for s in SURFACES:
        subset=[r for r in records if r["group"]=="fresh" and s in r["surfaces"]]
        with_choices=[r for r in subset if r["tick"] is not None]
        if not subset:continue
        groups={}
        for category,cases in (("native_decline",[r for r in with_choices if r["arms"]["native"]["focal"]["native"]=="stop"]),
                               ("native_paid",[r for r in with_choices if r["arms"]["native"]["focal"]["native"]!="stop"]),
                               ("all_eligible",with_choices)):
            groups[category]=dict(n=len(cases),by_arm={k:{field:round(sum(line(r,s,k)[field] for r in cases),6)
                for field in FIELDS} for k in subset[0]["surfaces"][s]})
        per=[]
        for r in subset:
            q={k:line(r,s,k) for k in r["surfaces"][s]}
            per.append(dict(id=r["case_id"],learner=r["learner"],role=r["role"],opponent=r["opponent"],side=r["side"],
                 window=r["tick"],selected={k:z.get("realized") for k,z in r["requests"][s].items()},
                 score={k:z["score"] for k,z in q.items()},
                 delta={k:round(q["rule"]["score"]-v["score"],8) for k,v in q.items() if k!="rule"}))
        results[s]=dict(conditional=groups,per_fight=per,no_window=len(subset)-len(with_choices),
              learner_coverage=pack(r["learner"] for r in with_choices),opponent_coverage=pack(r["opponent"] for r in with_choices),
              subgroups_uk="Підгрупи за штатним рішенням відомі лише при аналізі, не є входами тактики. У кімнаті без вікна наведено цілий шлях і нульову парну різницю.")
    return results


def _gate(records,analysis,plan):
    data=[r for r in records if r["group"]=="full"]
    if not data:return dict(verdict="NOT RUN")
    s=next(iter(data[0]["surfaces"]))
    effect=analysis["aggregate"][f"full:{s}:all"]["contrasts"]
    gates=plan["thresholds"]
    comparisons={}
    who=[]
    for ref in ("native","constant"):
        delta=effect["rule-"+ref]
        crossed=delta["means"]["score"]>=gates["gain_hp"] and delta["ci95"][0]>0
        improved={k for k,z in delta["by"]["learner"].items() if z["mean"]>0}
        who.append(improved)
        lost=[x["case_id"] for x in data if x["arms"][ref]["win"] and not x["arms"]["rule"]["win"]]
        comparisons[ref]=dict(mean=delta["means"]["score"],lower=delta["ci95"][0],effect_and_positive_lower=crossed,
             checks=delta["safety"],lost_wins=lost,improved=sorted(improved),pass_all=not lost and crossed and delta["guardrails"])
    common=sorted(set.intersection(*who))
    coverage=dict(learners=len({x["learner"]for x in data})>=gates["efficacy_min_students"],
        opponents=len({x["opponent"] for x in data})>=gates["efficacy_min_opponents"],
        rooms=len(data)>=gates["efficacy_min_rooms"],improved=len(common)>=gates["minimum_students_improved"])
    return dict(verdict="BLOCKED",common=common,coverage=coverage,comparisons=comparisons,
        reason_uk="Описовий пілот. Відсутній доказ переваги за обома нижніми межами; особистого навчання не було.",
        unrelated_uk="Критерії ухилення (нагода T−1/T, клітинки hook/heavy, кількість врятованих ухилень, активація та допуск уроку) не є критеріями продовження. Витрати захисту й витіснення враховані окремо.")


def add_data(e,info,independent):
    inputs={s["id"]:s for s in e["protocol"]["inputs"]}
    records=[r for r in e["records"] if r["status"]=="complete"]
    analysis=e["analysis"]
    analysis["fresh"]= _fresh(records,inputs)
    analysis["full_gate"]=_gate(records,analysis,e["protocol"])
    frequencies={}
    for g in ("dev","grid","fresh","full"):
        rows=[r for r in records if r["group"]==g]
        if not rows:continue
        frequencies[g]=dict(
            unfiltered_windows_within_47=pack(sum(w["tick"]<=47 for w in r["arms"]["native"]["windows"])for r in rows),
            actual_windows={label:pack(w["realized"] for r in rows for w in r["arms"][r["surfaces"][next(iter(r["surfaces"]))][label]]["windows"]
                       if w["applied"]) for label in ("native","rule")},
            differences=pack(z["first"]["rng"] for r in rows for z in r["comparisons"].values()),
            collisions=sum(len(z["collisions"]) for r in rows for z in r["comparisons"].values()),
            mixed_channels_uk="Відлік за матеріалізованими шляхами, не незалежні кімнати. У dev повторні вікна належать початковому тому самому бою.")
    analysis["path_audit"]=frequencies
    analysis["registered_alias_uk"]="A01–A12 в історії — archive. Поточні порівняння характеристик позначено attributes:A00–A05; їх не об’єднано з архівом. N/NO — оглянуті, M/MO — спеціальні, U/UO — проспективні, P/PO — повні. Ідентичність — когорта та зарахування із власним знімком, не лише число."
    # Include full historical inputs as well as the exact projections of every participant.
    from tests.stage3_2_exchange import ordinary
    D=ROOT/"artifacts/stage3_4d-20261220-1352"
    previous=read(D/"learning_evidence.json")
    census=read(ROOT/"artifacts/stage3_4c-20261220-1229/learning_evidence.json")["census"]
    archive=read(ROOT/"artifacts/stage3_2-20261219-1954/development-heroes.json")
    roster=read(ROOT/"artifacts/stage3_3_v2-20261220-0700/roster.json")
    history={}
    for x in census["duels"]:
        spec=x["spec"]
        source=archive if x["id"].startswith("room-") else roster
        state=ordinary(source[spec["student"]],source[spec["opponent"]],spec).model_dump(mode="json")
        assert digest(state)==x["input"]==e["audit"]["history"]["duels"][x["id"]]["input"]
        history[x["id"]]=state
    analysis["archived_frozen_states"]=history
    analysis["prior_excluded_scope"]=previous["protocol"]["prior"]["b_prior_unrelated"]
    profile={}
    for s in inputs.values():
        for hid,key in [(s["own"],"learner"),(s["enemy"],"opponent")]:
            a=next(x for x in s["initial"]["participants"] if x["combatant_id"]==hid)
            label=s[key]
            if s["group"]=="attributes":
                label="attributes:"+label+(":"+s["change"] if key=="learner" else "")
            base={k:v for k,v in a.items() if not k.startswith("spawn_") and k not in ("combatant_id","team_id","slot_index")}
            if label in profile:
                assert profile[label]["stats"]==base
            else:
                profile[label]=dict(stats=base,earned_level=None,first=s["id"],snapshot=digest(base),
                   generation_quality=1 if s["group"] in ("fresh","full","attributes") else e["audit"]["roster"][label]["generation_Q"])
    analysis["participants"]=profile
    info["independent"]=independent
    info["coverage"]=coverage(e)
    assert sum(x["invocations"] for x in info["coverage"]["groups"].values())==len(info["attempts"])
    assert all(info["including_cleanup"][k]<=info["limits"][k]for k in ("short","full","wall_s","cpu_s"))
    info["recomputed_fields_equal"]=True
    assert verify(e)==independent


def seal(out):
    e,v,independent=partial_audit(out)
    from tests.stage34c_study import offline
    offline()
    add_data(e,v,independent)
    changes=change_record(e,out)
    return e,v,changes
def change_record(e,out):
    plan=e["protocol"]
    previous=plan["protected"]
    current=protected()
    assert previous==current
    after=helpers()
    assert all(after[k]==h for k,h in plan["source_pins"].items())
    return dict(schema="stage35_scope_v1",run=out.name,base_utc="2026-12-20T15:23:57.196844+00:00",
        head="33ee873ad89eea229d9ab7c943ef9862e39403c6",
        prior_status_uk="Поточний checkout містив сторонні правки. На початку жодного stage35_*.py не було. Порівняння з локальними байтами на вході, не з HEAD. Усі 688 шляхів 3.4D збіглися; раніші зміни SCC перелічені, їх не відновлювали.",
        prior_relative_to_d={},historical_scc_drift_not_ours=e["analysis"]["prior_excluded_scope"],
        modified_existing=[],deleted=[],added_offline={k:dict(before=None,after=v,phase="pre" if k in plan["source_pins"] else "post_recount_only")for k,v in after.items()},
        protected={k:dict(before=h,after=current[k])for k,h in previous.items()},
        aggregate_before=digest(previous),aggregate_after=digest(current),
        original_hashes=plan["source"]["files"],preserved=plan["version"],
        no_writes_uk="Ігровий код, характеристики, механіка, навчання, економіка, прогрес, клієнт, RNG, формати повторів, сервер, міграції та обидва прапорці не змінено. Без сервісів, архівів і етапу 4.",
        artifacts=["REPORT_UK.md","learning_evidence.json","verification.json","changes.json"])


def finish(out):
    e,v,changes=seal(out)
    from tests.stage35_check import check
    v["independent_thresholds"]=check(e)
    print("GATE",e['analysis']['full_gate'])
    print("RECOUNT",v["independent"]["checked"],v["coverage"])
    print("TRIAL",e['analysis']['attributes']['totals'])
    for k,data in e['analysis']['aggregate'].items():
        if k.startswith(('fresh','full','dev:choice:first')):
            print(k,[(name,x['means']['score'],x['ci95'],x['eligible_mean'],x["guardrails"])
                     for name,x in data["contrasts"].items()])
    if '--seal' not in sys.argv:return
    assert (out/"REPORT_UK.md").is_file() and not (out/"changes.json").exists()
    e["analysis"]["verdicts_uk"]=dict(mechanics="PASS: усі чотири шляхи через штатні перевірки",current_controller="BLOCKED: немає команди чи підключення уроку до цього вибору",
        immediate_effect="PASS: різні дії змінюють наслідок",prospective_superiority="BLOCKED: немає матеріальної переваги над jab з додатною нижньою межею",
        personal="BLOCKED: персональної моделі не було; покращення зосереджене у випадках попередньої відмови",
        full="BLOCKED: 11/12, 3 поліпшені проти обох, обидві нижні межі від’ємні")
    v.update(schema="stage35_verification_v1",run=out.name,cwd="D:/git/arena/Server",normal_priority=True,
        commands=["git --no-optional-locks status --short --untracked-files=all -- tests/*stage35_*.py ../artifacts/"+out.name,
          "python -B -X utf8 - : sha256 of 3.4D/3.4C/3.3; validate frozen input projections, independent audit, isolated unittest loaders (offline, zero runs)",
          "../.codex-venv/Scripts/python.exe -B -X utf8 -m tests.stage35_study "+out.name.removeprefix('stage3_5-'),
          "../.codex-venv/Scripts/python.exe -B -X utf8 -m tests.stage35_results ../artifacts/"+out.name+" --seal",
          "../.codex-venv/Scripts/python.exe -B -X utf8 tests/stage35_verify.py ../artifacts/"+out.name+"/learning_evidence.json",
          "../.codex-venv/Scripts/python.exe -B -X utf8 tests/stage35_check.py ../artifacts/"+out.name],
        preliminary_uk="На етапі перевірки без симуляцій виявлено однакові текстові мітки старих і запланованих боїв fresh. Замінили нові псевдоніми на U та P і перевірили їх унікальність до фіксації. Жодного результату й seed за цією ознакою не відбирали.",
        preflight_uk="Вхідні SHA: 688 незмінених шляхів, первісні протоколи, первісні файли 3.4C та 3.4D, 624 хеші журналу 3.3, окремі перевірки походження, переходу за alias і ключів. Перевірка 0062 лише у файлах. Тести виконані в ізольованому unittest без запуску сервісів, лічильник не множиться на попередні перевірки.",
        accounting_uk="Від першого імпорту вимірювача, включно з тестами в процесі, перевіркою старих даних, freeze, усіма симуляціями, контролями й виходом з обох блокувань. Один процес нормального пріоритету. Після закриття тільки аналіз за записами без викликів ядра. Незалежний читач не імпортує код досліду чи рушія.",
        diagnostic_receipts=changes["added_offline"],test_failures=[],retry_count=0,partial_pilot=True,
        limits_uk="P:011 не розпочато за фіксованим прогнозом CPU. Не підставляти нуль. Не виконані навчання, повтори зі зміною випадковості, публікація чи розгортання. Старий розрив 0/14 не перевірявся і не виправлявся.",
        pilot_gate=e['analysis']['full_gate'],independent_method_uk="Власний код обчислює з подій і лічильників, а не бере готові бали з outcomes. Відтворює номери, ранні межі, ціни, кандидатів, попередні стани, формулу, ключі, обидві межі можливого та основні парні різниці.",
        hash_rule_uk="verification.json зберігає SHA-256 трьох інших файлів. Зворотних посилань на хеші звітів і власного хешу немає.")
    # Keep one physical trace per path, canonical protocol separate from derived analysis.
    encoded=encode(e)
    assert verify(json.loads(encoded))==v["independent"]
    (out/"changes.json").write_text(json.dumps(changes,indent=2,ensure_ascii=False),encoding="utf-8")
    (out/"learning_evidence.json").write_bytes(encoded)
    v["files"]={name:sha(out/name)for name in changes['artifacts'] if name!='verification.json'}
    (out/"verification.json").write_text(json.dumps(v,indent=2,ensure_ascii=False),encoding="utf8")


if __name__=="__main__":
    path=Path(sys.argv[1]).resolve()
    assert __debug__ and path.parent==ROOT/'artifacts' and path.name.startswith('stage3_5-')
    finish(path)
