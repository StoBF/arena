"""One real free lesson across three ordinary signed duels and a process crash.

Pressure uses transparent *test* barriers; do not include its latency in a
natural timing cohort. Neither the 20s betting window nor the lease is edited.
Control and pressure must use separate new empty 0062 test databases to get the
same genuine IDs and thus the same learner protocol.
"""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import platform
import time
from uuid import uuid4

import pytest
from sqlalchemy import text

from app.core.config import settings
from app.database.models.hero import Hero, HeroStats
from app.database.models.user import User
from app.database.session import AsyncSessionLocal
from app.services import hero_training
from app.services.battle_execution import training_worker
from app.services.battle_execution.database import DatabaseTarget
from app.services.battle_execution.dispatcher import Dispatcher
from app.services.battle_execution.training_compute import digest as wire_digest
from app.services.battle_execution.training_worker import LostClaim
from app.services.combat_v2.profile_catalog import digest
from tests.test_equipment_physical_integrity import headers
from tests.test_stage3_1_queue import _queue_job, _row, bench_policy, checks, lesson_state

pytestmark = pytest.mark.asyncio
PROBE = Path(__file__).with_name("stage3_2_pressure_probe.py")
NS = 1_000_000_000


def evidence(tag, data):
    destination = os.getenv("STAGE32_EVIDENCE_DIRECTORY")
    if not destination:
        return
    root = Path(destination).resolve()
    assert root.parent == Path(__file__).resolve().parents[2] / "artifacts"
    assert root.name.startswith("stage3_2-")
    with (root / f"pressure-{tag}-{time.time_ns()}.json").open("x", encoding="utf-8") as output:
        json.dump(data, output, indent=2, default=str, allow_nan=False)


async def fixed_admission(client):
    """Same zero-balance subject as the Stage 3.1 recovery control, via HTTP."""
    async with AsyncSessionLocal.begin() as db:
        name = "qa" + uuid4().hex[:12]
        actor = User(username=name, email=name+"@example.com", balance=Decimal(0))
        db.add(actor)
        await db.flush()
        hero = Hero(name="Recovery", owner_id=actor.id, current_hp=140, hero_generation_level=1,
                    primary_role="STRIKER", stats=HeroStats(health=100, stamina=100, defense=10,
                    agility=10, vision=10, speed=10, luck=5, willpower=5))
        db.add(hero)
        await db.flush()
        uid, hid = actor.id, hero.id
    auth = headers(uid)
    path = f"/heroes/{hid}/training"
    view = await client.get(path, headers=auth)
    assert view.status_code == 200 and view.json()["quota"] == "AVAILABLE"
    offer = view.json()["offer"]
    command = {**auth, "Idempotency-Key": str(uuid4())}

    async def accept():
        response = await client.post(path + "/accept", headers=command, json={"offer_id":offer["id"]})
        assert response.status_code == 200
        return response.json()

    session = await accept()
    assert session["state"] == "QUEUED" and session["id"] == (await accept())["id"]
    return dict(uid=uid, hid=hid, sid=session["id"]), accept


async def actor_state(case):
    async with AsyncSessionLocal() as db:
        row = (await db.execute(text("""
            SELECT u.balance,u.reserved,h.current_hp,h.owner_id,h.owner_epoch,
                (SELECT count(*) FROM wallet_postings
                 WHERE debit_account='user:'||u.id OR credit_account='user:'||u.id) AS postings,
                (SELECT count(*) FROM wallet_holds WHERE user_id=u.id) AS holds,
                (SELECT count(*) FROM combat_execution_jobs j
                 WHERE (j.payload->'duel_learning'->'actors') ? cast(h.id as text)) AS seats,
                (SELECT count(*) FROM hero_progress_events WHERE hero_id=h.id AND kind='duel') AS awards
            FROM users u JOIN heroes h ON h.owner_id=u.id WHERE u.id=:uid AND h.id=:hid"""), case)).mappings().one()
        return dict(row)


