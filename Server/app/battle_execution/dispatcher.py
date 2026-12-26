"""Bounded process supervisor. PostgreSQL owns admission, leases and finality."""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import subprocess
import sys
import site
import time
from uuid import uuid4

from .contract import ExecutionError, ExecutionPolicy, source_identity, checksum
from .database import DatabaseTarget, session_factory, verify_database
from .process_group import JobGroup
from .execution_timing import observed, safe_collector, safe_stamp


async def _bounded_output(process):
    async def drain(stream):
        retained = bytearray()
        while data := await stream.read(8192):
            if len(retained) < 65536:
                retained.extend(data[:65536 - len(retained)])
        return bytes(retained)
    output = await asyncio.gather(drain(process.stdout), drain(process.stderr))
    await process.wait()
    return output


def isolated_python_command(*, module=None, script=None, arguments=()):
    """Launch the real interpreter, not the Windows venv redirector.

    Load this environment's explicit site directories; installed dependencies
    stay the same. This closes the pre-assignment launcher/descendant race.
    """
    if (module is None) == (script is None):
        raise ValueError("Choose exactly one Python entry point")
    # A dispatcher may itself have been launched through this bootstrap. Its
    # base interpreter prefix then differs from the original virtualenv; carry
    # the already selected dependency roots through nested launches unchanged.
    dependency_sites = getattr(sys, "_arena_execution_dependency_sites", site.getsitepackages())
    bootstrap = ("import sys,site,runpy;"
        + "sys._arena_execution_dependency_sites=" + repr(dependency_sites) + ";"
        + "[site.addsitedir(p) for p in sys._arena_execution_dependency_sites];"
        + "mode,target=sys.argv[1:3];sys.argv=sys.argv[2:];"
        + "runpy.run_module(target,run_name='__main__') if mode=='module' else runpy.run_path(target,run_name='__main__')")
    return [getattr(sys, "_base_executable", sys.executable), "-S", "-c", bootstrap,
            "module" if module else "script", module or str(script), *arguments]


def fenced_worker_command():
    """Trusted launcher verifies private source manifest before any app import."""
    from .worker_bootstrap import BOOTSTRAP
    dependency_sites = getattr(sys, "_arena_execution_dependency_sites", site.getsitepackages())
    setup = ("import sys,site;"
        + "sys._arena_execution_dependency_sites=" + repr(dependency_sites) + ";"
        + "[site.addsitedir(p) for p in sys._arena_execution_dependency_sites];\n")
    return [getattr(sys, "_base_executable", sys.executable), "-S", "-c", setup + BOOTSTRAP,
            str(Path(__file__).resolve().parents[2])]


@dataclass
class ActiveProcess:
    process: object
    lease: object
    started: float
    reader: object
    monitor: object
    samples: list = field(default_factory=list)
    termination_reason: str | None = None


@dataclass
class PendingLaunch:
    """Claimed but never started: retain the same fence during native pressure."""
    lease: object
    started: float
    retry_at: float
    renew_at: float


