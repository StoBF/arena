"""Sealed sample and unmodified 3.7 shared policy. No kernel invocation or fitting."""
from collections import Counter
import hashlib
from itertools import product
import re

from tests.stage34c_study import ROOT, SERVER, LIMITS, now, read, entry, A, B
from tests.stage35_plan import sha, digest, LOCKS
from tests import stage37_model as model
from tests.stage38_audit import OLD, MODEL_PIN, PROTOCOL_PIN, MISSING, collect, _snapshot

BASE="093fecc137dc1db580ff1a159d8ed2fb511863bac262a54b179d4f20e1b8b90a"
ROLES=("SUPPORT","VANGUARD","STRIKER")
ARMS=("G","A","B","N")
CONTRASTS=("G-N","G-A","G-B","A-N","B-N")
LOW=68/94
HIGH=100/109
ROUNDS=16
SHORT=96


def pins():
    c=read(OLD/"changes.json")
    original={path:x["after"]for path,x in {**c["protected"],**c["added_offline"]}.items()}
    assert len(original)==725 and digest(original)==BASE
    current={path:sha(ROOT/path)for path in original}
    assert current==original,[k for k in current if current[k]!=original[k]]
    return current


def helpers():
    return {f.relative_to(ROOT).as_posix():sha(f)for f in (SERVER/"tests").glob("*stage38_*.py")}


def inside(sta,cap):
    return LOW<=sta/cap<=HIGH


def load_shared(raw):
    saved=model.loads(raw,MODEL_PIN)
    if saved is None or saved.get("bins")!=2 or saved.get("pair")!=["jab","cross"]:
        raise ValueError("not the pinned 3.7 artifact")
    assert saved["pooled"]=={"high":[112,5600],"low":[30,-4800]}
    return saved


class Shared:
    """The production-independent 3.7 prediction, not a new if/else policy."""
    def __init__(self,table,learner):
        assert model.digest(table)==MODEL_PIN
        self.table,self.learner,self.receipt=table,learner,None

    def __call__(self,view):
        if self.receipt is not None:raise AssertionError("second opportunity")
        assert set(view)=={"sta","cap"}
        sta,cap=view["sta"],view["cap"]
        cell=model.context(sta,cap,self.table["bins"])
        action=model.choose(self.table,"G",self.learner,sta,cap,self.table["pair"])
        n,total=self.table["pooled"][cell]
        assert action in self.table["pair"]
        self.receipt=dict(sha256=MODEL_PIN,cell=cell,sta=sta,cap=cap,action=action,n=n,sum_cp=total)
        return action


def candidates(screened):
    """Only slot, ordering, support and cell enter recruitment. Earliest in each slot/cell."""
    by_slot=[{} for _ in range(12)]
    for q in screened:
        if q["eligible"]:
            by_slot[q["slot"]].setdefault(q["cell"],q["id"])
    return by_slot


def select(screened):
    pools=candidates(screened)
    def score(assignment):
        lows=assignment.count("low")
        both=sum(assignment[i] is not None and assignment[i+6] is not None and
                 assignment[i]!=assignment[i+6] for i in range(6))
        return abs(lows-6),-both,tuple(s.get(label,"")for s,label in zip(pools,assignment))
    best=min(product(*(list(x) or [None]for x in pools)),key=score)
    key=score(best)
    return dict(ids=[x for x in key[2] if x],slots=list(best),low=best.count("low"),high=best.count("high"),
                paired_heroes=-key[1],complete=key[1]==-6)


def classify(spec,screen):
    assert screen["screen"] and screen["input"]==spec["input"]
    assert not set(screen).intersection({"native","selected","key_hash","index","hit_roll","score","damage","win",
                                         "winner","result","terminal","events","attacks","incoming","outgoing"})
    gate=screen["eligible"]
    cell=model.context(screen["sta"],screen["cap"],2) if gate else None
    good=bool(gate and inside(screen["sta"],screen["cap"]))
    return dict(id=spec["id"],slot=spec["slot"],round=spec["round"],eligible=good,cell=cell,screen=screen,
                selected=False,reason=screen["reason"] if not gate else None if good else "outside_training")


def rival(index,full,role):
    from tests.stage3_3_stats import roots, BASE as stats
    j=index+int(full)*37
    values=dict(stats,stamina=90+(7*j+5)%22,defense=9+(j*3+2)%4,health=96+(j*5+4)%11,
                speed=8+(7*j+4)%17,agility=9+(5*j+1)%14,vision=9+(4*j+2)%9)
    snap,meta=roots(1781000000+1000*int(full)+index,values,quality=1,role=role)
    return snap,dict(stats=values,role=role,hero_id=meta["hero_id"],Q=1,equipment=meta["equipped"])