class PhaseReader:
    """Observe timestamps from only the already contained practice child."""

    def __init__(self, stream, observer, child):
        self.stream, self.observer, self.child = stream, observer, child
        self.buffer = b""

    async def read(self, n):
        value = await self.stream.read(n)
        self.buffer += value
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            if line.startswith(b"PRESSURE32 "):
                _, phase, pid, generation, wall, perf, cpu = line.split()
                self.observer.observe(self.child, dict(phase=phase.decode("ascii"), pid=int(pid),
                    generation=int(generation), wall=int(wall), perf=int(perf), cpu=int(cpu)))
        self.buffer = self.buffer[-2048:]
        return value


async def sleep_to(deadline_ns):
    """Use UTC only to align to the local, independently observed PG deadline."""
    while (remaining := (deadline_ns - time.time_ns()) / NS) > 0:
        await asyncio.sleep(remaining)


class Pressure:
    """Time-align external requests without changing outcomes, leases or order."""

    def __init__(self, dispatcher, client, patch, rec):
        self.dispatcher = dispatcher
        self.worker = dispatcher.training
        self.client, self.patch, self.rec = client, patch, rec
        self.jobs = rec["jobs"]
        self.crash_claim = self.final_claim = None

    def observe(self, child, phase):
        assert phase["pid"] == child.pid
        self.rec["child"].append(phase)
        if (phase["phase"] == "compute_begin" and self.crash_claim is not None
                and self.crash_claim.generation == phase["generation"] and "crash" not in self.rec):
            # Handle returned by this invocation, not a PID read from SQL.
            assert child is self.worker.process and child.returncode is None
            self.rec["crash"] = dict(pid=child.pid, generation=phase["generation"],
                                     committed_blocks=self.crash_claim.block_index,
                                     kill_ns=time.time_ns())
            child.kill()

    async def admit(self, phase, claim, child, lead_ms):
        assert phase not in self.jobs and self.worker.process is child
        # The real gateway creates the ordinary match at this point. No SQL
        # transaction for the lesson is open while we admit it or wait for D.
        async with AsyncSessionLocal() as db:
            job, _, admission = await _queue_job(db, self.client, self.patch, self.dispatcher.policy)
        deadline = int(job.eligible_at.timestamp() * NS)
        rec = dict(phase=phase, generation=claim.generation, block=claim.block_index,
                   practice_pid=child.pid, enqueued=dict(job), admission_s=admission,
                   deadline_ns=deadline, lead_ms=lead_ms, wait_begin_ns=time.time_ns())
        self.jobs[phase] = rec
        await sleep_to(deadline - lead_ms * 1_000_000)
        rec["released_ns"] = time.time_ns()

    def attach(self):
        w = self.worker
        d = self.dispatcher
        native = training_worker.create_worker_process
        warm, exchange, complete, start = w._warm, w._exchange, w._complete, w._start
        launch, finish = d._launch, hero_training.finish_block

        async def create(*command, **kwargs):
            assert Path(command[-1]).name == "training_compute.py"
            child = await native(*command[:-1], str(PROBE), command[-1], **kwargs)
            child.stderr = PhaseReader(child.stderr, self, child)
            return child

        async def prepare(child, claim, started):
            if "cold" not in self.jobs:
                # The process is waiting on its private stdin. Start importing
                # 180 ms before actual eligibility; warm checks at 400 ms.
                await self.admit("cold", claim, child, 180)
            ok = await warm(child, claim, started)
            if child.pid == self.jobs["cold"]["practice_pid"]:
                self.jobs["cold"].update(prepared=ok, warm_return_ns=time.time_ns())
            return ok

        async def work(child, claim):
            if claim.block_index == 1 and "compute" not in self.jobs:
                await self.admit("compute", claim, child, 110)
            if claim.block_index == 3 and self.crash_claim is None:
                self.crash_claim = claim
            return await exchange(child, claim)

        async def checkpoint(claim, fingerprint, result):
            if claim.block_index == 2 and "checkpoint" not in self.jobs:
                await self.admit("checkpoint", claim, w.process, 300)
            before = time.time_ns()
            await complete(claim, fingerprint, result)
            if result["complete"]:
                self.final_claim = claim
            self.rec["commits"].append(dict(block=claim.block_index, generation=claim.generation,
                                      start_ns=before, committed_ns=time.time_ns(), pid=w.process.pid))

        async def at_insert(db, row, result):
            # Called after the real INSERT and before projection update. Only
            # this controlled test briefly pauses a pending transaction. No
            # session UPDATE, lease touch, time travel or synthetic checkpoint.
            cp = self.jobs.get("checkpoint")
            if cp and row.generation == cp["generation"]:
                cp["insert_return_ns"] = time.time_ns()
                await sleep_to(min(cp["insert_return_ns"] + 350_000_000, cp["deadline_ns"] + 15_000_000))
                cp["barrier_end_ns"] = time.time_ns()
            return await finish(db, row, result)

        async def on_start(claim, child):
            ok = await start(claim, child)
            if not ok:
                return False
            slots = d.host_group.sample()["active_processes"]
            assert slots == 1 and not any(item.process.returncode is None for item in d.active.values())
            self.rec["starts"].append(dict(block=claim.block_index, generation=claim.generation,
                utc_ns=time.time_ns(), pid=child.pid, slots=slots, attempts=claim.attempts))
            if (self.crash_claim is not None and claim.generation > self.crash_claim.generation
                    and "stale" not in self.rec):
                assert claim.block_index == self.crash_claim.block_index
                assert claim.continuation == self.crash_claim.continuation
                with pytest.raises(LostClaim):
                    await complete(self.crash_claim, "0"*64, {})
                with pytest.raises(LostClaim):
                    await w._retry(self.crash_claim, "QA_LATE_WRITER")
                self.rec["stale"] = dict(commit_rejected=True, retry_rejected=True, pid=child.pid,
                    generation=claim.generation, continuation_sha=wire_digest(claim.continuation))
            return True

        async def on_launch(lease):
            slots = d.host_group.sample()["active_processes"]
            assert slots == 0 and not d.active and w.process is None
            await launch(lease)
            self.rec["combat_handoffs"].append(dict(job=lease.job_id, before=slots,
                  after=d.host_group.sample()["active_processes"], utc_ns=time.time_ns()))

        self.patch.setattr(training_worker, "create_worker_process", create)
        self.patch.setattr(w, "_warm", prepare)
        self.patch.setattr(w, "_exchange", work)
        self.patch.setattr(w, "_complete", checkpoint)
        self.patch.setattr(w, "_start", on_start)
        self.patch.setattr(hero_training, "finish_block", at_insert)
        self.patch.setattr(d, "_launch", on_launch)

    async def verify(self):
        d = self.dispatcher
        assert self.final_claim is not None
        with pytest.raises(LostClaim):
            await self.worker._retry(self.final_claim,"QA_LOST_ACK")
        with pytest.raises(LostClaim):
            await self.worker._complete(self.final_claim,"0"*64,{})
        self.rec["duplicate_terminal_rejected"] = True
        assert list(self.jobs) == ["cold", "compute", "checkpoint"]
        assert len(d.history) == len(self.rec["combat_handoffs"]) == 3
        assert all(r["after"] == 1 for r in self.rec["combat_handoffs"])
        assert [x["block"] for x in self.rec["commits"]] == list(range(40))
        assert self.rec["crash"]["committed_blocks"] == 3
        assert self.rec["stale"]["generation"] == self.rec["crash"]["generation"] + 1
        assert self.rec["stale"]["pid"] != self.rec["crash"]["pid"]
        for phase, info in self.jobs.items():
            jid = info["enqueued"]["job_id"]
            row = await _row(jid)
            proc = next(x for x in d.history if x["job_id"] == jid)
            status = json.loads(proc["stdout"].splitlines()[-1])
            assert proc["returncode"] == 0 and status.get("committed")
            assert (row.state,row.generation,row.attempt_count,row.results,row.awards) == (
                "COMPLETED",1,1,1,2)
            assert row.lease >= row.eligible_at and row.started_at >= row.lease
            stamps = [r for r in self.rec["child"] if r["pid"] == info["practice_pid"]]
            deadline = info["deadline_ns"]
            resumed = next(start for start in self.rec["starts"]
                           if start["generation"] > info["generation"])
            # Post-run only: map the child's actual START return timestamp
            # with its own clock anchor. SQL started_at is pre-COMMIT.
            timing = status.get("metrics", {}).get("timing", {})
            anchor = timing.get("clock_anchor", {})
            phase_timing = timing.get("phases", {})
            start_tx = phase_timing.get("worker_start_transaction", {})
            if anchor and start_tx:
                commit = start_tx["last_end_ns"] + anchor["unix_time_ns"] - (
                    anchor["perf_before_ns"] + anchor["perf_after_ns"]) // 2
                info.update(eligible_to_start_commit_s=(commit-deadline)/NS,
                            clock_anchor=anchor, phases=phase_timing)
            info.update(sql=dict(row), exit=proc["returncode"], pid=proc["pid"],
                        native_s=proc["wall"], peak_bytes=max([0]+[r["rss"] for r in proc["samples"]]),
                        native_resources=proc["final_process_resources"], resume=resumed,
                        wait_after_match_s=(resumed["utc_ns"] / NS - row.finished_at.timestamp()),
                        combat_heartbeat_count=status.get("metrics",{}).get("timing",{}).get(
                            "phases",{}).get("worker_heartbeat_transaction",{}).get("count",0))
            assert 0 <= info["wait_after_match_s"] < self.worker.policy.lease_seconds
            if phase == "cold":
                begin = next(r["wall"] for r in stamps if r["phase"] == "isolate_begin")
                end = next((r["wall"] for r in stamps if r["phase"] == "isolate_complete"),
                           info["warm_return_ns"])
                assert not info["prepared"]
            elif phase == "compute":
                at = {x["phase"]:x for x in stamps if x["generation"] == info["generation"]}
                begin = at["compute_begin"]["wall"]
                end = at["compute_end"]["wall"]
                info["cpu_ns"] = at["compute_end"]["cpu"] - at["compute_begin"]["cpu"]
                assert info["cpu_ns"] > 0
            else:
                begin = info["insert_return_ns"]
                end = next(r["committed_ns"] for r in self.rec["commits"]
                           if r["generation"] == info["generation"])
                info["artificial_wait_s"] = (info["barrier_end_ns"] - begin) / NS
            info.update(window_begin_ns=begin, window_end_ns=end,
                        before_ms=(deadline-begin)/1e6, after_ms=(end-deadline)/1e6,
                        eligibility_inside=(begin < deadline < end))
        assert all(info["eligibility_inside"] for info in self.jobs.values())
        assert len(self.rec["starts"]) == 42  # 40 blocks + cold preemption + one crashed generation
        assert self.worker.metrics["blocks"] == 40
        assert self.worker.metrics["yields"] == self.worker.metrics["failures"] == 1


