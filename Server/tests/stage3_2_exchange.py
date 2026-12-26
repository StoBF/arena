"""Stage 3.2: bounded, unpublished reachability & stamina study. Never imports a DB owner.

Use the actual kernel. Rerun a complete initial snapshot for each alternative;
do not splice states, modify a participant, or treat a replay as continuation.
Run the CLI only with a fresh evidence directory and a generated development
registry. Rules, attempts, stop gates and deterministic seed families are locked
before examining a fight. Only the supervisor chooses arms; no learner is saved.
"""
from __future__ import annotations

import argparse
from collections import Counter
import datetime
import hashlib
import json
import math
import os
from pathlib import Path
import random
import secrets
from statistics import mean, median
import sys
import time

SERVER = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0, str(SERVER))
    os.environ.update(APP_ENV="testing", DATABASE_URL="postgresql+asyncpg://offline@127.0.0.1:1/disabled_test",
                      JWT_SECRET_KEY=secrets.token_hex(32), REDIS_URL="",
                      ARENA_TRAINING_ENABLED="false", ARENA_LEARNED_DODGE_ENABLED="false")

from app.services.combat_v2 import dodge_learning, stamina_runtime
from app.services.combat_v2.dodge_policy import digest
from app.services.combat_v2.runtime_models import CombatantSnapshot
from app.services.combat_v2.snapshot_builder import CombatSnapshotBuilder, _traversal_capabilities
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.anatomy_policy import ZONES
from app.schemas.combat_v2_replay import InitialBattleState
from tests.stage3_1_trace import Trace, _name, _rng

VERSION = "offline_exchange_pilot_v3_2"
FEE = 0.02
RESERVE = 24
ARMS = ("ordinary", "now", "defer", "contact", "reserve", "low_now", "low_defer")
# The first is a horizon control, not a purported two-attack exchange.
DRILLS = (("contact", 126, 8), ("step", 141, 56), ("contact", 124, 88),
          ("step", 163, 96), ("approach", 182, 182), ("contact", 130, 268))


def read(p):
    return json.loads(p.read_bytes())


def put(p, obj):
    p.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True,
                      separators=(",", ":")).encode()
    if p.exists():
        if p.read_bytes() != data:
            raise RuntimeError(f"Refusing to overwrite {p.name}")
    else:
        with p.open("xb") as stream:
            stream.write(data)
    return hashlib.sha256(data).hexdigest()