def schedule():
    from tests.stage37_plan import actor
    from tests.stage3_4d_plan import paired
    learners=[actor(i,0)for i in range(6)]
    out=[]
    for full in (False,True):
        group,tag=("full","Q") if full else ("short","R")
        for index in range(12*ROUNDS if full else SHORT):
            i=index%6
            left=learners[i]
            if full:
                turn,slot=divmod(index,12)
                side="ab"[(i+slot//6)%2]
                j=index
                role=ROLES[(i+(0 if slot<6 else 1 if i<3 else 2))%3]
            else:
                block=index//24
                turn=index//6
                slot=None
                side="ab"[(i+turn//2)%2]
                j=block*6+(i+turn%4)%6
                role=ROLES[(j+block)%3]
            right=rival(j,full,role)
            initial=paired(left[0],right[0],(3820000 if full else 3810000)+index,side,None)
            info=entry(initial,f"{tag}:{index:03}",group,side)
            info.pop("kind")
            me,other=sorted(initial.participants,key=lambda a:a.team_id!=side)
            assert all(a.starting_stamina==a.stamina_base and not a.injuries for a in (me,other))
            assert me.hero_id==left[1]["hero_id"] and other.hero_id==right[1]["hero_id"]
            info.update(group=group,learner=f"H{i}",opponent=f"{tag}O{j:03}",role=me.primary_role,
                 opponent_role=other.primary_role,initiative=[me.initiative,other.initiative],
                 roots=[left[1],right[1]],execution_horizon=1200 if full else 96,
                 template_kind="ordinary_1v1",enroll=31,slot=slot,round=turn)
            _snapshot(info)
            out.append(info)
    short=out[:SHORT]
    assert set(Counter((s["learner"],s["side"]) for s in short).values())=={8}
    assert set(Counter((s["opponent"],s["side"]) for s in short).values())=={2}
    assert len({(s["learner"],s["opponent"]) for s in short})==SHORT
    assert len({s["opponent"] for s in out[SHORT:]})==12*ROUNDS
    for sample in short,out[SHORT:SHORT+12]:
        assert len({(s["role"],s["opponent_role"])for s in sample})==9
        for key in ("role","opponent_role"):
            assert len(set(Counter(s[key] for s in sample).values()))==1
    return out


def exclusions(specs,prior):
    # The same historical campaign sources used by 3.4D–3.6 plus all subsequent
    # learning evidence. Only identifiers are retained, never outcomes for sampling.
    art=ROOT/"artifacts"
    folders=[f for f in art.glob("stage3*") if f.is_dir() and "scc" not in f.name and not f.name.startswith("stage3_8")]
    paths={q for folder in folders for q in (folder/"learning_evidence.json",*folder.glob("*protocol*.json")) if q.is_file()}
    paths.update((A/"strike-plan.json",B/"protocol.json",art/"stage3-20261219/learning-evaluation-1/result.json"))
    paths.update((art/"stage3_1-20261219-1805/experiment-lessons").glob("*/pairs.json"))
    seeds,uuids,people=set(),set(),set()
    files={}
    for path in sorted(paths):
        data=path.read_bytes()
        files[path.relative_to(ROOT).as_posix()]=hashlib.sha256(data).hexdigest()
        seeds.update(x.decode()for x in re.findall(rb'"(?:seed|seed_fingerprint)"\s*:\s*"([0-9a-f]{16})',data))
        uuids.update(x.decode()for x in re.findall(rb'\b[0-9a-f]{8}-(?:[0-9a-f]{4}-){3}[0-9a-f]{12}\b',data))
        people.update(int(x)for x in re.findall(rb'"hero_id"\s*:\s*(\d+)',data))
        people.update(int(x)for x in re.findall(rb'-hero-(\d+)',data))
    assert len(seeds)>=5150
    assert not seeds.intersection(s["seed"]for s in specs)
    assert not uuids.intersection(s["battle"]for s in specs)
    assert not people.intersection(s["roots"][1]["hero_id"]for s in specs)
    for k in ("input","id","seed","battle"):
        assert len({s[k]for s in specs})==len(specs)
    builds={s["learner"]:s["roots"][0]for s in prior["protocol"]["inputs"]}
    assert len(builds)==6 and all(builds[s["learner"]]==s["roots"][0]for s in specs)
    def build(s):
        h=next(x for x in s["initial"]["participants"] if x["combatant_id"]==s["own"])
        return {k:x for k,x in h.items()if k not in ("combatant_id","team_id") and not k.startswith("spawn_")}
    frozen={s["learner"]:build(s) for s in prior["protocol"]["inputs"]}
    assert all(frozen[s["learner"]]==build(s)for s in specs)
    return dict(files=files,prior_seeds=len(seeds),prior_uuids=len(uuids),prior_hero_ids=len(people),
                excluded_digest=digest([sorted(seeds),sorted(uuids),sorted(people)]),
                seed_overlap=[],uuid_overlap=[],opponent_id_overlap=[],unchanged_builds={k:digest(x) for k,x in frozen.items()})


def freeze(run):
    from tests import stage38_kernel as kernel
    from tests.stage37_plan import schedule as previous_schedule
    pins()
    audit,original=collect()
    raw=original["serialized"]["final"]
    saved=load_shared(raw)
    old_specs=previous_schedule(24,8)
    assert digest(old_specs)==digest(original["protocol"]["inputs"])
    old_rows={r["id"]:r for r in original["records"] if r["group"]=="short"}
    old_e={s["id"]:s for s in old_specs if s["group"]=="short"}
    for key,info in audit["archived_E"].items():
        s,r=old_e[key],old_rows[key]
        for label in ARMS:
            name=info["paths"][label]
            if name is None:
                assert label=="B" and key in MISSING
                continue
            b=r["arms"][name]
            assert b["input"]==s["input"] and b["execution_horizon"]==96
            assert digest(b)==info["physical"][name]["trace"]
            rule={"N":"N","A":"jab","B":"cross"}.get(label,Shared(saved,s["learner"]))
            assert kernel.matches(b,rule),(key,label)
            assert kernel.same_prefix(b["focal"],r["arms"]["N"]["focal"])
    specs=schedule()
    p=dict(schema="stage38_opening_only_v1",run=run,frozen=now(),source_pins=helpers(),protected_sha256=BASE,
         rules=original["protocol"]["rules"],thresholds=original["protocol"]["thresholds"],prior_protocol=PROTOCOL_PIN,
         audit_sha256=digest(audit),model_sha256=MODEL_PIN,serialized_model=raw,columns=kernel.COLUMNS,
         pair=list(kernel.PAIR),bins=2,bootstrap_seed=38001220,locks=LOCKS,limits=LIMITS,inputs=specs,
         historical_E=list(old_e.values()),excluded=exclusions(specs,original),contrasts=list(CONTRASTS),
         support=dict(minimum=[68,94],maximum=[100,109],split=.80,
                      method="Unrounded native STA / max. Bounds inclusive and descriptive; not a new action gate. At least .8 = high."),
         arms=dict(N="Original selector.",A="Request jab.",B="Request cross.",G="Call the pinned 3.7 shared predictor on own exact STA and cap only. No personal overrides."),
         gate="First own attack of any type only, on ticks 0..31; sole 3.7 ordinary selector offer, no prior commitment even if unpaid. Preserve native pool, one-step repeat rule, resources, legality, visibility, forced/injury vetoes, real authorization, revalidation, and payment. Always relinquish control. No later override even if first matches or is unsupported.",
         control="Before screening: archived E:000 plain,bare,N,same,G,B,N; E:001 G,A. Pre-choice screens both. Match prior states/actions/ledger/events. Opposite cells selected before outcomes. Synthetic tests include observer restoration and budget.",
         order="Preflight; screen; freeze recruitment; 96 R in order; selected Q in slot order; optional 17 historical E cross replays only after prospective campaign. All G first, then A/B/N only for a different action; prove each alias on that input through the whole path. Never inspect a reward to select an action, cohort, test or alias.",
         recruitment="H0..H5 fixed builds. 96 unfiltered R vs 24 new opponents in four cyclic blocks. Q slots 0..11, H=slot%6, opposite sides, unique rival per candidate; 16 rounds. Stop at selector entry without native proposal or outcome. Charge each screen at limit 32. Keep first inside eligible per slot/cell, skip slots with both cells. Stop at first round with opposite cells per hero or after round 16. Minimize abs(low-6), maximize learners with both, then lexicographically earliest tuple of candidate IDs by slot. Unfilled slots absent, no outside replacements.",
         scoring="Short ends at 96 (through t95); event result_seq >= prechoice event count through +24 and primary +48 inclusive, or terminal. No opening = null focal absolute, paired zero only for identical paths. Full: whole duel, 1200 cap, no time-limit draw. Include lethal tick. Event damage dealt minus taken minus .02 times active dodge STA. Effective HP, unresolved starts and duration separate.",
         estimation="Report all and supported short; full deliberately conditional. G-N, G-A, G-B, A-N, B-N per room. Two-way independent participant bootstrap 2500 draws with replacement, product weights, omit empty, nearest percentile indices. Leave out each learner and opponent. Standardization only over observed supported short bin mass with unknown strata explicit.",
         gates="Terminal outcomes and score. Against each N,A,B require 12 rooms, 6+6 participants, >=4 improving learners, mean >=1, lower 95% >0, no lost wins. Offense >=-1; extra active dodge STA <=12; mean paired relative engine ticks growth <=5%; no added false reactions, displaced defense or stalls. No efficacy claim for incomplete comparison.",
         budget="One normal Windows process holding both locks. Prior 3.7 cost then observed per-tick estimates +15% CPU/+20% wall; entire control set, rounds and complete rooms reserved first. Book before each invocation. 300/1380 dispatch stops, 320/1480 watchdog, 330/1500 hard. No retry; preserve failure, no substitutions. Optional E only after prospective and full reservation for all 17 plus readback.",
         exploratory_cross=MISSING)
    return p,audit,saved,old_e,old_rows
