"""Data-only reduction. No kernel invocation, no policy construction, no campaign launcher."""
from collections import Counter, defaultdict
from statistics import mean
import json
from pathlib import Path
import sys
import hashlib

from tests.stage3_4d_verify import verify
from tests.stage34c_study import ROOT, encode, offline, now, read
from tests.stage3_4d_plan import digest, sha, sources, C, A, B


def _resolve(case,arm):
    return case["arms"][case["aliases"].get(arm,arm)]


def _at(branch, seq):
    return next((x for x in branch["attacks"] if x[0]==seq),None)


def _low_cases(row, choice):
    own, t = row["own"],choice[1]
    fired=next((x for x in row["attacks"] if x[1]==t and x[3]==own and x[15]!="counter"),None)
    proposals=[q for q in row["proposals"] if q[0]==t and q[1]==own]
    if fired:return "started"
    if choice[17]>choice[16]**2:return "out_of_range"
    if any(p[3]=="insufficient_sta" for p in proposals):return "insufficient_sta"
    if choice[11]>t:return "cadence_changed"
    return "no_start"


def contrast_details(items):
    exposures=Counter()
    clocks=Counter()
    rejection=Counter()
    attack_outcomes=Counter()
    changes=Counter()
    chain=Counter()
    resources=Counter()
    frequent=[]
    direct=[]
    people=defaultdict(Counter)
    examples=[]
    for case in items:
        a=_resolve(case,"ordinary")
        c=_resolve(case,"contact")
        b=_resolve(case,"readiness")
        own=a["own"]
        pid=str(case["learner"])
        same=people[pid]
        same["cases"]+=1
        same["readiness_minus_contact"]+=round(b["score"]-c["score"],6)
        same["offense_minus_contact"]+=b["outgoing"]-c["outgoing"]
        same["preference_difference"]+=int(c["events"]!=b["events"])
        same["dodges"]+=b["paid"]
        counts=Counter(r[0] for r in a["choices"])
        exposures["0_only"]+=sum(x[2]==0 and counts[x[0]]==1 for x in a["choices"])
        exposures["payment_early"]+=sum(x[6] and x[2]==1 for x in b["choices"])
        exposures["fallback_T"]+=sum(x[6] and x[2]==0 and
            any(y[0]==x[0] and y[2]==1 for y in b["choices"]) for x in b["choices"])
        exposures["payment_T_no_prior"]+=sum(x[6] and x[2]==0 and not
            any(y[0]==x[0] and y[2]==1 for y in b["choices"]) for x in b["choices"])
        exposures["readiness_ne_contact"]+=int(b["events"]!=c["events"])
        exposures["readiness_ne_ordinary"]+=int(b["events"]!=a["events"])
        exposures["no_ordinary_choice"]+=int(not a["choices"])
        exposures["no_ordinary_early_choice"]+=int(not any(f[2]==1 for f in a["choices"]))
        exposures["ordinary_early_cases"]+=int(any(f[2]==1 for f in a["choices"]))
        exposures["paid_lost_threat"]+=sum(x[6] and x[2]==1 and _at(b,x[0])[7]=="ATTACK_CANCELLED" for x in b["choices"])
        for x in a["frames"]:
            if x[12] in (0,1) and _at(a,x[0])[5] in ("hook","heavy") and not x[3]:
                rejection.update(x[5])
        for x in a["cadence"]:
            clocks[x[2]]+=1
            clocks["chain"]+=int(x[9])
            if x[2]=="basic":
                clocks["basic:"+str(x[4])]+=1
                clocks["cancelled_start"]+=int(_at(a,x[0])[7]=="ATTACK_CANCELLED")
        for q in a["chains"]:
            if q[1]!=own:continue
            chain["evaluations"]+=1
            if q[9]:
                assert q[5]
                chain["available"]+=1
                chain["selected"]+=int(bool(q[6]))
                chain["declined"]+=int(not q[6])
                if len(q[5])>=2:
                    chain["multiple"]+=1
                    chain["multi:"+(q[6] or "stop")]+=1
                    frequent.append([case["id"],q[0],q[3],q[5],q[6]])
        for q in a["choices"]:
            if q[2]!=1:continue
            clocks["history_vs_previous_diff"]+=int(q[4]!=q[10])
            if q[4] is True:
                label=_low_cases(a,q)
                clocks["risk:"+label]+=1
                if label!="started":
                    examples.append([case["id"],q[0],q[1],label,q[3],q[16],q[17],q[9]])
        for f in case["focal"]["readiness"]:
            x=_at(a,f["seq"])
            y=_at(c,f["seq_contact"])
            z=_at(b,f["seq_arm"])
            same["early"]+=1
            same["closed"]+=int(f["status"]=="closed")
            same["saved"]+=int(f["strict"])
            same["hp"]+=f["saved_hp"]
            if f["status"]=="closed":
                exposures["closed"]+=1
                exposures["closure_incoming_hp"]+=x[12]
            attack_outcomes[f["status"]+":"+str(x[7])]+=1
            if f["status"]=="closed" or f["risk"] or f["strict"]:
                direct.append([case["id"],f["seq"],f["t"],f["risk"],f["status"],x[7],x[12],
                    y[7] if y else None,z[7] if z else None,f["strict"],f["own_change"],f["own_loss"]])
            if f["paid_early"] and f["checks"]["prestate"]:
                resources["early_on_equal_prefix"]+=1
                resources["strict_hp"]+=f["saved_hp"]
                resources["changed_own"]+=int(f["own_change"] in ("changed","delayed","omitted"))
                resources["lost_own_immediate_damage"]+=max(0,f["own_loss"] or 0)
                for k in ("outgoing","incoming","dodge_sta","score"):
                    resources["exchange_vs_contact:"+k]+=round(f["exchange"]["readiness"][k]-f["exchange"]["contact"][k],6)
        for tag,x in (("vs_contact",c),("vs_ordinary",a)):
            for kind,events in (("guard",("GUARD_ENTER",)),("parry",("PARRY_START","PARRY"))):
                def chosen(z):
                    return [(v[1],v[2],v[3]) for v in z["defense"] if v[3] in events]
                changes[tag+":"+kind+"_timeline"]+=int(chosen(x)!=chosen(b))
            for cost in ("guard_enter","parry"):
                def debit(z):
                    return [(v[1],v[2]) for v in z["flow"] if v[3]==cost]
                changes[tag+":"+cost+"_debits"]+=int(debit(x)!=debit(b))
            if b["events"]!=x["events"]:
                changes[tag+":different_paths"]+=1
                bt=[t for t in b["attacks"] if t[3]==own]
                xt=[t for t in x["attacks"] if t[3]==own]
                first=next((v[1] for v in b["choices"] if v[6] and v[2]==1),None)
                if first is not None:
                    def earliest_after(attacks):
                        return next((t[1] for t in attacks if t[1]>=first),None)
                    l,r=earliest_after(xt),earliest_after(bt)
                    if l is not None and (r is None or r>l):
                        changes[tag+":first_following_delayed_or_missing"]+=1
        for key in ("incoming","outgoing","dodge_sta","starts","guards","parries","ticks","stalls","displaced"):
            same["delta:"+key]+=b[key]-c[key]
    return dict(exposures=exposures,ordinary_clocks=clocks,unavailable_frames_nonexclusive=rejection,
                ordinary_outcomes=attack_outcomes,changed=changes,ordinary_chain=chain,chain_options=frequent,
                matched_early=resources,people=people,alerts=examples,closures_or_predicted=direct)