async def snapshot(case, rec):
    async with AsyncSessionLocal() as db:
        data = await db.scalar(text("select input_json from training_sessions where id=:sid"), case)
        blocks = (await db.execute(text("""select block_index,generation,result,output_digest
            from training_blocks where session_id=:sid order by block_index"""), case)).all()
        assert len(blocks) == data["protocol"]["blocks"] == 40
        prior = []
        rec["block_hashes"] = []
        for i, (index, gen, result, sha) in enumerate(blocks):
            assert index == i and result["next_block"] == i + 1
            assert prior == result["rows"][:len(prior)] and wire_digest(result) == sha
            prior = result["rows"]
            rec["block_hashes"].append([index, gen, sha])
        assert len(prior) == len(data["protocol"]["episodes"]) == 320
        assert digest(prior) == rec["final"]["report"]["evidence_digest"]
        artifact = (await db.execute(text(
            "select artifact,approved from hero_policy_versions where session_id=:sid"), case)).one()
        assert result["candidate"] == artifact.artifact
        assert artifact.approved == rec["final"]["report"]["promoted"]
        rec["hashes"] = dict(snapshot=digest(data["snapshot"]), protocol=digest(data["protocol"]),
            episodes=digest(prior), policy=digest(artifact.artifact), report=digest(rec["final"]["report"]),
            last_block=wire_digest(result))
        # Scope to this test's jobs and entitlement, not aggregate leftovers
        # from other fixtures if selected alongside the module's other case.
        summary = (await db.execute(text("""
            with mine as (select * from combat_execution_jobs
                 where job_id=ANY(cast(:jobs as varchar[])))
            select count(*) as jobs,
            count(*) filter (where state <> 'COMPLETED') as nonterminal,
            (select count(*) from battle_results where room_id in (select room_id from mine)) as results,
            (select count(*) from hero_progress_events where kind='duel' and
                effect_id in (select battle_uuid from mine)) as duel_effects,
            (select count(*) from training_sessions where owner_id=:uid) as lessons,
            (select count(*) from introductory_claims where state='CONSUMED' and account_id=:uid) as consumed,
            (select count(*) from hero_activity_claims where owner_id=:uid or
                (kind='room' and operation_id in (select cast(room_id as text) from mine))) as active_claims
            from mine"""), dict(uid=case["uid"],jobs=[j["enqueued"]["job_id"]
                     for j in rec["jobs"].values()]))).mappings().one()
        rec["totals"] = dict(summary)
        n = len(rec["jobs"])
        assert dict(summary) == dict(jobs=n,nonterminal=0,results=n,duel_effects=2*n,
                                     lessons=1,consumed=1,active_claims=0)


