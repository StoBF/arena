"""Read-only coverage audit, immutable roster and pre-reward protocol, no simulations."""
from collections import Counter
import itertools
from types import SimpleNamespace
from tests.stage34c_study import ROOT, SERVER, LIMITS, now, read, entry
from tests.stage35_plan import sha, digest, LOCKS
from tests import stage37_model as model

OLD=ROOT/"artifacts/stage3_6-20261220-1747"
OLD_PIN="11108cb9bb071f2f38b1df884c785f6eeb115d2b118c73410a965ffc153fa1ba"
OLD_V="e38e39085203df2f8268cd7cf9ec584ca86f8fd605b2e70f795370986176936d"
BASE="aa35bdb56a4ad113c031e1b8b5a41adc2eb856c2b77aa7a5851059852710eb67"
LEARNERS=["H"+str(i) for i in range(6)]
ROLES=("SUPPORT","VANGUARD","STRIKER")
TAGS={"practice":"T","short":"E","full":"L"}
CHOICES=[(24,8),(20,8),(16,8),(12,8),(12,6),(10,6),(8,4)]
HORIZON=dict(practice=56,short=96,full=1200)
COLUMNS_AUDIT="id seq tick variant price sta cap pool affordable after_rotation previous".split()


def sources():
    return {f.relative_to(ROOT).as_posix():sha(f)for f in (SERVER/"tests").glob("*stage37_*.py")}


def protected():
    old=read(OLD/"changes.json")
    pins={k:x["after"]for k,x in {**old["protected"],**old["added_offline"]}.items()}
    assert len(pins)==714 and digest(pins)==BASE
    actual={k:sha(ROOT/k) for k in pins}
    assert pins==actual,[k for k in pins if pins[k]!=actual[k]]
    return actual


def archive():
    assert sha(OLD/"verification.json")==OLD_V
    v=read(OLD/"verification.json")
    pin=v["verification_sha256"]
    v["verification_sha256"]=None
    assert digest(v)==pin
    assert all(sha(OLD/k)==h for k,h in v["files"].items())
    assert len(protected())==714
    old=read(OLD/"learning_evidence.json")
    assert OLD_PIN==digest(old["protocol"])==old["protocol_sha256"]==v["protocol_sha256"]
    specs={s["id"]:s for s in old["protocol"]["inputs"]}
    groups={}
    from app.services.combat_v2.attack_variant_runtime import _variant_pool
    from app.services.combat_v2.stamina_runtime import basic_attack_stamina_cost, can_spend_stamina
    for name in ("fresh","full"):
        rows=[r for r in old["records"] if r["group"]==name and r["status"]=="complete"]
        kinds,variants,unique,co,early=Counter(),Counter(),Counter(),Counter(),Counter()
        observed=[]
        for r in rows:
            native=r["arms"]["N"]
            spec=specs[r["id"]]
            assert digest(spec["initial"])==r["input"]==spec["input"]==native["input"]
            assert native["own"]==spec["own"]==r["own"]
            hero=next(h for h in spec["initial"]["participants"] if h["combatant_id"]==r["own"])
            charges={f[0]:f for f in native["flow"]}
            previous=None
            first=True
            for a in sorted(native["attacks"],key=lambda a:a[0]):
                if a[3]!=r["own"]:continue
                kinds[a[15]]+=1
                last,previous=previous,a[5]
                if a[15]!="ordinary":continue
                f=charges[a[21]]
                assert f[2]==r["own"] and f[1]==a[1] and abs(a[14]+f[4])<1e-7
                sta,cap=f[5],hero["stamina_base"]
                actor=SimpleNamespace(stamina=sta,snapshot=SimpleNamespace(**hero))
                pool=_variant_pool(actor)
                affordable=sorted({x for x in pool if can_spend_stamina(actor,basic_attack_stamina_cost(x))})
                # Not a second native choice. Only membership before/after the one-step
                # repeat preference is reconstructed. The observer separately checks live vetoes.
                slots=[pool[(i+1)%len(pool)] if x==last and len(set(pool))>1 else x for i,x in enumerate(pool)]
                legal=sorted(set(slots)&set(affordable))
                assert a[5] in affordable and basic_attack_stamina_cost(a[5])==a[14]
                variants[a[5]]+=1
                unique[len(affordable)]+=1
                co.update("+".join(x) for x in itertools.combinations(legal,2))
                observed.append([r["id"],a[0],a[1],a[5],a[14],sta,cap,pool,affordable,legal,last])
                if first:
                    early["by47"]+=a[1]<=47
                    if a[1]<=31 and {"jab","cross"}<=set(legal):
                        early[model.context(sta,cap,2)]+=1
                    first=False
        groups[name]=dict(fights=len(rows),kinds=dict(kinds),ordinary=dict(variants),affordable_histogram=dict(unique),
                          coavailability=dict(co),first=dict(early),receipts=observed)
    full,short=groups["full"],groups["fresh"]
    assert full["fights"]==12 and full["kinds"]["ordinary"]==311 and sum(full["kinds"].values())==369
    assert full["ordinary"]["tired_light"]==73
    assert short["fights"]==96 and short["kinds"]["ordinary"]==484 and short["first"]["by47"]==95
    valid=short["coavailability"]
    pair=["jab","cross"] if valid["cross+jab"]>=242 else sorted(valid,key=lambda k:(-valid[k],k))[0].split("+")
    bins=2 if pair==["jab","cross"] and min(short["first"].get(k,0) for k in ("low","high"))>=16 else 1
    archived=next(r for r in old["records"] if r["id"]=="S:010")
    b=archived["arms"]["N"]
    fees=Counter(q[3] for q in b["flow"] if q[2]==archived["own"])
    assert fees==dict(move_engage=75,move_search=21) and b["end_sta"]==13 and b["starts"]==0 and b["ticks"]==96
    audit=dict(prior_files=dict(v["files"],**{"verification.json":OLD_V}),prior_protocol=OLD_PIN,
             columns=COLUMNS_AUDIT,groups=groups,pair=pair,bins=bins,
             selection="3.6 N only. Prefer jab/cross if >= half of 484 ordinary starts after affordability and repeat mask, else highest co-occurrence with lexicographic ties. Two bins only if each has >=16 first S starts by t31; else one. No scores used.",
             caveat="Frequency after executable price/pool is not an invitation to intervene. The archived table is conditional on a committed ordinary start, not a reconstruction of every transient veto.",
             no_start=dict(id="S:010",input=archived["input"],events=b["events"],terminal=b["terminal"],rng=b["rng"],
                           fees=dict(fees),censored=True,cap=specs["S:010"]["cap"],end_sta=b["end_sta"]))
    return audit,old["protocol"]