def audit(out):
    e=read(out/"learning_evidence.json")
    v=read(out/"verification.json")
    assert v["protocol_sha256"]==digest(e["protocol"])==e["protocol_sha256"]
    assert e["protocol"]["source_sha256"]==sources()
    if v.get("measured_sha256"):
        assert sha(out/"learning_evidence.json")==v["measured_sha256"]
    independent=verify(e)
    offline()
    from tests.stage3_4d_analysis import summary
    primary=summary(e)
    extra={}
    for cohort,row in primary.items():
        subset=[case for case in e["cases"] if case["cohort"]==cohort and case["status"]=="complete"]
        extra[cohort]=contrast_details(subset)
        other=independent["by_group"][cohort]
        assert row["n"]==other["completed"]
        for arm,result in row["totals"].items():
            for field in ("incoming","outgoing","dodge_sta","score","starts","guards","parries","ticks","displaced","stalls"):
                assert abs(other["arms"][arm][field]-result[field])<1e-5,(cohort,arm,field)
        assert row["primary"]["strict"]==other["direct"]["strict_rescues"]
        assert row["primary"]["saved_hp"]==other["direct"]["hp"]
        for f in ("TP","TN","FP","FN","censored"):
            assert row["confusion"][f]==other["ordinary"]["history"][f]
    return e,v,independent,primary,extra