def protocol(heroes):
    if len(heroes) != 12 or len({h["hero_id"] for h in heroes}) != 12 or len({h["user_id"] for h in heroes}) != 12:
        raise ValueError("Twelve separate unfiltered development profiles required")
    if any(h["skills"] or any(h["equipment_bonus"].values()) for h in heroes):
        raise ValueError("Unequipped development cohort expected")
    natural = [dict(key=f"room-{i}-{j}", kind="ordinary", student=i, opponent=6+(i+j)%6,
                    side="ab"[j], room=32000000+2*i+j, horizon=None)
               for i in range(6) for j in range(2)]
    targeted = []
    for i in range(6):
        for j, (pattern, gap, horizon) in enumerate(DRILLS):
            spec = dict(split="pilot", pattern=pattern, distance=gap, family="lateral",
                        reverse=bool((i+j)%2), offset=i*3+j-10, coach_pool=(i+j)%3,
                        seed=digest([VERSION,"sequences",i,j])[:24])
            targeted.append(dict(key=f"drill-{i}-{j}", kind="targeted", student=i,
                                 opponent="coach:"+str(spec["coach_pool"])+":"+pattern,
                                 horizon=horizon, entry=spec))
    return dict(schema=VERSION, frozen_utc=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        profiles=[digest(h) for h in heroes], order="first six students, next six opponents, no redraws",
        arms=list(ARMS), trials=natural+targeted, evidence="development only, not a held-out test",
        source_sha256={str(p.relative_to(SERVER)).replace(chr(92),"/"):hashlib.sha256(p.read_bytes()).hexdigest()
                       for p in (Path(__file__).resolve(),SERVER/"tests/stage3_1_trace.py",
                           *(SERVER/"app/services/combat_v2"/f for f in ("simulation_kernel.py","dodge_learning.py",
                           "dodge_policy.py","dodge_curriculum.py","guard_runtime.py","damage_resolution.py",
                           "stamina_runtime.py","attack_variant_runtime.py")))},
        targeted="Use the normal v2 coach and unaltered opening variant stratifier. No mid-fight intervention. Six fixed horizons per student; no stratification by results.",
        interventions=dict(ordinary="unaltered normal defense",now="first lawful proposal only",
            defer="skip all frames of that attack, take first lawful frame of next distinct attack once",
            low_now="first qualifying legal opportunity below 24 STA, once",
            low_defer="let that low-reserve attack finish; take next distinct lawful one once",
            contact="every lawful proposal at t-contact; do not precommit",
            reserve="same contact rule, but require 24 STA (12 remaining after dodge and one jab)"),
        decision="one row per incoming basic attack; repeated eligibility recorded separately from activation",
        control="actual default maximum and ordinary spawns for all 12 natural rooms, both sides, no outcome screening. Replay ordinary after interventions (A/B/A); alias only when every prior observable choice on an unchanged trajectory agrees.",
        credit="start at same lawful choice with equal event prefix, runtime and RNG. Direct saves require common hit draw, positive untreated DAMAGE and an outcome caused by the active window. Cooldown, changed movement, enemy, late or unresolved paths are not stamina savings.",
        resource="Low=12<=STA<24, high>=24. A later action is enabled only with intact non-resource path, equal intervening charges/contact, affordable cost only on the conserving path, and no active cooldown explaining the alternate. No future information at decision time.",
        feasibility=dict(min_learners_with_stamina_specific_consequence=2,min_distinct_paired_consequences=3,
            min_ordinary_opportunities_per_reserve_group=4,min_timing_per_group=10,
            support="Use at least eight independent observations per personal variant/timing/reserve context, at least two benefits, omit largest observed gain, conservative fallback. No fitting unless a stamina decision affects a later legal action and development supports both reserve levels.",
            reason="A one-off branch, generic trajectory change or an isolated save is not evidence that preserving STA helps the next exchange. At least two independent students, and a chance to see low reserve in natural rooms, are necessary to justify fitting another model.",
            old_algorithm="new heroes have no old approved revision: same default fallback. Only if pilot passes, separately run actual personal v2 lessons as comparison, never give them another hero's old scores."),
        score="outgoing - incoming - 0.02 * active dodge STA; no value claim from targeted truncations",
        adoption="Never in this pilot. Future gates require +1 HP above ordinary and development winner, both lower 95% limits >0, no displaced guard, additional false reactions, stalls or lower win frequency; offense loss <=1, extra dodge STA<=12, relative duration growth<=5%.",
        uncertainty="Two-way clustered bootstrap of paired natural rooms, resample six students and six opponents independently, 2500 draws seed 32001219, product weights, exclude empty draws, retain ties. Pilot scale only. Leave one student out. Power planning uses normal 1.96+0.84 and a conservative crossed-cluster SD.",
        budget=dict(wall_seconds=1200,cpu_seconds=300,one_kernel_at_a_time=True,max_simulations=384,
            future_study_cpu_limit=1800,stop="fixed list, never add replacements. Stop for error, CPU/wall or completed list. If insufficient diversity/support/cost, no efficacy campaign and no fitting; if all pass, a separate preregistration is needed before fitting."))


def ordinary(hero, opponent, case):
    builder=CombatSnapshotBuilder(None,arena_id="signal_ring_v1")
    pair=(hero,opponent) if case["side"]=="a" else (opponent,hero)
    actors=[]
    for base,t in zip(pair,("a","b")):
        snap=CombatantSnapshot.model_validate(base)
        pos=builder._assign_spawn("one_v_one", team_id=t,slot_index=0,team_size=1)
        actors.append(snap.model_copy(update={"team_id":t,"combatant_id":f"{t}-0-hero-{snap.hero_id}",
            "spawn_x_cm":pos.x_cm,"spawn_z_cm":pos.z_cm,"spawn_facing_deg":pos.facing_deg}))
    k=dict(mode="one_v_one",room_id=case["room"],arena_id=builder.arena_id,arena_checksum=builder.arena_checksum,
        arena_version=builder.arena_version,tick_rate=10,sim_version=builder.sim_version,
        team_directives={"a":{},"b":{}},participants=actors,
        required_capabilities=_traversal_capabilities(builder.arena_id,"one_v_one"))
    checksum=builder._generate_snapshot_checksum(**k)
    seed=builder._generate_seed_fingerprint(room_id=case["room"],snapshot_checksum=checksum,sim_version=builder.sim_version)
    uid=builder._generate_battle_uuid(room_id=case["room"],snapshot_checksum=checksum,seed_fingerprint=seed)
    return InitialBattleState(**k,team_a_user_ids=[actors[0].user_id],team_b_user_ids=[actors[1].user_id],
            battle_uuid=uid,snapshot_checksum=checksum,seed_fingerprint=seed,anatomy_version=2,zone_order=list(ZONES),
            schema_version=2,replay_schema_version=2,event_schema_version=2,checkpoint_schema_version=2)


