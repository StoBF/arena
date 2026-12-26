"""Fixed, prior-exposed scenario sampling. Never rank with a historical reward or roll."""
from collections import Counter
import hashlib
from itertools import combinations

from tests.stage34c_study import ROOT, SERVER, LIMITS, now, read
from tests.stage35_plan import sha, digest, LOCKS
from tests.stage310_audit import collect, PROTOCOL_PIN

OUT=ROOT/"artifacts/stage3_10-20261220-2117"
E,V,C=[OUT/f for f in ("learning_evidence.json","verification.json","changes.json")]
BASE="d63014f963a66c869763c2f156b8f63f931274662b9079e1584375aba3f0a369"
INITIAL="f9c5ef4b18962aa9518bae78d7164a6eb24ff0c16f2faca2baacb1561977cdcb"
SPLITS=("discovery","confirmation")
KEY="ARENA|3.10|exact|v1"
SEED=31001220
STATES=18
HALF=5
COMPARISONS=("state-jab","state-cross","state-global","global-jab","global-cross","cross-jab")


def pins():
    assert sha(C)==INITIAL
    baseline=read(C)["initial"]["protected"]
    assert len(baseline)==747 and digest(baseline)==BASE
    actual={k:sha(ROOT/k) for k in baseline}
    assert actual==baseline,[k for k in actual if baseline[k]!=actual[k]]
    return actual


def sources():
    return {f.relative_to(ROOT).as_posix():sha(f)for f in (SERVER/"tests").glob("*stage310_*.py")}


def derive(*parts):
    return hashlib.sha256("|".join((KEY,*map(str,parts))).encode("ascii")).hexdigest()


def ballot(eligible,specs):
    # No access to intervention outcomes. First feasible tuple in published order.
    order=[]
    for sid in eligible:
        s=specs[sid]
        order.append(dict(id=sid,rank=derive("rank",sid),learner=s["learner"],opponent=s["opponent"],
             role=s["opponent_role"],side=s["side"],band=s["band"][0]))
    assert len(order)==len({r["id"]for r in order})==62
    order.sort(key=lambda r:r["rank"])
    people=sorted({r["learner"] for r in order})
    assert people==[f"H{i}" for i in range(6)]
    options=[]
    for i,person in enumerate(people):
        group=[q for q in order if q["learner"]==person]
        choices=[triple for triple in combinations(group,3)
                 if sum(s["band"]==24 for s in triple)==2-i%2
                 and sum(s["side"]=="a" for s in triple)==1+i%2]
        options.append(choices)

    def visit(i,picked):
        if i==len(options):return picked
        for triple in options[i]:
            extended=picked+triple
            if len({s["opponent"] for s in extended})!=len(extended):continue
            if max(Counter(s["role"] for s in extended).values())>6:continue
            found=visit(i+1,extended)
            if found:return found
        return None

    selected=visit(0,())
    assert selected and len(selected)==18
    ids=[s["id"] for s in selected]
    for q in order:q["selected"]=q["id"] in ids
    return order,ids


def tasks(ids):
    result=[]
    for split in SPLITS:
        for sid in ids:
            for index in range(HALF):
                result.append(dict(id=f"{sid}:{split[0]}{index}",state=sid,split=split,index=index,
                    label=derive("future",sid,split,index)[:16]))
    return result