class Dispatcher:
    def __init__(self, *, database_url: str, database_target: DatabaseTarget, policy: ExecutionPolicy,
                 worker_command=None, planning_sweep=None, planning_publisher=None, outbox_publisher=None,
                 scheduling_policy=None, expected_data_directory=None, progress_publisher=None):
        if not policy.enabled:
            raise ExecutionError("EXECUTION_DISABLED")
        from .scheduling import EventDrivenScheduling, SchedulingPolicy
        if scheduling_policy is not None and not isinstance(scheduling_policy, SchedulingPolicy):
            raise ExecutionError("INVALID_SCHEDULING_POLICY", "expected SchedulingPolicy")
        self.policy, self.database_url, self.target = policy, database_url, database_target
        self.engine, self.sessions = session_factory(database_url, database_target)
        self.identity = source_identity()
        self.owner = "dispatcher:" + str(uuid4())
        self.active = {}
        self.pending = {}
        self.training = None
        self.launch_events = []
        self.history = []
        self.closed = False
        self.worker_command = worker_command or fenced_worker_command()
        self.planning_sweep, self.outbox_publisher = planning_sweep, outbox_publisher
        self.planning_publisher = planning_publisher
        self.progress_publisher = progress_publisher
        self.scheduler = (EventDrivenScheduling(self, scheduling_policy,
            expected_data_directory=expected_data_directory)
            if scheduling_policy is not None and scheduling_policy.enabled else None)
        self.telemetry = []
        self.timing = safe_collector()
        self.claim_timings = []
        self.launch_timings = []
        # A real interpreter occupies one host slot; its descendants also count.
        self.host_group = JobGroup(name="Local\\ArenaExecution_" + checksum(database_target.as_dict()),
                                   max_processes=policy.max_running)
        self.owner_group = JobGroup()

    async def verify(self):
        from .store import ExecutionStore
        async with self.sessions() as session:
            await verify_database(session, self.target)
            await ExecutionStore(session, self.policy).ensure_schema()
            if self.scheduler is not None:
                from sqlalchemy import text
                from .notifications import SUPPORTED_SCHEMA_REVISIONS
                revisions = list((await session.scalars(text("SELECT version_num FROM alembic_version"))).all())
                if len(revisions) != 1 or revisions[0] not in SUPPORTED_SCHEMA_REVISIONS:
                    raise ExecutionError("EXECUTION_SCHEMA_UNAVAILABLE", "event scheduling requires notification migration")
            # Admission is optional. Persisted lessons still need a dispatcher
            # after an operator disables new offers; older schemas have no lane.
            if self.training is None:
                from sqlalchemy import text
                from app.core.config import settings
                enabled = getattr(settings, "ARENA_TRAINING_ENABLED", False)
                installed = await session.scalar(text(
                    "SELECT to_regclass('public.training_sessions') IS NOT NULL"))
                if enabled and not installed:
                    raise ExecutionError("EXECUTION_SCHEMA_UNAVAILABLE", "training schema required")
                if installed and (enabled or await session.scalar(text(
                        "SELECT EXISTS(SELECT 1 FROM training_sessions "
                        "WHERE state IN ('QUEUED','LEASED','RUNNING'))"))):
                    from .training_worker import TrainingWorker
                    self.training = TrainingWorker(self.sessions, self.owner, self.policy,
                        host_group=self.host_group, owner_group=self.owner_group, wakeup=self.wakeup)

    def wakeup(self, reason="local_commit"):
        """Hint only; callers signal after their transaction has committed."""
        if self.scheduler is not None:
            self.scheduler.wakeup(reason)

    async def wait_for_work(self, *, legacy_poll_seconds=0.25):
        if self.scheduler is not None:
            await self.scheduler.wait()
        else:
            await asyncio.sleep(legacy_poll_seconds)

    async def _store(self, method, *args, **kwargs):
        from .store import ExecutionStore
        started = safe_stamp() if method == "claim" else None
        with observed(getattr(self, "timing", None) if method == "claim" else None, "dispatch_claim_transaction"):
            async with self.sessions() as session:
                async with session.begin():
                    result = await getattr(ExecutionStore(session, self.policy), method)(*args, **kwargs)
        # A returned lease is observed only after the existing transaction has
        # committed. These private timestamps never grant or extend authority.
        if method == "claim" and result is not None:
            try:
                self.claim_timings.append({"job_id": result.job_id, "generation": result.generation,
                    "begin_observed": started, "commit_return_observed": safe_stamp()})
                self.claim_timings[:] = self.claim_timings[-512:]
            except Exception:
                pass
        return result

    async def _launch(self, lease):
        env = dict(os.environ)
        server = str(Path(__file__).resolve().parents[3])
        env["PYTHONPATH"] = server
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # No application modules are imported in the child before explicit input.
        group = JobGroup(max_processes=2)
        launch_timing = safe_collector()
        try:
            with observed(launch_timing, "dispatch_process_creation"):
                from .subprocess_transport import create_worker_process
                process = await create_worker_process(*self.worker_command, env=env,
                    # DETACHED_PROCESS supplies no console at all. CREATE_NO_WINDOW
                    # still creates a conhost helper outside the active-process cap.
                    creationflags=subprocess.DETACHED_PROCESS if sys.platform == "win32" else 0)
        except BaseException:
            group.close()
            raise
        reader = asyncio.create_task(_bounded_output(process))
        try:
            # Assign BEFORE supplying input: an unassigned child cannot start a
            # combat. Nested owner closure kills descendants on dispatcher death.
            with observed(launch_timing, "dispatch_containment"):
                self.host_group.assign(process.pid, capacity_backpressure=True)
                self.owner_group.assign(process.pid)
                group.assign(process.pid)
            config = {"database_url": self.database_url, "database_target": self.target.as_dict(),
                      "policy": asdict(self.policy), "lease": asdict(lease),
                      "source_identity": self.identity}
            process.stdin.write(json.dumps(config).encode("utf8") + b"\n")
            with observed(launch_timing, "dispatch_private_input_drain"):
                if self.scheduler is not None:
                    # A future larger private manifest must not block this pending
                    # lease's renewal indefinitely. Failure uses the same owned
                    # process cleanup and fenced retry path as other start errors.
                    try:
                        await asyncio.wait_for(process.stdin.drain(), timeout=self.policy.heartbeat_seconds)
                    except asyncio.TimeoutError as exc:
                        raise ExecutionError("WORKER_START_HANDSHAKE_TIMEOUT") from exc
                else:
                    await process.stdin.drain()
            process.stdin.close()
            self.active[lease.job_id] = ActiveProcess(process, lease, time.monotonic(), reader, group)
        except BaseException:
            group.kill()
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass  # A failed native association may already have killed it.
            await process.wait()
            await reader
            group.close()
            raise
        finally:
            try:
                self.launch_timings.append({"job_id": lease.job_id, "generation": lease.generation,
                    "pid": process.pid, "timing": launch_timing.export() if launch_timing else None})
                self.launch_timings[:] = self.launch_timings[-512:]
            except Exception:
                pass

    def _launch_event(self, lease, code):
        self.launch_events.append({"job_id": lease.job_id, "generation": lease.generation,
                                   "code": code, "monotonic": time.monotonic()})
        self.launch_events[:] = self.launch_events[-512:]

    async def _retry_pending(self):
        for job_id, item in list(self.pending.items()):
            now = time.monotonic()
            # A native slot is not a new execution attempt. Bound this wait by
            # the declared runtime since claim; DB job-age/lease checks still
            # apply to every renewal and any eventual terminal mutation.
            if now - item.started >= self.policy.max_runtime_seconds:
                del self.pending[job_id]
                self._launch_event(item.lease, "WORKER_START_CAPACITY_TIMEOUT")
                try:
                    await self._store("fail", item.lease, "WORKER_START_CAPACITY_TIMEOUT", retryable=False)
                except Exception:
                    pass  # Lost/expired authority is left to the DB reaper.
                continue
            if now >= item.renew_at:
                try:
                    await self._store("heartbeat", item.lease)
                except Exception as exc:
                    # Never launch after an unconfirmed renewal. Keep the
                    # durable lease untouched for normal expiry/recovery.
                    del self.pending[job_id]
                    self._launch_event(item.lease, getattr(exc, "code", "PENDING_LEASE_RENEWAL_FAILED"))
                    continue
                item.renew_at = time.monotonic() + self.policy.heartbeat_seconds
            if now < item.retry_at or self.host_group.sample()["active_processes"] >= self.policy.max_running:
                continue
            try:
                await self._launch(item.lease)
            except ExecutionError as exc:
                if exc.code == "EXECUTION_HOST_CAPACITY_BUSY":
                    item.retry_at = time.monotonic() + 0.25
                    self._launch_event(item.lease, exc.code)
                    continue
                del self.pending[job_id]
                await self._store("fail", item.lease, "WORKER_START_FAILED", retryable=True)
                raise
            except Exception as exc:
                del self.pending[job_id]
                from .diagnostics import report_launch_failure
                report_launch_failure(item.lease, exc)
                await self._store("fail", item.lease, "WORKER_START_FAILED", retryable=True)
                raise
            else:
                del self.pending[job_id]
                self._launch_event(item.lease, "PENDING_WORKER_STARTED")

    async def _supervise_active(self, *, deferred_failure=None):
        for job_id, item in list(self.active.items()):
            sample = item.monitor.sample()
            if sample:
                item.samples.append(sample)
                if len(item.samples) > 8192:
                    del item.samples[0]
            if item.process.returncode is not None:
                if deferred_failure is not None and not item.reader.done():
                    # The worker exited; its owned descendants cannot perform
                    # further authorized work. Release pipe/native reservations
                    # without waiting on output in the fast safety loop.
                    item.monitor.kill()
                    continue
                stdout, stderr = await item.reader
                from .diagnostics import report_worker_exit
                report_worker_exit(item.lease, item.process.returncode, stdout,
                                   termination_reason=item.termination_reason)
                self.history.append({"job_id": job_id, "pid": item.process.pid, "generation": item.lease.generation,
                    "returncode": item.process.returncode, "wall": time.monotonic() - item.started,
                    "termination_reason": item.termination_reason, "samples": item.samples,
                    "final_process_resources": item.monitor.sample(),
                    "stdout": stdout.decode("utf8", errors="replace"), "stderr": stderr.decode("utf8", errors="replace")})
                item.monitor.close()
                del self.active[job_id]
                self.wakeup("worker_exit")
                continue
            reason = None
            if sample and sample["rss"] > self.policy.max_worker_rss_bytes:
                reason = "WORKER_MEMORY_BUDGET"
            elif time.monotonic() - item.started > self.policy.max_runtime_seconds:
                reason = "WORKER_RUNTIME_BUDGET"
            if reason and item.termination_reason is None:
                item.termination_reason = reason
                item.monitor.kill()
                if deferred_failure is not None:
                    deferred_failure(item.lease, reason)
                    continue
                await item.process.wait()
                try:
                    await self._store("fail", item.lease, reason, retryable=False)
                except Exception:
                    pass  # Expired ownership belongs to the reaper, never bypass it.

    def _record_telemetry(self):
        self.telemetry.append({"monotonic": time.monotonic(), "active": len(self.active), "pending_launches": len(self.pending),
            "simultaneous_rss": sum(item.samples[-1]["rss"] for item in self.active.values() if item.samples)})
        self.history[:] = self.history[-512:]
        self.telemetry[:] = self.telemetry[-8192:]

    async def tick(self):
        if self.closed:
            return
        if self.training is not None:
            await self.training.tick()
        if self.scheduler is not None:
            await self.scheduler.tick()
            return
        await self._supervise_active()
        await self._store("reap")
        if self.planning_sweep:
            async with self.sessions() as session:
                async with session.begin():
                    notifications = await self.planning_sweep(session, self.policy)
            if notifications and self.planning_publisher:
                await self.planning_publisher(notifications)
        await self._retry_pending()
        # DB ACTIVE and native occupancy differ while a committed child exits
        # or a dependency helper is alive. Native accounting can even report a
        # transient over-limit failed association: retain that observation.
        # The check is advisory; a racing host assignment is handled below
        # without burning another durable attempt or abandoning healthy peers.
        while len(self.active) + len(self.pending) < self.policy.max_running:
            if self.host_group.sample()["active_processes"] >= self.policy.max_running:
                break
            lease = await self._store("claim", self.owner + ":" + str(uuid4()), source_sha256=self.identity["sha256"])
            if lease is None:
                break
            claimed_at = time.monotonic()
            try:
                await self._launch(lease)
            except ExecutionError as exc:
                if exc.code == "EXECUTION_HOST_CAPACITY_BUSY":
                    self.pending[lease.job_id] = PendingLaunch(lease, claimed_at,
                        time.monotonic() + 0.25, time.monotonic())
                    self._launch_event(lease, exc.code)
                    break
                from .diagnostics import report_launch_failure
                report_launch_failure(lease, exc)
                await self._store("fail", lease, "WORKER_START_FAILED", retryable=True)
                raise
            except Exception as exc:
                from .diagnostics import report_launch_failure
                report_launch_failure(lease, exc)
                await self._store("fail", lease, "WORKER_START_FAILED", retryable=True)
                raise
        self._record_telemetry()
        if self.outbox_publisher:
            await self.outbox_publisher()

    async def run_until_idle(self, *, timeout_seconds=1800, poll_seconds=0.25):
        await self.verify()
        started = time.monotonic()
        while time.monotonic() - started < timeout_seconds:
            await self.tick()
            if self.training is not None and (self.training.active or await self.training.has_work()):
                await self.wait_for_work(legacy_poll_seconds=poll_seconds)
                continue
            if self.scheduler is not None:
                if self.scheduler.idle():
                    return self.scheduler.last_queue
            else:
                queue = await self._store("queue")
                if not self.active and not self.pending and not queue.get("outstanding", 0):
                    return queue
            await self.wait_for_work(legacy_poll_seconds=poll_seconds)
        raise ExecutionError("DISPATCH_WAIT_TIMEOUT", "durable jobs retained")

    async def shutdown(self):
        """Stop admission, allow bounded drain, then kill owned children only.

        Killed leases are recovered by DB expiry/reaper after any dispatcher restarts.
        Accepted jobs are never deleted or silently forgotten.
        """
        self.closed = True
        if self.training is not None:
            await self.training.shutdown()
        if self.scheduler is not None:
            await self.scheduler.close()
        # Unstarted leases are neither completed nor cancelled by local
        # shutdown. Stop renewal and let ordinary DB expiry/recovery own them.
        self.pending.clear()
        deadline = time.monotonic() + self.policy.shutdown_grace_seconds
        while any(item.process.returncode is None for item in self.active.values()) and time.monotonic() < deadline:
            if self.scheduler is not None:
                # No more claims/renewals, but local safety remains enforced
                # during the bounded drain. Killed leases expire normally.
                await self._supervise_active(deferred_failure=lambda *args, **kwargs: None)
            await asyncio.sleep(0.1)
        for item in self.active.values():
            if item.process.returncode is None or (self.scheduler is not None and not item.reader.done()):
                item.termination_reason = "DISPATCHER_SHUTDOWN"
                item.monitor.kill()
            await item.process.wait()
            if self.scheduler is not None:
                try:
                    stdout, stderr = await asyncio.wait_for(item.reader, timeout=self.policy.heartbeat_seconds)
                except asyncio.TimeoutError:
                    stdout, stderr = b"", b"WORKER_OUTPUT_DRAIN_TIMEOUT"
            else:
                stdout, stderr = await item.reader
            self.history.append({"job_id": item.lease.job_id, "pid": item.process.pid,
                "generation": item.lease.generation, "returncode": item.process.returncode,
                "termination_reason": item.termination_reason, "wall": time.monotonic() - item.started,
                "samples": item.samples, "stdout": stdout.decode("utf8", errors="replace"),
                "final_process_resources": item.monitor.sample(),
                "stderr": stderr.decode("utf8", errors="replace")})
            item.monitor.close()
        self.active.clear()
        self.owner_group.close()
        self.host_group.close()
        await self.engine.dispose()