async def run_case(client, patch, db, mixed):
    policy = bench_policy()
    patch.setattr(settings, "ARENA_TRAINING_ENABLED", True)
    patch.setattr(settings, "ARENA_LEARNED_DODGE_ENABLED", True)
    url = db.bind.url
    target = DatabaseTarget(url.host, url.port, url.database, url.username)
    d = Dispatcher(database_url=url.render_as_string(hide_password=False),
                   database_target=target, policy=policy)
    rec = dict(test="controlled" if mixed else "uninterrupted", database=url.database,
               policy=policy.as_dict(), utc=datetime.now(timezone.utc).isoformat(),
               platform=platform.platform(), child=[], jobs={}, starts=[], commits=[], combat_handoffs=[])
    try:
        # Clock domain: both PostgreSQL and Windows children are on this host.
        # Record the observed skew bound, never reconfigure either clock.
        async with AsyncSessionLocal() as reader:
            before = time.time_ns()
            pg = await reader.scalar(text("select extract(epoch from clock_timestamp())::float8"))
            after = time.time_ns()
            rec["clock_sample_ns"] = [before,int(pg*NS),after]
            assert before - 1_000_000 <= int(pg*NS) <= after + 1_000_000
        await d.verify()
        assert d.training and d.policy.max_running == d.policy.max_heavy == 1
        rec["metrics"] = d.training.metrics
        case, accept = await fixed_admission(client)
        rec["actor_before"] = await actor_state(case)
        assert not rec["actor_before"]["balance"] and not rec["actor_before"]["reserved"]
        if mixed:
            observer = Pressure(d,client,patch,rec)
            observer.attach()
        start = time.perf_counter()
        await d.run_until_idle()
        rec["wall_s"] = time.perf_counter() - start
        rec["actor_after"] = await actor_state(case)
        assert rec["actor_before"] == rec["actor_after"]
        now = await lesson_state(case)
        rec["final"] = dict(now)
        assert now.state == "COMPLETED" and now.quota == "CONSUMED" and now.receipt == "DELIVERED"
        assert now.deliveries == now.effects == 1 and now.mastery == now.report["mastery"] > 0
        assert now.xp == now.claims == now.holds == now.postings == now.failures == 0
        assert (await accept())["id"] == case["sid"] and await lesson_state(case) == now
        rec["intent_replay"] = True
        assert not d.active and not d.pending and not d.training.active
        assert d.host_group.sample()["active_processes"] == 0
        rec["checks"] = await checks()
        await snapshot(case,rec)
        if mixed:
            await observer.verify()
            assert await lesson_state(case) == now
        else:
            assert now.generation == now.blocks == 40 and d.training.metrics["failures"] == 0
        rec["passed"] = True
    finally:
        await d.shutdown()
        rec["stopped"] = d.closed and not d.active and d.training is not None and d.training.process is None
        rec["finished"] = datetime.now(timezone.utc).isoformat()
        evidence(rec["test"],rec)


async def test_zero_balance_control(async_session, test_client, monkeypatch):
    await run_case(test_client,monkeypatch,async_session,False)


async def test_one_lesson_import_compute_checkpoint_and_crash(async_session, test_client, monkeypatch):
    await run_case(test_client,monkeypatch,async_session,True)