class Choice:
    """No access to a simulation, identity, RNG, score, outcome or later attack."""
    def __init__(self, mode):
        if mode not in ARMS:
            raise ValueError(mode)
        self.mode = mode
        self.skipped = self.spent = False

    def choose(self, *, new_attack, remaining, stamina):
        if self.mode == "ordinary":
            return False
        if self.mode in ("contact", "reserve"):
            return remaining==0 and (self.mode=="contact" or stamina>=RESERVE)
        if self.spent:
            return False
        if not self.skipped and self.mode.startswith("low_") and stamina>=RESERVE:
            return False
        if self.mode.endswith("defer"):
            if not self.skipped:
                self.skipped = True
                return False
            if not new_attack:
                return False
        self.spent=True
        return True

def body_key(c, actor):
    """Diagnostic only. Compare paths before trying to attribute a later action."""
    return digest([(x.snapshot.combatant_id, x.hp, None if x is actor else x.stamina,
        x.position_x_cm,x.position_z_cm,x.posture_current,x.attack_phase,
        x.attack_recovery_until_tick,x.next_basic_attack_tick,x.guard_active,
        x.control_state,x.parry_target_id,x.parry_recovery_until_tick,x.is_downed,
        x.hit_stagger_until_tick,x.guard_lockout_until_tick,x.knockdown_recovery_until_tick,
        x.last_basic_attack_variant,x.current_cast_skill_id)
        for x in c.combatants_by_id.values()])


class ExchangeTrace(Trace):
    def __init__(self,kernel,run,hero_id,mode):
        super().__init__(kernel,run,hero_id,None,None)
        self.control=Choice(mode)
        self.previous=None
        self.actions=[]
        self.balances=[]
        self.first_opportunity=None
        self.attack=kernel._resolve_basic_attack
        kernel._resolve_basic_attack=self.on_attack

    def signal(self,**kw):
        super().signal(**kw)
        a=kw["actor"]
        t=kw["tick"]
        f=self.rows[kw["attack"].seq]["frames"][-1]
        f["action"]=a.attack_phase
        f["recovery"]=a.attack_recovery_until_tick
        f["stun"]=a.control_state
        f["posture"]=a.posture_current
        f["lock"]=next((name for name,active in (
            ("dead",a.hp<=0 or a.is_downed),("parry",a.parry_target_id is not None or t<a.parry_recovery_until_tick),
            ("control",a.control_state=="stun" or t<a.hit_stagger_until_tick or t<a.knockdown_recovery_until_tick),
            ("guard",a.guard_active or t<a.guard_lockout_until_tick),("cast",a.current_cast_skill_id is not None),
            ("attack",a.attack_phase in ("startup","active") or t<a.attack_recovery_until_tick),
            ("active_dodge",t<a.dodge_until_tick),("posture",a.posture_current<=0),
            ("cooldown",t<a.dodge_cooldown_until_tick),("sta",a.stamina<12)) if active),None)
        if f["remaining"] in (0,1):
            f["body"]=body_key(self.context,a)
            f["stream"]=_rng(self.context)

    def propose(self,context,actor,enemy,current,**kwargs):
        delegated=super().propose(context,actor,enemy,current,**kwargs)
        if actor.snapshot.hero_id!=self.hid:
            return delegated
        row=self.rows.get(enemy.attack_start_seq)
        if not row or row.get("decision_tick")!=context.current_tick:
            return delegated
        frame=row["frames"][-1]
        assert not delegated and frame["dodge"] and current=="no_guard" and frame["visible"] and frame["reserve"]
        new=enemy.attack_start_seq!=self.previous
        want=self.control.choose(new_attack=new,remaining=frame["remaining"],stamina=frame["stamina"])
        self.previous=enemy.attack_start_seq
        frame["new_attack"]=new
        if want:
            frame.update(choice="dodge",reason="selected")
            row.update(choice="dodge",reason="selected")
        return want

    def tick(self,c):
        super().tick(c)
        a=c.combatants_by_id[self.cid]
        self.balances.append([c.current_tick,round(float(a.stamina),5),a.dodge_cooldown_until_tick,
            a.hp,a.attack_phase,a.attack_recovery_until_tick,a.guard_active,a.position_x_cm,a.position_z_cm])

    def on_attack(self,context,attacker,target,**kwargs):
        if attacker.snapshot.hero_id!=self.hid:
            return self.attack(context,attacker,target,**kwargs)
        t=context.current_tick
        start=len(context.events)
        before=float(attacker.stamina)
        pre_key=body_key(context,attacker)
        stream=_rng(context)
        ready=(not kwargs.get('chain_variant') and t>=attacker.next_basic_attack_tick
            and attacker.attack_phase not in ('startup','active') and not attacker.retreat_mode_active)
        value=self.attack(context,attacker,target,**kwargs)
        events=context.events[start:]
        paid=next((e for e in events if _name(e)=="STAMINA_SPENT"
                   and e.actor_combatant_id==self.cid and e.payload["reason"].startswith("basic_attack")),None)
        if paid:
            self.actions.append(dict(tick=t,kind='paid',sta=before,amount=paid.payload["amount"],
                    variant=paid.payload["reason"][len("basic_attack_"):],body=pre_key,rng=stream))
        elif (ready and attacker.stamina_exhausted and attacker.ai_state=="guarding"
                and attacker.last_basic_attack_variant):
            v=attacker.last_basic_attack_variant
            cost=stamina_runtime.basic_attack_stamina_cost(v)
            if before<cost:
                self.actions.append(dict(tick=t,kind='low_resource',sta=before,amount=cost,variant=v,body=pre_key,rng=stream))
        return value


