"""Bounded private strike reconstruction. Every output is offline and immutable.

The production planner does not expose a WAIT command, so the counterfactual
delay arm is NOT runnable. A/A checks measure instrumentation equivalence;
contact is a distinct defense control, never a proxy for delaying offense.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
import time

SERVER=Path(__file__).resolve().parents[1]
if __name__=="__main__":
    sys.path.insert(0,str(SERVER))
    os.environ.update(APP_ENV='testing', DATABASE_URL='postgresql+asyncpg://offline@127.0.0.1:1/disabled_test',
        JWT_SECRET_KEY=secrets.token_hex(32), REDIS_URL="", ARENA_TRAINING_ENABLED="false",
        ARENA_LEARNED_DODGE_ENABLED="false")

from tests import stage3_2_exchange as old
from tests.stage3_3_strikes import StrikeObserver, distance, ident, locks, _rng, _name
from app.services.combat_v2.dodge_policy import digest

VERSION="strike_boundary_legacy_1v1_v1"
CASES={"room-4-0":261,"room-5-1":874,"drill-4-2":49,"drill-5-2":101,"drill-5-5":294,
       "room-2-0":204,"room-0-0":401}
SOURCES=["tests/stage3_3_strikes.py","tests/stage3_3_strike_run.py","tests/stage3_2_exchange.py",
         "tests/stage3_1_trace.py"]+["app/services/combat_v2/"+name+".py" for name in (
            "simulation_kernel","guard_runtime","decision_runtime","damage_resolution",
            "chain_runtime","attack_variant_runtime","recovery_runtime","stamina_runtime",
            "observation","perception_runtime","dodge_policy","parry_runtime")]


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def original(root):
    return root.parent/"stage3_2-20261219-1954"


def fixture(heroes,spec):
    student=heroes[spec["student"]]
    return (old.ordinary(student,heroes[spec["opponent"]],spec) if spec["kind"]=="ordinary"
            else old.dodge_learning.drill_initial(student,spec["entry"]))


def freeze(d):
    previous=original(d)
    source=read(d/"protocol.json")
    archived=read(previous/"exchange-protocol.json")
    archived_h=read(previous/"development-heroes.json")
    current=read(d/"roster.json")
    assert len(current)==len(archived_h)==12
    sample=[dict(key=f"fresh-{i}-{j}",kind="ordinary",student=i,opponent=6+(i+j)%6,
                 side="ab"[j],room=3320000+2*i+j,horizon=None) for i in range(6) for j in range(2)]
    assert source["pairing"]==[dict(hero=v["student"],opponent=v["opponent"],room=v["room"],side=v["side"]) for v in sample]
    targets=[]
    specs=[s for s in archived["trials"] if s["kind"]=="ordinary" or s["key"] in CASES]
    # Historical witnesses first, then an independent consecutive unselected list.
    for cohort,heroes,items in (("archived",archived_h,specs),("fresh",current,sample)):
        for spec in items:
            initial=fixture(heroes,spec)
            targets.append(dict(cohort=cohort,spec=spec,battle=initial.battle_uuid,
                 seed=initial.seed_fingerprint,input=digest(initial.model_dump(mode="json")),
                 snapshot=initial.snapshot_checksum,actors=[dict(id=p.combatant_id,hero=p.hero_id,
                 side=p.team_id) for p in initial.participants],
                 arms=["ordinary","contact"] if spec["key"] in CASES or cohort=="fresh" else ["ordinary"]))
    assert len(targets)==27 and len({t["battle"] for t in targets})==27
    plan=dict(schema=VERSION,created_ns=time.time_ns(),parent=sha(d/"protocol.json"),
        archived_protocol=sha(previous/"exchange-protocol.json"),
        hashes={x:sha(SERVER/x) for x in SOURCES},
        rosters={"archived":sha(previous/"development-heroes.json"),"fresh":sha(d/"roster.json")},
        fixtures=targets,case_keys=CASES,
        enrollment="Indices 0..5 students, 6..11 opponents, two rooms per student. No replacement or filtering. Keep old selected controls separate.",
        policy="Observe the ready boundary, do not invent WAIT or suppress the ordinary strike. Record omission reason at every selected threat. Only the preexisting defensive contact comparator is toggled.",
        comparison="Fresh 12 paired natural rooms, identical inputs per branch. Score = dealt - received - 0.02 times active-dodge STA. Also report raw STA, wins, duration, stalls and guards. +1 HP each and positive lower 95% against both controls needed; no timing intervention => no efficacy claim.",
        horizon_ticks=120,exchange_ticks=12,
        rhythm=dict(phase="strictly historical visible completed basic attacks only",
              min_completed=3,lookahead=4,window=3,fixed=18,
              forecast="Predict the next first-visible windup by median of up to 3 last observed start intervals vs fixed +18. Evaluate once at eligible non-chain ordinary commitments, truth is a new starts-visible warning in (now,now+4]. No known pending telegraphs. No claims for censors.",
              folds="ordered within fighter and room; no mixing, no supervised fit, no in-game hooks",
              minimum_predictions=20,minimum_students=4,minimum_opponents=4),
        uncertainty="Two-way clustered bootstrap 2500 samples product weights students and opponents, seed 331220. Leave one student out.",
        safety="No attack changing, no displaced guard, no new false attempts or stalls, offense loss<=1, duration growth<=5%, win decline<=0, extra dodge STA<=12. Descriptive only.",
        budget=dict(one_kernel=True,cpu_seconds=360,wall_seconds=1500,
                max_runs=2*sum(len(t["arms"]) for t in targets),
                stop="At first integrity failure, completed fixed list, or either cap; no allowance to refit. Both reference and observer, never as independent rooms."))
    checksum=old.put(d/"strike-plan.json",plan)
    (d/"strike-plan.sha256").open("x").write(checksum+"  strike-plan.json\n")
    print("LOCK",checksum,len(targets),plan["budget"],flush=True)


class Witness(StrikeObserver):
    """Measure facts before the ordinary resolver mutates the actor or pays STA."""
    def __init__(self,kernel,run):
        super().__init__(kernel,run)
        self.signals=[]
        self.recent=[]
        self.last={}
        self.status={}
        self.trace_keys=[]

    def signal(self,**kw):
        super().signal(**kw)
        t=kw['tick']
        seq=kw['attack'].seq
        actor=kw['actor']
        self.last[ident(actor)]=(t,seq)
        self.status[seq]=(t,int(actor.attack_started_tick),locks(actor,t),actor.next_basic_attack_tick)

    def call(self,c,a,b,kind,kw):
        offset=len(self.rows)
        t=c.current_tick
        cid=ident(a)
        seen=self.last.get(cid)
        seq=seen[1] if seen and seen[0]==t else None
        signal=self.by_seq.get(seq)
        if signal and signal["terminal_seq"] is not None:signal=None
        if signal and signal["seen"] is None:signal=None
        visibility=ident(b) in c.perception_runtime.seen_this_tick(a,t)
        knowledge=dict(threat=signal['seq'] if signal else None,
            actionable=bool(signal and visibility and signal["earliest"]<=t<=signal["due"]),
            free_before=locks(a,t) is None,
            order=a.snapshot.order_stance,
            in_range=self.kernel._distance_cm(a,b)<=old_reach(a),
            clear=self.kernel._basic_attack_line_clear(c,a,b))
        if signal:
            knowledge.update(due=signal["due"],seen=signal["seen"],reaction=signal["delay"],
                       threat_guard=signal['frames'][-1][15],first_legal_defense=signal['defense_open'])
        result=super().call(c,a,b,kind,kw)
        if len(self.rows)>offset:
            row=self.rows[-1]
            row["pre"]=knowledge
        return result


def old_reach(a):
    from app.services.combat_v2.effect_runtime import current_basic_attack_range_cm
    return current_basic_attack_range_cm(a)


def simulate(initial,spec,mode,name,trace):
    student=next(p for p in initial.participants if p.team_id==spec.get("side","a"))
    kernel=old.CombatV2SimulationKernel(**({"max_ticks":spec["horizon"]} if spec["horizon"] else {}))
    defense=old.ExchangeTrace(kernel,name,student.hero_id,mode) if trace or mode=="contact" else None
    if trace:
        witness=Witness(kernel,name)
    else:
        rng={}
        tick=kernel._process_tick
        def see(context):
            if not rng:rng["initial"]=_rng(context)
            tick(context)
            rng['context']=context
        kernel._process_tick=see
    start=time.perf_counter();cpu=time.process_time()
    sim=kernel.run_battle(initial)
    events=[e.model_dump(mode="json") for e in sim.events]
    proof=dict(events=digest(events),terminal=digest(sim.final_combatant_states),
              count=len(events),ticks=sim.total_ticks,end=sim.end_reason,win=sim.winner_team)
    details={}
    if trace:
        data=witness.export(sim)
        compact=old.compact(sim,defense,initial,spec["horizon"])
        proof["rng"]=data["rng"]
        details=dict(trace=data,baseline_decisions=compact["decisions"],
                    hero=student.hero_id,student=student.combatant_id,
                    input_sha256=digest(initial.model_dump(mode="json")))
        for row in data["attacks"]:
            # Exact event prefix as of entry to the attack resolver (before
            # exit of retreat, facing adjustment, variant update and charge).
            if row["pre"].get("threat") is not None:
                row["pre_prefix"]=digest(events[:row["observed_events"]])
    else:
        rng["terminal"]=_rng(rng.pop('context'))
        proof["rng"]=rng
    return dict(proof=proof,seconds=time.perf_counter()-start,cpu=time.process_time()-cpu,**details)


def archival_match(d,spec,arm,actual):
    raw=original(d)/'exchange-raw'
    def ref(name):
        p=raw/(spec["key"]+'-'+name+'.json')
        row=read(p)
        return ref(row["alias"]) if "alias" in row else row
    saved=ref(arm)
    assert saved["input"]==actual["input_sha256"]
    assert saved["decisions"]==actual["baseline_decisions"]
    oldtot=saved["totals"]
    for field,former in (("events","public_digest"),("terminal","terminal_digest"),
                         ("count","event_count"),("rng","rng"),("ticks","tick_count")):
        assert actual["proof"][field]==oldtot[former],(spec['key'],field)
    return dict(source=spec["key"]+'-'+arm,applied_sha=digest(saved),
        full_prefix_and_decision_vector_equal=True,pre_defense_hashes_verified=len(saved["decisions"]),
        original_did_not_export_pre_offense_hash=True)

def execute(d):
    plan=read(d/'strike-plan.json')
    assert digest(plan)==(d/'strike-plan.sha256').read_text().split()[0]
    assert all(sha(SERVER/k)==h for k,h in plan["hashes"].items())
    assert sha(d/'protocol.json')==plan["parent"]
    cohorts={"archived":original(d)/"development-heroes.json","fresh":d/"roster.json"}
    for k,path in cohorts.items():assert sha(path)==plan["rosters"][k]
    cap=plan["budget"];out=d/'strike-raw';out.mkdir(exist_ok=True)
    stats=dict(begin_ns=time.time_ns(),cpu_s=0,wall_s=0,simulations=0,rows=[])
    start=time.perf_counter();cpu=time.process_time()
    def before():
        if (time.process_time()-cpu>=cap["cpu_seconds"] or time.perf_counter()-start>=cap["wall_seconds"]
                or stats["simulations"]>=cap["max_runs"]):
            raise TimeoutError("strike protocol budget exhausted")
        stats["simulations"]+=1
    try:
        # Run main history and natural unaltered trajectories ahead of extra
        # comparator cases, without looking at outcomes to choose any run.
        for mode in ('ordinary','contact'):
            for case in plan["fixtures"]:
                if mode not in case["arms"]:continue
                spec=case["spec"];key=spec["key"]
                dest=out/(key+'-'+mode+'.json')
                if dest.exists():raise FileExistsError(dest)
                initial=fixture(read(cohorts[case["cohort"]]),spec)
                assert digest(initial.model_dump(mode="json"))==case["input"]
                label=key+":"+mode
                before();a=simulate(initial,spec,mode,label,True)
                if case['cohort']=='archived':a['original']=archival_match(d,spec,mode,a)
                before();b=simulate(initial,spec,mode,label,False)
                assert a["proof"]==b["proof"],(key,mode)
                a["control"]=b
                h=old.put(dest,a)
                stats["rows"].append([key,mode,h])
                print(label,a["proof"]["count"],stats["simulations"],
                      round(time.process_time()-cpu,2),round(time.perf_counter()-start,2),flush=True)
    finally:
        stats.update(end_ns=time.time_ns(),cpu_s=time.process_time()-cpu,wall_s=time.perf_counter()-start)
        old.put(d/'strike-run.json',stats)


if __name__=="__main__":
    stage,d=sys.argv[1],Path(sys.argv[2]).resolve()
    assert d.parent==SERVER.parent/"artifacts" and d.name.startswith('stage3_3_v2-')
    if stage=="freeze":
        freeze(d)
    else:
        assert stage=="run"
        sys.path.insert(0,str(d))
        from workload import acquire
        acquire("strike-lane")
        execute(d)