def actor(index,phase):
    from tests.stage3_3_stats import roots, BASE as stats
    j=index+phase*29
    # Effective fields are produced only by the real projection, not edited after it.
    fields=dict(stats,stamina=91+(j*7+3)%20,defense=9+(j*3+1)%4,speed=9+(j*7+2)%14,
                agility=9+(j*5+2)%13,health=97+(j*4+1)%8,vision=9+(j*5+1)%9)
    snap,meta=roots(1771000000+1000*phase+index,fields,quality=1,role=ROLES[index%3])
    return snap,dict(stats=fields,role=ROLES[index%3],hero_id=meta["hero_id"],Q=1,equipment=meta["equipped"])


def schedule(practice,short):
    from tests.stage3_4d_plan import paired
    roster=[actor(i,0) for i in range(6)]
    result=[]
    for phase,(g,n) in enumerate((("practice",practice),("short",short),("full",2)),1):
        pool=[actor(i,phase) for i in range(6 if g=="full" else n)]
        for k in range(n):
            for i,left in enumerate(roster):
                j=(i+k)%n
                if g=="full":j=i if k==0 else (2,5,4,1,0,3)[i]
                # In each two-round block a learner changes side. For the larger
                # opposing rosters use a cyclic offset to distribute matchups.
                side="ab"[(i+k)%2] if g=="full" else "ab"[(i//2+k)%2]
                right=pool[j]
                ordinal=k*6+i
                state=paired(left[0],right[0],3700000+phase*10000+ordinal,side,None)
                s=entry(state,f"{TAGS[g]}:{ordinal:03}",g,side)
                s.pop("kind")
                a,b=sorted(state.participants,key=lambda h:h.team_id!=side)
                assert a.hero_id==left[1]["hero_id"] and b.hero_id==right[1]["hero_id"]
                assert a.starting_stamina==a.stamina_base and not a.injuries
                s.update(group=g,learner=LEARNERS[i],opponent=f"{TAGS[g]}O{j:02}",role=a.primary_role,
                         opponent_role=b.primary_role,initiative=[a.initiative,b.initiative],roots=[left[1],right[1]],
                         execution_horizon=HORIZON[g],template_kind="ordinary_1v1",enroll=None if g=="full" else 31 if g=="practice" else 47)
                result.append(s)
        group=[x for x in result if x["group"]==g]
        if n>=6:
            assert len(set((x["learner"],x["opponent"]) for x in group))==len(group)
        assert len({(x["role"],x["opponent_role"]) for x in group})==9
        assert set(Counter((x["learner"],x["side"]) for x in group).values())=={n//2}
        assert set(Counter((x["opponent"],x["side"]) for x in group).values())=={1 if g=="full" else 3}
    return result


def integrity(specs,prior):
    old={s["seed"][:16] for s in prior["inputs"]}
    seen={p["hero_id"] for s in prior["inputs"] for p in s["initial"]["participants"]}
    for k in ("id","battle","seed","input"):
        assert len({s[k] for s in specs})==len(specs)
        assert not {s[k] for s in specs}&{s[k] for s in prior["inputs"]}
    assert not old.intersection(s["seed"][:16] for s in specs)
    heroes={s["roots"][0]["hero_id"] for s in specs}
    others={g:{x["roots"][1]["hero_id"] for x in specs if x["group"]==g}for g in TAGS}
    assert len(heroes)==6 and sum(map(len,others.values()))==len(set.union(*others.values()))
    assert not heroes&set.union(*others.values()) and not seen&(heroes|set.union(*others.values()))
    return dict(learners=sorted(heroes),opponents={k:sorted(v)for k,v in others.items()},
                unique_seeds=len(specs),unique_battles=len(specs),prior_seed_overlap=[],prior_hero_overlap=[])


def plan(name,audit,prior,selection):
    from tests.stage37_kernel import COLUMNS
    inputs=schedule(*selection["selected"])
    splits=integrity(inputs,prior)
    pair,bins=audit["pair"],audit["bins"]
    blank=model.empty(LEARNERS,pair,bins)
    return dict(schema="stage37_ordinary_protocol_v1",run=name,frozen=now(),source_pins=sources(),protected=BASE,
        prior_protocol=OLD_PIN,rules=prior["rules"],thresholds=prior["thresholds"],inputs=inputs,splits=splits,
        pair=pair,bins=bins,coverage_sha256=digest(audit),budget_selection=selection,limits=LIMITS,locks=LOCKS,
        columns=COLUMNS,bootstrap_seed=37001220,initial=blank,initial_sha256=model.digest(blank),
        order="Fixed listed order. T A,B (one A and one B, no label from N); E N plus unique choices C,G,P; first six E also P in memory before clean reload and physical P after. L all admitted arms separately. No additions, no reroll.",
        intervention="First genuinely supported scheduled own ordinary basic (T <=31, E <=47; L all on own path). Keep native all vetoes, unsupported states, target, tick, charge, reaction, later chain. Require ordered pool, anti-repeat reachable, both payable; no injury uncertainty. No substitution on chains, punish, counters, forced/exhaustion or a missing option.",
        update="Only first complete T pair: A-B in integer hundredths (one independent room). Table state n and sum per cell; add 1 and signed reward exactly once per room to pooled and owner's row. Empty/native, midway floor(n/2), final. Context only current self STA/cap >=0.80 high else low (or all for bins=1). C sign pooled totals; G=sum/n; P=(own sum + 8*G)/(own n+8) if personal n>=8 else G. Need 8 pooled. Positive A, negative B, exactly zero or invalid/illegal/version/identity failure native. Earliest strongest absolute training sample removed per effective cell for sensitivity only.",
        persistence="UTF-8 strict sorted compact canonical JSON stage37_ordinary_v1, SHA-256 pin, separate process. Frozen across E and L. Hero ID selects owner only. Do not edit approved profiles or initial snapshots.",
        scoring="From pre-choice event count inclusive to t+24 (T,E) and primary t+48 (E); through true elimination including lethal tick. No future starts or incomplete misses. Score outgoing - incoming raw - .02*active dodge STA. HP clipped separately. Short no-window absolute null, paired zero only on identical paths. No imputed failures. Full whole path.",
        pilot="All E required; learned X changes N and beats N AND C on mean at both horizons, >=3 same learners positive vs both at +48, safe vs both at both. N,G,P if P qualifies and disagrees with G with positive P-G at +48; else N,C,G if G qualifies; otherwise no pilot. Never splice whole policies.",
        statistics="Paired mean all rooms; also eligible and changed separately. 2500 independent two-way learner/opponent bootstrap draws, sorted IDs, product weights, omit empty, nearest index 2.5/97.5 percentiles. Omit each learner and opponent separately. Minimum 12 rooms, 6+6 people, 4 improved, +1 and positive lower limit against relevant baselines, all safety checks. Missing controls block efficacy.",
        safety="No lost wins, offense >=-1, extra active-dodge STA <=12, mean relative duration growth <=5%, no extra displacement, false reactions or stalls. Capped records are not wins.",
        stopping="Normal priority serial processes for train then clean reload; both exclusive mutexes. Charge every attempt before dispatch. Soft 300 CPU/1380 elapsed incl cleanup reserve, watchdog 320/1480. Static schedule from pre-reward timing. Reserve complete groups; no retry or favorable restart. Keep incomplete evidence; mismatch stops. Full pilot only with all rooms reserved.")
