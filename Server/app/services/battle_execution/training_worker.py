"""Fenced, cooperative practice blocks under the same budget as Arena and Raid."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import platform
import site
import subprocess
import sys
import time
from uuid import uuid4

import psutil
from sqlalchemy import text

from .process_group import JobGroup
from .subprocess_transport import create_worker_process
from .training_compute import MAX_FRAME, canonical, digest

LOG = logging.getLogger(__name__)
HOST = platform.node().casefold()
TERMINAL = ("COMPLETED", "FAILED", "CANCELLED")
YIELDED = "PRACTICE_YIELDED_TO_MATCH"


class LostClaim(Exception):
    """Retry discovery only. Never publish or compensate for a different attempt."""


async def _one(db, statement, params=None):
    return (await db.execute(text(statement), params or {})).mappings().one_or_none()


async def _installed(db):
    return await db.scalar(text("SELECT to_regclass('public.training_sessions') IS NOT NULL"))


async def _priority(db, current=None):
    # A busy stream of combat gets the first slots but cannot preempt an
    # already-started practice block or starve an accepted session forever.
    return bool(await db.scalar(text("""
        SELECT EXISTS (
            SELECT 1 FROM training_sessions t
            WHERE ((CAST(:current AS varchar) IS NULL AND t.state='QUEUED') OR t.id=:current)
              AND t.queued_at<=clock_timestamp()-interval '30 seconds'
              AND EXISTS (SELECT 1 FROM combat_execution_attempts a
                          WHERE a.started_at>=t.queued_at OFFSET 2 LIMIT 1))
    """), {"current":current}))


async def training_turn(db):
    """Called under the combat budget row lock before selecting a combat job."""
    if not await _installed(db):
        return False
    return bool(await db.scalar(text(
        "SELECT EXISTS(SELECT 1 FROM training_sessions WHERE state IN ('LEASED','RUNNING'))"
    ))) or await _priority(db)


def _identity(claim):
    return {key: claim[key] for key in ("id", "generation", "attempt_id", "worker_id")}


async def _lock(db, claim, *, recovery=False):
    row = await _one(db, "SELECT * FROM training_sessions WHERE id=:id FOR UPDATE", {"id":claim["id"]})
    if not row or _identity(row) != _identity(claim) or row["state"] not in ("LEASED", "RUNNING"):
        raise LostClaim("TRAINING_ATTEMPT_CONFLICT")
    now = await db.scalar(text("SELECT clock_timestamp()"))
    if (row["lease_expires_at"] <= now) != recovery:
        raise LostClaim("TRAINING_LEASE_CHANGED")
    if recovery and any(row[key] != claim[key] for key in
                        ("state", "process_pid", "process_created_at", "process_host")):
        raise LostClaim("TRAINING_PROCESS_CHANGED")
    await db.execute(text("SELECT set_config('arena.training_fence',:fence,true)"),
                     {"fence":json.dumps({**_identity(row),"recovery":recovery})})
    return row


async def lock_prestart_cancel(db, row):
    """Linearize withdrawal with first START. An expired lease needs recovery."""
    current = await _lock(db,row)
    if current["state"] != "LEASED" or current["first_started_at"] is not None:
        raise LostClaim("TRAINING_CANCELLATION_CLOSED")
    return current


def _stopped(row):
    # LEASED has not committed a child identity yet. The parent cannot send
    # learner data until RUNNING+PID commit. Never signal a PID loaded from SQL.
    if row["state"] == "LEASED" and row["process_pid"] is None:
        return True
    if row["process_host"] != HOST or not row["process_pid"] or not row["process_created_at"]:
        return False
    try:
        process = psutil.Process(row["process_pid"])
        actual = datetime.fromtimestamp(process.create_time(), timezone.utc)
        return actual != row["process_created_at"] or not process.is_running()
    except psutil.NoSuchProcess:
        return True
    except (psutil.Error, OSError):
        return False


async def _drain(stream):
    while await stream.read(65536):
        pass


async def _frame(stream):
    # The Windows selector-loop transport supports read(), not readline().
    body = bytearray()
    while len(body) < MAX_FRAME:
        data = await stream.read(min(65536, MAX_FRAME - len(body)))
        if not data:
            raise EOFError("Practice child exited")
        body.extend(data)
        if b"\n" in data:
            if not body.endswith(b"\n") or body.count(b"\n") != 1:
                raise ValueError("Invalid practice frame")
            return json.loads(body)
    raise ValueError("Oversized practice frame")


class TrainingWorker:
    def __init__(self, sessions, owner, policy, *, host_group=None, owner_group=None, wakeup=None):
        self.sessions, self.owner, self.policy = sessions, owner, policy
        self.host_group, self.owner_group = host_group, owner_group
        self.wakeup = wakeup
        self.task = self.process = self.monitor = self.stderr = None
        self.prepared = False
        self.closed = False
        self.next_poll = 0.0
        self.metrics = dict(claims=0, blocks=0, failures=0, recoveries=0, heartbeats=0, launches=0,
                            peak_rss=0, cpu_s=0.0, max_block_s=0.0, max_queue_s=0.0, last_pid=None,
                            yields=0, spawn_s=0.0, imports_s=0.0, compute_s=0.0, ipc_s=0.0,
                            checkpoint_s=0.0, start_s=0.0, cold_wall_s=0.0)

    @property
    def active(self):
        return self.task is not None

    async def has_work(self):
        async with self.sessions() as db:
            return bool(await db.scalar(text(
                "SELECT EXISTS(SELECT 1 FROM training_sessions WHERE state IN ('QUEUED','LEASED','RUNNING'))"
            )))

    async def _claim(self):
        async with self.sessions() as db, db.begin():
            # Never wait behind a lengthy combat transaction on the API's
            # supervision path. A single worker owns one block, not a lesson.
            if not await db.scalar(text("SELECT id FROM combat_execution_budget WHERE id=1 FOR UPDATE SKIP LOCKED")):
                return None
            if await db.scalar(text("""
                SELECT EXISTS(SELECT 1 FROM training_sessions WHERE state IN ('LEASED','RUNNING'))
                    OR EXISTS(SELECT 1 FROM combat_execution_jobs WHERE state IN ('LEASED','RUNNING','RESULT_READY'))
            """)):
                return None
            # Do not cold-start a process that cannot finish importing before
            # an already scheduled match. Also leave room for a warm block.
            lead = 2 if self.prepared else 20
            if await db.scalar(text("""
                SELECT EXISTS(SELECT 1 FROM combat_execution_jobs WHERE state IN ('QUEUED','RETRY_PENDING')
                              AND eligible_at<=clock_timestamp()+make_interval(secs=>:lead))
            """),{"lead":float(lead)}) and not await _priority(db):
                return None
            # PostgreSQL enforces one unfinished session per account. Returning
            # to the tail after each block yields round-robin fairness.
            return await _one(db, """
                UPDATE training_sessions SET state='LEASED',generation=generation+1,attempts=attempts+1,
                       attempt_id=:attempt,worker_id=:worker,heartbeat_at=clock_timestamp(),
                       lease_expires_at=clock_timestamp()+make_interval(secs=>:duration)
                WHERE id=(SELECT id FROM training_sessions WHERE state='QUEUED'
                          ORDER BY queued_at,id LIMIT 1 FOR UPDATE SKIP LOCKED)
                RETURNING *,EXTRACT(epoch FROM clock_timestamp()-queued_at) AS wait_s
            """, dict(attempt=str(uuid4()),worker=self.owner,duration=float(self.policy.lease_seconds)))

    async def _child(self):
        if self.process is not None and self.process.returncode is None:
            return self.process
        await self._stop()
        # Launch the same Python as the combat supervisor. Use only its trusted
        # site roots; do not inherit database credentials, tokens or user paths.
        sites = getattr(sys, "_arena_execution_dependency_sites", site.getsitepackages())
        bootstrap = ("import sys,site,runpy;[site.addsitedir(p) for p in " + repr(sites) +
                     "];runpy.run_path(sys.argv[1],run_name='__main__')")
        command = [getattr(sys, "_base_executable", sys.executable), "-I", "-B", "-S", "-c",
                   bootstrap, str(Path(__file__).with_name("training_compute.py").resolve())]
        env = {k:v for k,v in os.environ.items() if k.upper() in
               {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "SYSTEMDRIVE", "COMSPEC"}}
        self.monitor = JobGroup(max_processes=1)
        try:
            child = await create_worker_process(*command, env=env,
                creationflags=subprocess.DETACHED_PROCESS if sys.platform=="win32" else 0)
            self.process = child
            self.stderr = asyncio.create_task(_drain(child.stderr))
            if self.host_group:
                self.host_group.assign(child.pid,capacity_backpressure=True)
            if self.owner_group:
                self.owner_group.assign(child.pid)
            self.monitor.assign(child.pid)
            self.metrics["launches"] += 1
            self.metrics["last_pid"] = child.pid
            return child
        except BaseException:
            await self._stop()
            raise

    async def _stop(self):
        child, monitor, stderr = self.process, self.monitor, self.stderr
        self.prepared = False
        self.process = self.monitor = self.stderr = None
        try:
            if child is None:
                return
            if child.returncode is None:
                try:
                    child.kill()  # only this launch handle, never from a saved PID
                except ProcessLookupError:
                    pass
            child.stdin.close()
            await asyncio.gather(child.wait(), _drain(child.stdout), stderr, return_exceptions=True)
        finally:
            if monitor is not None:
                monitor.close()

    async def _start(self, claim, child):
        from app.services.hero_training import start_block, fail_lesson
        birth = datetime.fromtimestamp(psutil.Process(child.pid).create_time(), timezone.utc)
        async with self.sessions() as db, db.begin():
            row = await _lock(db, claim)
            if row["state"] != "LEASED":
                raise LostClaim("TRAINING_ALREADY_STARTED")
            now = await db.scalar(text("SELECT clock_timestamp()"))
            if (now-row["created_at"]).total_seconds() >= self.policy.max_job_age_seconds:
                await fail_lesson(db,row,"TRAINING_AGE_EXHAUSTED")
                return False
            if not await start_block(db,row):
                return False
            await db.execute(text("""
                UPDATE training_sessions SET state='RUNNING',started_at=clock_timestamp(),
                    first_started_at=COALESCE(first_started_at,clock_timestamp()),process_host=:host,
                    process_pid=:pid,process_created_at=:birth,heartbeat_at=clock_timestamp(),
                    lease_expires_at=clock_timestamp()+make_interval(secs=>:duration) WHERE id=:id
            """), dict(host=HOST,pid=child.pid,birth=birth,duration=float(self.policy.lease_seconds),id=row["id"]))
        return True

    async def _heartbeat(self, claim):
        async with self.sessions() as db, db.begin():
            row = await _lock(db,claim)
            if row["state"] != "RUNNING":
                raise LostClaim("TRAINING_NOT_RUNNING")
            await db.execute(text("""UPDATE training_sessions SET heartbeat_at=clock_timestamp(),
                lease_expires_at=clock_timestamp()+make_interval(secs=>:duration) WHERE id=:id"""),
                dict(id=row["id"],duration=float(self.policy.lease_seconds)))
        self.metrics["heartbeats"] += 1

    async def _exchange(self, child, claim):
        block, payload = claim["block_index"], claim["input_json"]
        blocks = payload["protocol"]["blocks"]
        if type(blocks) is not int or not 0 <= block < blocks <= 128:
            raise ValueError("TRAINING_BLOCK_LIMIT")
        request = {k:claim[k] for k in ("id","hero_id","generation","attempt_id","block_index","continuation")}
        request["input"] = {k:payload[k] for k in ("snapshot","protocol")}
        fingerprint = digest(request)
        wire = canonical({**request,"input_digest":fingerprint}) + b"\n"
        if len(wire) > MAX_FRAME:
            raise ValueError("TRAINING_INPUT_SIZE")
        child.stdin.write(wire)
        await child.stdin.drain()
        reply = await _frame(child.stdout)
        if not isinstance(reply,dict) or reply.get("input_digest") != fingerprint:
            raise ValueError("TRAINING_BINDING")
        if reply.get("error"):
            raise ValueError("COMPUTE_" + str(reply["error"])[:40])
        result = reply["result"]
        if (not isinstance(result,dict) or digest(result) != reply["output_digest"]
                or type(result.get("complete")) is not bool
                or type(result.get("next_block")) is not int or result["next_block"] != block + 1
                or not result["complete"] and block + 1 >= blocks):
            raise ValueError("TRAINING_CONTINUATION_INVALID")
        self.metrics["cpu_s"] += float(reply["cpu_s"])
        self.metrics["compute_s"] += float(reply["compute_s"])
        return fingerprint,result

    async def _match_due(self, claim):
        # A new match may arrive *after* claim. A bounded turn for a
        # repeatedly deferred lesson preserves the original starvation rule.
        async with self.sessions() as db:
            return bool(await db.scalar(text("""
                SELECT EXISTS(SELECT 1 FROM combat_execution_jobs WHERE state IN ('QUEUED','RETRY_PENDING')
                  AND eligible_at<=clock_timestamp()+interval '1 second')
            """))) and not await _priority(db,claim["id"])

    async def _yield_slot(self, claim):
        # No input has been sent yet. Stop only our own handle, then release
        # under the original fence. Do not lose the place in the fairness
        # queue or consume a simulation retry for work which never started.
        await self._stop()
        async with self.sessions() as db,db.begin():
            row=await _lock(db,claim)
            await db.execute(text("""UPDATE training_sessions SET state='QUEUED',
                attempts=attempts-1, last_error=:reason,attempt_id=NULL,worker_id=NULL,
                started_at=NULL,heartbeat_at=NULL,lease_expires_at=NULL,process_pid=NULL,
                process_host=NULL,process_created_at=NULL WHERE id=:id"""),
                {"id":row.id,"reason":YIELDED})
        self.metrics["yields"] += 1

    async def _warm(self, child, claim, started):
        """Cancellable import barrier. No episode or private input to replay."""
        begin = time.monotonic()
        child.stdin.write(b'{"prepare":1}\n')
        await child.stdin.drain()
        pending = asyncio.create_task(_frame(child.stdout))
        renew = begin + self.policy.heartbeat_seconds
        try:
            while not pending.done():
                done,_ = await asyncio.wait((pending,),timeout=0.4)
                self._measure()
                if time.monotonic()-started >= self.policy.max_runtime_seconds:
                    raise TimeoutError("TRAINING_IMPORT_LIMIT")
                if time.monotonic() >= renew:
                    await self._heartbeat(claim)
                    renew=time.monotonic()+self.policy.heartbeat_seconds
                if not done and await self._match_due(claim):
                    return False
            ready = await pending
            if ready.get("prepared") != 1:
                raise ValueError("TRAINING_IMPORT_FAILED")
            self.prepared=True
            self.metrics["imports_s"] += float(ready["imports_s"])
            self.metrics["cpu_s"] += float(ready["cpu_s"])
            return True
        finally:
            if not pending.done():
                pending.cancel()
                await asyncio.gather(pending,return_exceptions=True)
            self.metrics["cold_wall_s"] += time.monotonic()-begin

    async def _complete(self, claim, fingerprint, result):
        from app.services.hero_training import finish_block
        async with self.sessions() as db, db.begin():
            row = await _lock(db,claim)
            if row["state"] != "RUNNING":
                raise LostClaim("TRAINING_NOT_RUNNING")
            body = canonical(result).decode("ascii")
            await db.execute(text("""INSERT INTO training_blocks(session_id,block_index,generation,
                attempt_id,input_digest,output_digest,result) VALUES(:id,:block_index,:generation,
                :attempt_id,:fp,:out,cast(:body AS jsonb))"""),{**row,"fp":fingerprint,"out":digest(result),"body":body})
            terminal = await finish_block(db,row,result)
            if not terminal:
                if result["complete"]:
                    raise RuntimeError("TRAINING_FINALITY_REQUIRED")
                await db.execute(text("""UPDATE training_sessions SET state='QUEUED',
                    queued_at=clock_timestamp(),block_index=block_index+1,attempts=0,last_error=NULL,
                    continuation=cast(:body AS jsonb),started_at=NULL,worker_id=NULL,attempt_id=NULL,
                    process_pid=NULL,process_host=NULL,process_created_at=NULL,heartbeat_at=NULL,
                    lease_expires_at=NULL WHERE id=:id"""),{"id":row["id"],"body":body})
        self.metrics["blocks"] += 1

    async def _retry(self, claim, reason, *, recovery=False):
        async with self.sessions() as db, db.begin():
            row = await _lock(db,claim,recovery=recovery)
            if await db.scalar(text("""SELECT 1 FROM training_blocks
                                      WHERE session_id=:id AND generation=:gen"""),
                               {"id":row["id"],"gen":row["generation"]}):
                raise LostClaim("TRAINING_BLOCK_ALREADY_PUBLISHED")
            if row["attempts"] >= min(3,self.policy.max_attempts):
                from app.services.hero_training import fail_lesson
                await fail_lesson(db,row,reason)
            else:
                await db.execute(text("""UPDATE training_sessions SET state='QUEUED',queued_at=clock_timestamp(),
                    last_error=:reason,attempt_id=NULL,worker_id=NULL,started_at=NULL,heartbeat_at=NULL,
                    lease_expires_at=NULL,process_pid=NULL,process_host=NULL,process_created_at=NULL
                    WHERE id=:id"""),{"id":row["id"],"reason":reason})

    async def recover(self):
        async with self.sessions() as db:
            row = await _one(db,"""SELECT * FROM training_sessions WHERE state IN ('LEASED','RUNNING')
                AND lease_expires_at<=clock_timestamp() ORDER BY lease_expires_at,id LIMIT 1""")
        if row is None or not await asyncio.to_thread(_stopped,row):
            return False
        try:
            await self._retry(row,"TRAINING_LEASE_EXPIRED",recovery=True)
        except LostClaim:
            return False
        self.metrics["recoveries"] += 1
        return True

    async def _work(self, claim):
        start = time.monotonic()
        exchange = None
        try:
            if await self._match_due(claim):
                await self._yield_slot(claim)
                return
            before=time.monotonic()
            child = await self._child()
            self.metrics["spawn_s"] += time.monotonic()-before
            before=time.monotonic()
            if not await self._start(claim,child):
                return
            self.metrics["start_s"] += time.monotonic()-before
            if not self.prepared:
                if not await self._warm(child,claim,start) or await self._match_due(claim):
                    await self._yield_slot(claim)
                    return
            before=time.monotonic()
            previous_compute=self.metrics["compute_s"]
            exchange = asyncio.create_task(self._exchange(child,claim))
            while not exchange.done():
                done,_ = await asyncio.wait((exchange,),timeout=self.policy.heartbeat_seconds)
                if done:
                    break
                self._measure()
                if time.monotonic()-start >= self.policy.max_runtime_seconds:
                    raise TimeoutError("TRAINING_RESOURCE_LIMIT")
                await self._heartbeat(claim)
            fp,result = await exchange
            self.metrics["ipc_s"] += max(0,time.monotonic()-before-(self.metrics["compute_s"]-previous_compute))
            self._measure()
            if time.monotonic()-start >= self.policy.max_runtime_seconds:
                raise TimeoutError("TRAINING_RUNTIME_LIMIT")
            before=time.monotonic()
            await self._complete(claim,fp,result)
            self.metrics["checkpoint_s"] += time.monotonic()-before
        except asyncio.CancelledError:
            await self._stop()
            raise  # durable claim is resolved by normal lease recovery
        except LostClaim:
            await self._stop()
        except Exception as error:
            self.metrics["failures"] += 1
            code = "TRAINING_" + type(error).__name__.upper()
            if isinstance(error,ValueError) and str(error).startswith("COMPUTE_"):
                code = str(error)
            LOG.warning("Practice worker failure: %s generation=%d",code,claim["generation"])
            await self._stop()
            try:
                await self._retry(claim,code)
            except LostClaim:
                pass  # a committed block or successor is already authoritative
        finally:
            self.metrics["max_block_s"] = max(self.metrics["max_block_s"],time.monotonic()-start)
            if exchange is not None:
                if not exchange.done():
                    exchange.cancel()
                await asyncio.gather(exchange,return_exceptions=True)

    def _measure(self):
        rss = self.monitor.sample()["rss"]
        self.metrics["peak_rss"] = max(self.metrics["peak_rss"],rss)
        if rss > self.policy.max_worker_rss_bytes:
            raise MemoryError("TRAINING_MEMORY_BUDGET")

    async def tick(self):
        if self.closed:
            return
        if self.task is not None:
            if not self.task.done():
                return
            task,self.task = self.task,None
            await task
        elif time.monotonic() < self.next_poll:
            return
        self.next_poll = time.monotonic() + 0.5
        await self.recover()
        if self.process is None and self.host_group and (
                self.host_group.sample()["active_processes"] >= self.policy.max_running):
            return
        claim = await self._claim()
        if claim:
            self.metrics["claims"] += 1
            self.metrics["max_queue_s"] = max(self.metrics["max_queue_s"],float(claim["wait_s"]))
            self.task = asyncio.create_task(self._work(claim))
            if self.wakeup:
                self.task.add_done_callback(lambda _:self.wakeup("practice_block"))
        elif self.process is not None:
            await self._stop()  # an idle process must never occupy an Arena slot
            if self.wakeup:
                self.wakeup("capacity")

    async def shutdown(self):
        self.closed = True
        if self.task is not None:
            if not self.task.done():
                self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
            self.task = None
        await self._stop()