def finalize(out):
    e,v,independent,primary,extra=audit(out)
    plan=e["protocol"]
    history=e["history"]
    measured=sha(out/"learning_evidence.json")
    v.update(independent=independent,summary_equal=True,recount_utc=now(),
        recount_command="python -B tests/stage3_4d_verify.py ../artifacts/"+out.name+"/learning_evidence.json",
        cwd="D:/git/arena/Server",environment_uk="Windows; ізольоване середовище offline(), без робочої адреси БД, без API, обидва прапорці false, -B -X utf8.",
        commands=["git --no-optional-locks status --short -- <study files>; python standard library: prior file and protocol SHA-256; inspect current implementation; check active workload",
                  "python -B -X utf8 - (15 isolated unittest methods and data-only checks; no battle)",
                  "../.codex-venv/Scripts/python.exe -B -X utf8 -m tests.stage3_4d_study "+out.name.split("-")[-2]+"-"+out.name.split("-")[-1],
                  "../.codex-venv/Scripts/python.exe -B -X utf8 -m tests.stage3_4d_results ../artifacts/"+out.name+" --seal",
                  "../.codex-venv/Scripts/python.exe -B -X utf8 tests/stage3_4d_verify.py ../artifacts/"+out.name+"/learning_evidence.json"],
        preliminary_uk="До запуску звірка процедури фіксації виявила ще дві зміни сторонніх тестів SCC відносно 3.4C. Роботу ядра не починали. Враховано окремий дрейф, перевірки бойових модулів залишено строгими. Чекали на завершення окремого навантаження SCC поза бюджетом симуляцій.",
        test_result=dict(passed=len(v["tests"]),failed=[],runs_deduplicated=True),
        budget_uk="Один PID. Усі звернення до ядра, голі контролі та відновлення враховані до входу. Жодних запитів до БД або служб. Фіксація, тести в цьому процесі, розрахунки та прибирання входять у including_cleanup. Читання архіву до досліду та повторний підрахунок з готових рядків — без ядра.",
        limits=plan["limits"],independent_checked_fields="all arm scores, damage, starts, guard/parry payments, duration, defense displacement, stalls, readiness strict HP, rescue counts, confusion; see independent for raw-record recomputation",
        counts=dict(kernel_invocations=len(v["attempts"]),aliases=sum(len(c["aliases"]) for c in e["cases"]),
            materialized=sum(len(c["arms"]) for c in e["cases"]),controls=sum(len(c["controls"])for c in e["cases"]),
            cases_complete=sum(c["status"]=="complete" for c in e["cases"]),parry_pairs=len(e["parry"])),
        measured_file_sha256=measured)
    assert len(v["attempts"])==sum(v["including_cleanup"][name] for name in ("short","full"))
    assert all(v["including_cleanup"][k]<=plan["limits"][k] for k in ("short","full","cpu_s","wall_s"))
    if not v["errors"]:
        assert v["counts"]["kernel_invocations"]==v["counts"]["materialized"]+v["counts"]["controls"]+plan["parry"]["short"]
    e.update(summary=primary,details=extra,
        observed_case_order=[x["id"] for x in e["cases"] if x["status"]=="complete"],
        skipped=[x["id"] for x in plan["cases"] if not any(z["id"]==x["id"] and z["status"]=="complete" for z in e["cases"])],
        branch_admission=v["batch"],triggers=v.get("triggers"),case_join_uk="З’єднати cases з protocol.cases за id. Анкети та всі входи в protocol. Повні знімки не розділяються між особами. Локальні seq не є глобальними ключами.",
        detail_columns=dict(closures_or_predicted="case,seq,t,risk,status,baseline_event,hp_loss,contact_event,readiness_event,strict,own_change,own_loss",
            alerts="case,seq,t,reason,sta,reach,distance_squared,previous_deadline",
            chain_options="case,tick,previous_start_seq,variants,selected_or_null",
            focal="seq = ordinary incoming; seq_contact and seq_arm relative to the compared paths. own_* values point into the corresponding attacks or are null.",
            contrast_delta="readiness minus named comparator; by_learner and pair_score_deltas are score differences in ids order. Missing full result is null. Unknowns retained separately."))
    assert verify(e)==independent
    src=plan["source_sha256"]
    new={k:h for k,h in src.items() if "stage3_4d_" in k}
    protected={k:h for k,h in src.items() if k not in new}
    after={k:sha(ROOT/k) for k in protected}
    assert protected==after
    changes=dict(schema="stage3_4d_changes_v1",run=out.name,added_offline=new,modified_existing=[],deleted=[],
        scope_uk="Тільки нова автономна діагностика, тести й чотири файли цього звіту. Не скидали локальні правки. Жодної зміни правил, моделі, часу уроку, критеріїв, економіки, клієнта чи реальних даних.",
        protected_count=len(protected),protected_before=digest(protected),protected_after=digest(after),
        listing="learning_evidence.json → protocol.source_sha256",prior_source_changes=plan["prior"]["b_prior_unrelated"],
        prior_c_helpers=plan["prior"]["c_helper_revisions"],prior_artifacts=plan["prior"]["c_files"],
        original_versions=read(C/"changes.json")["protected"]["versions"],migration="0062_dodge_lesson",
        flags={"ARENA_TRAINING_ENABLED":False,"ARENA_LEARNED_DODGE_ENABLED":False},
        outputs=["REPORT_UK.md","learning_evidence.json","verification.json","changes.json"])
    return e,v,changes


if __name__=="__main__":
    path=Path(sys.argv[1]).resolve()
    assert path.parent==ROOT/"artifacts" and path.name.startswith("stage3_4d-")
    e,v,changes=finalize(path)
    print("Independent recount:",v["counts"])
    for k,data in e["summary"].items():
        print(k,data["n"],data["confusion"],data["primary"]["strict"],data["contrasts"]["contact"]["delta"]["score"])
    if sys.argv[2:]==["--seal"]:
        assert (path/"REPORT_UK.md").is_file() and not (path/"changes.json").exists()
        (path/"learning_evidence.json").write_bytes(encode(e))
        (path/"changes.json").write_text(json.dumps(changes,indent=2,ensure_ascii=False),encoding="utf8")
        v["files"]={name:sha(path/name) for name in changes["outputs"] if name!="verification.json"}
        v["sha_rule"]="SHA256 of exact bytes. verification.json self hash uses null in its own field and compact sorted-key UTF-8 JSON."
        v["files"]["verification.json"]=None
        v["files"]["verification.json"]=digest(v)
        (path/"verification.json").write_bytes(encode(v))