def match_frame(row, tick):
    return next((f for f in row["frames"] if f["tick"]==tick),None)


def compact(sim, trace, initial, horizon):
    exported=trace.export(sim)
    rows=exported['rows']
    me=trace.cid
    events=[e.model_dump(mode="json") for e in sim.events]
    own=[e for e in events if e['actor_combatant_id']==me]
    damage=[e for e in events if e["event_type"]=="DAMAGE"]
    incoming=sum(e["payload"]["amount"] for e in damage if me in e["target_ids"])
    outgoing=sum(e["payload"]["amount"] for e in damage if e["actor_combatant_id"]==me)
    flow=[[e['tick'],e['seq'],1 if e['event_type']=='STAMINA_RESTORED' else -1,e['payload']['reason'],
           e['payload']['amount'],e['payload']['before'],e['payload']['after']]
          for e in own if e["event_type"] in ("STAMINA_RESTORED","STAMINA_SPENT")]
    decision=[]
    for row in rows:
        for f in row["frames"]:
            if 'choice' in f:
                decision.append(dict(tick=f['tick'],seq=row["attack_seq"],ttl=f["remaining"],sta=f["stamina"],
                    new=f["new_attack"],paid=f['choice']=='dodge',state=f["state_sha256"],rng=f["rng_sha256"],
                    prefix=digest(events[:f["prefix_length"]]),event_count=f["prefix_length"]))
        if row.get('start') and row['start']['policy']:
            assert row["eligible"] and row["start"]["cost"]==6 and row['start']['until_exclusive']==row['start']['tick']+2
    side=next(p.team_id for p in initial.participants if p.hero_id==trace.hid)
    spent=sum(r[4] for r in flow if r[3]=="dodge_attempt")
    totals=dict(**exported['totals'],tick_count=sim.total_ticks,end=sim.end_reason,
        event_count=len(events),public_digest=digest(events),terminal_digest=digest(sim.final_combatant_states),
        rng=exported["rng"],incoming=incoming,outgoing=outgoing,
        won=int(sim.winner_team==side) if horizon is None else None,
        stalled=int(sim.end_reason in ("timeout","max_ticks","technical_failure")) if horizon is None else None,
        student_attacks=sum(e['event_type']=='ATTACK_START' for e in own),threats=len(rows),
        spent=sum(x[4] for x in flow if x[2]<0),restored=sum(x[4] for x in flow if x[2]>0),
        min_sta=min(b[1] for b in trace.balances),end_sta=trace.balances[-1][1],dodge_sta=spent,
        score=outgoing-incoming-FEE*spent,displaced=sum(r["normal_choice"]!="no_guard" for row in rows
            for r in row["frames"] if r.get("choice")=="dodge"))
    return dict(rows=rows,decisions=sorted(decision,key=lambda v:v['tick']),totals=totals,
                actions=trace.actions,flow=flow,balances=trace.balances)


def compatible(mode, sample):
    """An alias is valid by induction only if every observed lawful choice agrees."""
    actor=Choice(mode)
    for f in sample["decisions"]:
        if actor.choose(new_attack=f['new'],remaining=f['ttl'],stamina=f['sta']) != f['paid']:
            return False
    return True


