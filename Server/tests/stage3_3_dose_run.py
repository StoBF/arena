"""Run one predeclared dose study, with a seal before each read of a later split.

No SQL, progression, replay publication, services or production policies are written.
"""
from pathlib import Path
import json
import os
import secrets
import sys
import time

SERVER = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.path.insert(0,str(SERVER))
    os.environ.update(APP_ENV="testing",DATABASE_URL="postgresql+asyncpg://offline@127.0.0.1:1/disabled_test",
        JWT_SECRET_KEY=secrets.token_hex(32),REDIS_URL="",RUN_ALEMBIC_ON_STARTUP="false",
        ARENA_TRAINING_ENABLED="false", ARENA_LEARNED_DODGE_ENABLED="false")

from tests import stage3_3_dose as study
from tests.stage3_1_trace import install_trace, _name, _rng
from tests.stage3_3_strikes import install, SCHEMA
from app.services.combat_v2.simulation_kernel import CombatV2SimulationKernel
from app.services.combat_v2.dodge_policy import digest


def fight(initial, room, arm, artifact, budget):
    budget.check(full=1)
    kernel=CombatV2SimulationKernel()
    student=next(p for p in initial.participants if p.team_id==room["side"])
    own=student.combatant_id
    if artifact:
        assert study.validation(artifact)=="valid" and artifact["hero_id"]==student.hero_id
        kernel.dodge_policies={student.hero_id:artifact}
    if arm!="restore":
        key=f"dose:{room['room']}:{arm}"
        trace=install_trace(kernel,run=key,hero_id=student.hero_id,comparator="contact" if arm=="contact" else None)
        strike=install(kernel,run=key)
    else:
        # Keep the no-tracer trajectory. The boundary only samples RNG state;
        # it never calls a roll function.
        process=kernel._process_tick
        boundary={}
        def observe_tick(context):
            if not boundary:
                boundary["initial"]=_rng(context)
                boundary["context"]=context
            return process(context)
        kernel._process_tick=observe_tick
    clock, cpu=time.perf_counter(),time.process_time()
    sim=kernel.run_battle(initial)
    seconds, active=time.perf_counter()-clock,time.process_time()-cpu
    events=[e.model_dump(mode="json") for e in sim.events]
    result=dict(arm=arm, policy=artifact["checksum"] if artifact else None,
        input=digest(initial.model_dump(mode="json")),event_count=len(events),events=digest(events),
        terminal=digest(sim.final_combatant_states),duration_ticks=sim.total_ticks,end=sim.end_reason,
        win=int(sim.winner_team==room["side"]),stall=int(sim.end_reason in ("timeout","max_ticks","technical_failure")),
        wall=seconds,cpu=active)
    assert result["input"]==room["frozen_input"]
    if arm=="restore":
        boundary["terminal"]=_rng(boundary.pop("context"))
        return dict(result,rng=boundary)
    two=strike.export(sim)
    observation=trace.export(sim)
    assert observation["rng"]==two["rng"]
    if artifact:
        totals=kernel.dodge_counters[str(student.hero_id)]
        assert totals["policy_checksum"]==artifact["checksum"]
        assert all(totals[k]==observation["totals"][k] for k in ("opportunities","attempts","confirmed","unknown"))
        result["selector_invoked"]=totals["invoked"]
    assert observation["combatant"]==own
    amounts=[e for e in events if e["event_type"]=="DAMAGE"]
    incoming=sum(x["payload"]["amount"] for x in amounts if own in x["target_ids"])
    outgoing=sum(x["payload"]["amount"] for x in amounts if x["actor_combatant_id"]==own)
    charges=[x["payload"] for x in events if x["actor_combatant_id"]==own and x["event_type"]=="STAMINA_SPENT"]
    spent=sum(x["amount"] for x in charges)
    paid=sum(x["amount"] for x in charges if x["reason"]=="dodge_attempt")
    recovered=sum(x["payload"]["amount"] for x in events if x["actor_combatant_id"]==own and x["event_type"]=="STAMINA_RESTORED")
    choices=[]
    displaced=0
    for row in observation["rows"]:
        if not row["eligible"]:
            continue
        slot=dict(seq=row["attack_seq"], source=row["source"], variant=row["variant"], first=row["opportunity_tick"],
                  active=row["active_tick"], start=row["start"], outcome=row["outcome"], frames=[])
        for f in row["frames"]:
            if "choice" not in f:
                continue
            slot["frames"].append(dict(tick=f["tick"],choice=f["choice"],state=f["state_sha256"],rng=f["rng_sha256"],
                prefix=digest(events[:f["prefix_length"]]),event_count=f["prefix_length"],normal=f["normal_choice"],
                remaining=f["remaining"],sta=f["stamina"],visible=f["visible"],legal=f["dodge"],reserve=f["reserve"]))
            if f["choice"]=="dodge":
                displaced+=int(f["normal_choice"]!="no_guard")
        choices.append(slot)
    assert paid==6*(observation["totals"]["attempts"]+observation["totals"]["baseline_attempts"])
    assert displaced==0
    return dict(result,observed=choices,summary=observation["totals"],trace=two,rng=two["rng"],incoming=incoming,
        outgoing=outgoing,spent=spent,recovered=recovered,net=round(recovered-spent,6),dodge_sta=paid,
        displaced=displaced,own=own,score=round(outgoing-incoming-.02*paid,6))