def freeze():
    from tests.stage39_plan import schedule as public_schedule
    from tests.stage310_kernel import COLUMNS,RANDOM_COLUMNS
    pins()
    audit,original=collect()
    specs=public_schedule()
    assert digest(specs)==digest(original["protocol"]["inputs"])
    source={s["id"]:s for s in specs}
    archived={r["id"]:r for r in original["records"] if r["id"] in audit["eligible"]}
    order,ids=ballot(audit["eligible"],source)
    inputs=[]
    for sid in ids:
        s=source[sid]
        q=audit["pairs"][sid]
        assert s["own"]==q["own"] and s["enemy"]==q["target"]
        inputs.append(dict(s,group="short",tick=q["tick"],execution_horizon=q["tick"]+49,
                       archive_limit=s["execution_horizon"],prefix=q["prefix"],state_digest=q["state"]))
    jobs=tasks(ids)
    probe_ids=["K:001","K:040"]
    probes=[dict(source[sid],tick=audit["pairs"][sid]["tick"],
        labels=[derive("control",sid,j)[:16] for j in (0,1)])for sid in probe_ids]
    labels=[j["label"]for j in jobs]+[label for s in probes for label in s["labels"]]
    assert len(labels)==len(set(labels))==184 and not set(labels).intersection(s["seed"]for s in specs)
    assert all(audit["pairs"][sid]["pending"] for sid in probe_ids)
    p=dict(schema="stage310_exact_tapes_v1",run=OUT.name,frozen=now(),source_pins=sources(),protected_sha256=BASE,
         initial_sha256=INITIAL,prior_protocol=PROTOCOL_PIN,audit_sha256=digest(audit),
         rules=original["protocol"]["rules"],thresholds=original["protocol"]["thresholds"],
         method="exact",bootstrap_seed=SEED,locks=LOCKS,limits=LIMITS,columns=COLUMNS,random_columns=RANDOM_COLUMNS,
         inputs=inputs,selection=order,schedule=jobs,probes=probes,contrasts=list(COMPARISONS),
         selection_rule="Prior archive already seen, exploratory. Filter only on 3.9 known eligible paid pair membership. Sort 62 by SHA256 ASCII ARENA|3.10|exact|v1|rank|K:nnn. For H0..H5 lexicographic triples in this order; first feasible joint tuple with 18 different opponents, six per opponent role. Even hero: two early, one side a. Odd: one early, two side a. No post-choice field ranks a candidate.",
         labels="First 16 hex of SHA256 of ASCII ARENA|3.10|exact|v1|future|K:nnn|split|index where split discovery or confirmation, index 0..4, and control|K:nnn|index in place of future|... . Labels are independent of arm and results. Neither old outcomes nor tests are replicates.",
         seam="Replay from unmodified official input in original insertion order. Same 3.9 band and first authorized post-exchange opportunity. At the selector, pin every earlier address including native preview. Memoize original address on first query. After handoff use a common unedited native address suffix and the assigned seed word only for genuinely fresh addresses. Preserve original context, UUID, PRNG state, committed actions, old values, all timing and nonintervened decisions. Never align outcomes by attack number.",
         controls="Before any discovery: K:001 and K:040 pending-attack probes N, identity and same-action, X/Y labels crossed with both strikes, repeated X in reverse order, restored N; uninstrumented plain and bare RNG. For all 18 states A and B disabled and identity replicate original 144 ticks. Stop on any mismatch. Identity address tables are the anchors for both halves.",
         dispatch="First all discovery in state-major fixed order; only complete five-pair groups. Lock +24 choices and read back digest before confirmation. Run confirmation in listed order. Every pair physically replayed twice, A= jab, B= cross from identical input, through t+48 inclusive or elimination. All retries/control calls count. No rerun or substitution after a result.",
         scores="From predecision event length through +24 primary or +48 inclusive, including lethal result. Outgoing raw event damage minus incoming minus 0.02 times active-dodge STA. Direct own strike by its own start seq, actor, target and terminal; residual includes other damage, responses and dodge. Real HP clipping and unresolved starts separate. Censored never a win or draw. All signed action contrasts cross minus jab.",
         choices="In each exact situation cross if the five discovery +24 paired mean is positive; jab on zero or negative. Global identical rule applied to equal-state discovery mean. Frozen choices used at both confirmation endpoints. No in-game lookup or learning.",
         inference="Equal means across five pairs within each state, then equal states. Two-way paired cluster bootstrap of whole states: sorted learners and opponents resampled independently with replacement 2500 times from Random(31001220), product multiplicities, skip empty, nearest percentile indices. Remove each hero and each opponent. One state is not five or ten independent matchups.",
         proceed="All 18 complete with 5+5, both choices selected. At +24 confirmation, lookup minus jab, cross and global each >=1 and lower paired 95% >0, at least four improving learners vs global. All three gains positive at +48, no safety violation at either horizon. No relaxation for low power. A pass permits a separate observability test only.",
         safety="Each comparator: no lost baseline win, offense >=-1, extra active-dodge STA <=12, mean relative engine ticks growth <=5%, no extra false reactions, displaced defense or stalls. Short follow-up only; no full-duel inference.",
         budget="One normal Windows process at a time; both named locks. Charge all calls before dispatch, use observed per-tick costs plus margin, reserve complete groups before starting, retain 26 CPU and 100 wall seconds for independent checks. Soft stops 300/1380 incl reservation, hard 330/1500 and 1200 short, zero planned full. Preserve failures, stop on invalid identity or budget, never impute. No re-ranking, retry, extended sample or second experiment.")
    return p,audit,archived
