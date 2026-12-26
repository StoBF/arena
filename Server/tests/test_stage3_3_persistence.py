"""Observe the unmodified dispatcher and accepted lesson. Only diagnostic IPC is intercepted."""
import json
import os
from pathlib import Path
import time

import pytest
from sqlalchemy import text

from app.database.session import AsyncSessionLocal
from app.services.battle_execution import training_worker
from tests import test_stage3_2_pressure as prior
from tests.test_equipment_physical_integrity import headers

PROBE = Path(__file__).with_name("stage3_3_phase_probe.py")
pytestmark = pytest.mark.asyncio


async def fresh():
    async with AsyncSessionLocal() as db:
        return [dict(row) for row in (await db.execute(text("""
           select t.id,t.owner_id,t.hero_id,t.owner_epoch,t.state,t.created_at,t.first_started_at,
                  t.finished_at,t.block_index,t.generation,t.last_error,i.state as quota,d.state as receipt,
                  p.mastery,p.battle_xp,p.samples,p.policy_revision,v.revision as candidate_revision,
                  v.approved,v.artifact->>'checksum' as candidate_digest,v.checksum as stored_digest,
                  (select count(*) from hero_progress_events where hero_id=t.hero_id and kind='lesson') as effects,
                  (select count(*) from service_outbox where operation_id=t.operation_id and event_type='DELIVERED') as deliveries
             from training_sessions t join service_deliveries d on d.id=t.operation_id
             join introductory_claims i on i.operation_id=t.operation_id
             left join hero_progress p on p.hero_id=t.hero_id
             left join hero_policy_versions v on v.session_id=t.id
             where t.hero_id=1"""))).mappings()]


def capture(tag, data):
    raw = os.getenv("STAGE33_EVIDENCE_DIRECTORY")
    if not raw:
        return
    root = Path(raw).resolve()
    assert root.parent == Path(__file__).resolve().parents[2]/"artifacts" and root.name.startswith("stage3_3_v2-")
    with (root/f"lesson-{tag}-{time.time_ns()}.json").open("x", encoding="utf-8") as file:
        json.dump(data, file, indent=2, default=str, allow_nan=False)


class ControlObserver:
    def __init__(self):
        self.events = []
        self.commits = []

    def observe(self, child, phase):
        assert phase["pid"] == child.pid
        self.events.append(phase)

    def attach(self, patch):
        native = training_worker.create_worker_process
        complete = training_worker.TrainingWorker._complete

        async def create(*command, **kwargs):
            assert Path(command[-1]).name == "training_compute.py"
            child = await native(*command[:-1], str(PROBE), command[-1], **kwargs)
            child.stderr = prior.PhaseReader(child.stderr, self, child)
            return child

        async def observe_commit(worker, claim, fingerprint, result):
            begin = time.time_ns()
            await complete(worker, claim, fingerprint, result)
            self.commits.append(dict(block=claim.block_index,generation=claim.generation,
                                     start_ns=begin,committed_ns=time.time_ns(),pid=worker.process.pid))
        patch.setattr(training_worker, "create_worker_process", create)
        patch.setattr(training_worker.TrainingWorker, "_complete", observe_commit)


async def observed_lesson(client, session, patch, delayed):
    log = dict(requests=[], start_ns=time.time_ns())
    observed = {}
    original = client.request
    observer = ControlObserver()

    async def request(method, url, **kwargs):
        begin = time.time_ns()
        response = await original(method, url, **kwargs)
        when = time.time_ns()
        if "/training" not in str(url):
            return response
        body = response.json()
        log["requests"].append(dict(method=method,status=response.status_code,began_ns=begin,
                                    returned_ns=when,response=body))
        if str(url).endswith("/training") and "before" not in log:
            log.update(offer_return_ns=when, before=body, before_sql=await fresh())
            assert not log["before_sql"] and body["eligible"] and body["quota"]=="AVAILABLE"
            assert body["progress"]["policy_revision"]==body["progress"]["battle_xp"]==0
        if str(url).endswith("/accept") and "accepted" not in log:
            log.update(accepted=body, accepted_response_ns=when, accepted_sql=await fresh())
            [sql] = log["accepted_sql"]
            assert sql["id"]==body["id"] and sql["state"]=="QUEUED" and sql["quota"]=="HELD"
        return response

    patch.setattr(client,"request",request)
    patch.setattr(prior,"evidence",lambda tag, rec: observed.update(rec))
    patch.setattr(prior,"PROBE",PROBE)
    if not delayed:
        observer.attach(patch)
    try:
        await prior.run_case(client,patch,session,delayed)
        if not delayed:
            observed.update(child=observer.events,commits=observer.commits)
        log["after_sql"]=await fresh()
        [row]=log["after_sql"]
        assert row["state"]=="COMPLETED" and row["quota"]=="CONSUMED"
        assert not row["approved"] and row["policy_revision"]==row["battle_xp"]==0
        assert row["mastery"]==3 and row["deliveries"]==row["effects"]==1
        available=(await client.get("/heroes/1/training",headers=headers(1))).json()
        status=(await client.get("/training/"+row["id"],headers=headers(1))).json()
        assert available["session"]==status and status["id"]==log["accepted"]["id"]
        assert not status["report"]["promoted"] and status["report"]["mastery"]==3
        assert available["progress"]["samples"]==row["samples"]
        profile=await client.get("/heroes/1/combat-profile?mode=one_v_one",headers=headers(1))
        assert profile.status_code==200
        log.update(terminal=status,progress=available["progress"],profile=profile.json(),answer_ns=time.time_ns())
        phases=observed["child"]
        now=log["after_sql"][0]
        counters=[v for v in phases if v["phase"].startswith("ticks:")]
        assert len(counters)==len(observed["commits"])==40
        pairs=[]
        for event in counters:
            gen=event["generation"]
            stamps={p["phase"]:p for p in phases if p["generation"]==gen}
            a,b=stamps["compute_begin"],stamps["compute_end"]
            pairs.append(dict(generation=gen,first_ns=a["wall"],finish_ns=b["wall"],
                cpu_s=(b["cpu"]-a["cpu"])/1e9,active_s=(b["perf"]-a["perf"])/1e9,
                calls=int(event["phase"].split(":")[1]),ticks=int(event["phase"].split(":")[2])))
        assert sum(r["calls"] for r in pairs)==864
        log["time"]=dict(issued_ns=log["offer_return_ns"],accepted_ns=log["accepted_response_ns"],
            queued=now["created_at"],first_compute_ns=min(x["wall"] for x in phases if x["phase"]=="compute_begin"),
            first_checkpoint_ns=observed["commits"][0]["committed_ns"],last_commit_ns=observed["commits"][-1]["committed_ns"],
            delivered=now["finished_at"],client_available_ns=log["answer_ns"],active_blocks=pairs,
            successful_cpu_s=sum(x["cpu_s"] for x in pairs),successful_active_s=sum(x["active_s"] for x in pairs),
            simulated_ticks=sum(x["ticks"] for x in pairs),calls=sum(x["calls"] for x in pairs),
            note="Ticks include matched controls. They are not player minutes. Preempted imports and killed partial work are separate.")
        log["verified"]=True
    finally:
        log.update(run=observed,finish_ns=time.time_ns())
        capture("delayed" if delayed else "control",log)


async def test_control(async_session,test_client,monkeypatch):
    await observed_lesson(test_client,async_session,monkeypatch,False)


async def test_delayed(async_session,test_client,monkeypatch):
    await observed_lesson(test_client,async_session,monkeypatch,True)