def simulate(spec,heroes,mode):
    student=heroes[spec["student"]]
    initial=(ordinary(student,heroes[spec["opponent"]],spec) if spec["kind"]=="ordinary" else
             dodge_learning.drill_initial(student,spec["entry"]))
    kernel=CombatV2SimulationKernel(**({"max_ticks":spec["horizon"]} if spec["horizon"] else {}))
    trace=ExchangeTrace(kernel,spec["key"]+'-'+mode,student["hero_id"],mode)
    start=time.perf_counter();cpu=time.process_time()
    sim=kernel.run_battle(initial)
    sample=compact(sim,trace,initial,spec["horizon"])
    sample.update(input=digest(initial.model_dump(mode='json')),battle=initial.battle_uuid,
                  learner=student["hero_id"],seconds=time.perf_counter()-start,cpu_s=time.process_time()-cpu)
    return sample


def freeze(d):
    heroes=read(d/'development-heroes.json')
    plan=protocol(heroes)
    h=put(d/'exchange-protocol.json',plan)
    (d/'exchange-protocol.sha256').open('x',encoding='ascii').write(h+'  exchange-protocol.json\n')
    print("LOCK",h,flush=True)


def prereg(d):
    p=read(d/'exchange-protocol.json')
    assert digest(p)==(d/'exchange-protocol.sha256').read_text().split()[0]
    h=read(d/'development-heroes.json')
    assert [digest(v) for v in h]==p['profiles']
    for name in p['source_sha256']:
        assert hashlib.sha256((SERVER/name).read_bytes()).hexdigest()==p['source_sha256'][name],name
    return p,h


def run_cases(d, plan, heroes, baseline):
    folder=d/'exchange-raw'
    folder.mkdir(exist_ok=True)
    stats=dict(seconds=0,cpu_s=0,n=0)
    for f in folder.glob("*.json"):
        obj=read(f)
        if "alias" not in obj:
            stats['seconds']+=obj['seconds']; stats['cpu_s']+=obj['cpu_s'];stats['n']+=1
    for spec in plan["trials"]:
        runs={}
        names=["ordinary"] if baseline else [*ARMS,"restore"]
        for name in names:
            key=spec["key"]
            dest=folder/(key+'-'+name+'.json')
            if dest.exists():
                row=read(dest)
                runs[name]=runs[row["alias"]] if "alias" in row else row
                continue
            if (stats["cpu_s"]>=plan['budget']['cpu_seconds'] or stats["seconds"]>=plan['budget']['wall_seconds']
                    or stats["n"]>=plan['budget']['max_simulations']):
                print("STOP budget",stats)
                return False
            if name not in ("restore","ordinary"):
                alt=next((k for k,v in runs.items() if compatible(name,v)),None)
                if alt:
                    put(dest,dict(alias=alt,reason="identical lawful choices along entire observed history"))
                    runs[name]=runs[alt]
                    continue
            arm="ordinary" if name=="restore" else name
            sample=simulate(spec,heroes,arm)
            assert compatible(arm,sample)
            if runs:
                assert runs["ordinary"]["input"]==sample["input"]
            if name=="restore":assert sample["totals"]==runs["ordinary"]["totals"]
            put(dest,sample)
            stats["seconds"]+=sample["seconds"];stats["cpu_s"]+=sample["cpu_s"];stats["n"]+=1
            runs[name]=sample
        print("baseline" if baseline else "contrasts",key,runs["ordinary"]["totals"]["opportunities"],
              "n",stats['n'],"cpu",round(stats['cpu_s'],1),"wall",round(stats['seconds'],1),flush=True)
    return True


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("action",choices=("freeze","observe","compare"))
    parser.add_argument("out",type=Path)
    args=parser.parse_args()
    d=args.out.resolve()
    assert d.parent==SERVER.parent/"artifacts" and d.name.startswith("stage3_2-")
    if args.action=="freeze":
        freeze(d)
        return
    plan,heroes=prereg(d)
    gate=d/'exchange-observation-lock.json'
    if args.action=='observe':
        if run_cases(d,plan,heroes,True):
            records={s["key"]:read(d/'exchange-raw'/(s["key"]+"-ordinary.json"))["totals"] for s in plan["trials"]}
            print("OBSERVED",put(gate,records))
        return
    observed=read(gate)
    assert all(observed[s["key"]]==read(d/'exchange-raw'/(s["key"]+"-ordinary.json"))["totals"] for s in plan["trials"])
    assert run_cases(d,plan,heroes,False)


if __name__=="__main__":
    main()