def full_rooms(root, plan, roster, budget):
    study.verify_seal(root,"decisions")
    directory=root/"dose-raw"
    for room in plan["rooms"]:
        i=room["student"]
        models=study.load(directory/str(i)/"decisions.json")
        initial=study.ordinary(roster[i],roster[room["opponent"]],room)
        assert initial.seed_fingerprint==room["seed"] and initial.battle_uuid==room["battle"]
        assert study.normalized(initial)==room["normalized"]
        raw={}
        for arm in ("ordinary","contact","96","192","384","restore"):
            artifact=models[arm]["selected"] if arm in models else None
            if arm in models and artifact is None:
                continue
            data=fight(initial,room,arm,artifact,budget)
            raw[arm]=data
            study.write(directory/f"room-{room['room']}-{arm}.json",data)
        assert all(raw["restore"][k]==raw["ordinary"][k] for k in (
            "rng","events","terminal","event_count","duration_ticks","win","end"))
        print("room",room["room"],{k:v.get("summary",{}).get("attempts") for k,v in raw.items()},budget.snapshot(),flush=True)
    study.write(directory/"strike-schema.json",SCHEMA)


def main(root):
    assert root.parent==SERVER.parent/"artifacts" and root.name.startswith("stage3_3_v2-")
    sys.path.insert(0,str(root))
    from workload import acquire
    acquire("dose-lane")
    plan=study.load(root/"dose-protocol.json")
    assert digest(plan)==(root/"dose-protocol.sha256").read_text().split()[0]
    roster=study.load(root/"roster.json")
    meta=study.load(root/"roster-meta.json")
    assert all(meta[i]["policy_revision"]==meta[i]["battle_xp"]==meta[i]["mastery"]==0 for i in study.STUDENTS)
    study.check_pins(root,plan,roster)
    directory=root/"dose-raw"
    directory.mkdir()
    status=dict(start=time.time_ns(),plan=digest(plan),
        code={f:study.sha(SERVER/"tests"/f) for f in ("stage3_3_dose_run.py","stage3_3_strikes.py","stage3_1_trace.py")})
    budget=study.Budget(plan["budget"])
    study.write(root/"dose-execution-lock.json",status)
    prefixes={}
    try:
        # No model observes the promotion set when fitting or selecting.
        for i in study.STUDENTS:
            subject=roster[i]
            p=study.curriculum.lesson_protocol(subject)
            spec=plan["members"][str(i)]["groups"]
            prefixes[i]=study.collect_training(root,i,subject,p,spec,budget)
            print("train",i,budget.snapshot(),flush=True)
        study.seal(root,"fits",[directory/str(i)/"fitted.json" for i in study.STUDENTS],budget)
        for i in study.STUDENTS:
            spec=plan["members"][str(i)]["groups"]
            p=study.curriculum.lesson_protocol(roster[i])
            study.selection_pass(root,i,roster[i],p,spec["selection"],budget)
        study.seal(root,"selected",[directory/str(i)/"candidates.json" for i in study.STUDENTS],budget)
        study.verify_seal(root,"selected")
        for i in study.STUDENTS:
            spec=plan["members"][str(i)]["groups"]
            p=study.curriculum.lesson_protocol(roster[i])
            models=study.promotion_pass(root,i,roster[i],p,spec["sealed"],prefixes[i],budget)
            print("promotion",i,{n:row["shadow_eligible"] for n,row in models.items()},budget.snapshot(),flush=True)
        study.seal(root,"decisions",[directory/str(i)/"decisions.json" for i in study.STUDENTS],budget)
        study.verify_seal(root,"decisions")
        for i in study.STUDENTS:
            spec=plan["members"][str(i)]["groups"]
            models=study.load(directory/str(i)/"decisions.json")
            probes=study.control_rows(spec["probe"],roster[i],models,budget)
            study.write(directory/str(i)/"probes.json",probes)
            rows=prefixes[i]+study.load(directory/str(i)/"selection.json")["96"]+study.load(directory/str(i)/"promotion.json")["96"]+probes["96"]
            assert len({r["input_digest"] for r in rows})==len(rows)==len({r["battle_uuid"] for r in rows})
        full_rooms(root,plan,roster,budget)
        study.check_pins(root,plan,roster)
        status["completed"]=True
    finally:
        study.write(root/"dose-cost.json",dict(status,end=time.time_ns(),budget=budget.snapshot()))


if __name__=="__main__":
    main(Path(sys.argv[1]).resolve())
