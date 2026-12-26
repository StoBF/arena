"""Opt-in scheduling hints, independent of durable execution policy/authority.

One reconciliation task owns all claims. Native supervision never awaits that
task or its database connections. Notifications only invalidate a wake epoch;
PostgreSQL still decides eligibility, lease time and committed finality.
"""
from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
import time
from uuid import uuid4

from .contract import ExecutionError
from .execution_timing import record_to, safe_stamp


@dataclass(frozen=True, slots=True)
class SchedulingPolicy:
    enabled: bool = False
    supervision_interval_ms: int = 250
    min_reconcile_interval_ms: int = 250
    fallback_interval_ms: int = 2000
    error_retry_initial_ms: int = 500
    error_retry_max_ms: int = 5000
    listener_reconnect_min_ms: int = 250
    listener_reconnect_max_ms: int = 5000
    listener_connect_timeout_ms: int = 5000
    listener_close_timeout_ms: int = 1000
    max_claims_per_pass: int = 4
    max_claim_time_ms: int = 1000

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ExecutionError("INVALID_SCHEDULING_POLICY", "enabled")
        for key, value in asdict(self).items():
            if key != "enabled" and (type(value) is not int or not 1 <= value <= 60000):
                raise ExecutionError("INVALID_SCHEDULING_POLICY", key)
        if (self.supervision_interval_ms > 250
                or self.max_claims_per_pass > 64
                or self.min_reconcile_interval_ms > self.fallback_interval_ms
                or self.error_retry_initial_ms > self.error_retry_max_ms
                or self.listener_reconnect_min_ms > self.listener_reconnect_max_ms):
            raise ExecutionError("INVALID_SCHEDULING_POLICY", "cadence/order bounds")


class EventDrivenScheduling:
    """Single-loop coordinator; bounded tasks, counters and process reservations."""

    def __init__(self, dispatcher, policy, *, expected_data_directory=None):
        self.dispatcher, self.policy = dispatcher, policy
        self.expected_data_directory = expected_data_directory
        self.event = asyncio.Event()
        self.epoch = 1
        self.consumed_epoch = 0
        self.queue_epoch = -1
        self.last_queue = None
        self.reconcile_task = None
        self.pending_tasks = {}
        self.failure_tasks = {}
        self.listener = None
        self.started = False
        self.closed = False
        self.next_reconcile = 0.0
        self.next_fallback = 0.0
        self.error_streak = 0
        self.last_error = None
        self.counters = dict(reconciliations=0, fallback_reconciliations=0,
                             reconciliation_errors=0, supervision_ticks=0,
                             claims=0, positive_claims=0, abandoned_renewals=0,
                             failure_write_errors=0, claim_budget_stops=0,
                             claim_count_stops=0, max_claims_in_pass=0)
        self.wakeups = {name: 0 for name in (
            "notification", "listener_ready", "listener_disconnected", "local_commit",
            "worker_exit", "pending_complete", "capacity", "shutdown", "other")}

    def wakeup(self, reason="local_commit"):
        if self.closed:
            return
        self.wakeups[reason if reason in self.wakeups else "other"] += 1
        self.epoch += 1
        self.event.set()

    def _signal(self, _task=None):
        # Completion is not another eligibility hint: a negative poll must not
        # create a self-sustaining stream of immediate reconciliations.
        self.event.set()

    async def start(self):
        if self.started or self.closed:
            return
        from .notifications import SchedulingListener
        self.listener = SchedulingListener(database_url=self.dispatcher.database_url,
            database_target=self.dispatcher.target, on_wakeup=self.wakeup,
            reconnect_min_ms=self.policy.listener_reconnect_min_ms,
            reconnect_max_ms=self.policy.listener_reconnect_max_ms,
            connect_timeout_ms=self.policy.listener_connect_timeout_ms,
            close_timeout_ms=self.policy.listener_close_timeout_ms,
            expected_data_directory=self.expected_data_directory)
        self.started = True
        await self.listener.start()

    def _fail_later(self, lease, reason, *, retryable=False):
        # At most one task per locally reserved job. These writes never grant
        # authority; an unavailable/stale lease is left to normal DB expiry.
        if lease.job_id in self.failure_tasks:
            return

        async def write():
            try:
                await asyncio.wait_for(self.dispatcher._store("fail", lease, reason,
                    retryable=retryable), timeout=self.dispatcher.policy.heartbeat_seconds)
            except Exception:
                self.counters["failure_write_errors"] += 1

        task = asyncio.create_task(write())
        self.failure_tasks[lease.job_id] = task
        task.add_done_callback(self._signal)

    async def _pending_action(self, job_id, item):
        d = self.dispatcher
        try:
            if time.monotonic() >= item.renew_at:
                try:
                    await asyncio.wait_for(d._store("heartbeat", item.lease),
                                           timeout=d.policy.heartbeat_seconds)
                except Exception as exc:
                    d.pending.pop(job_id, None)
                    self.counters["abandoned_renewals"] += 1
                    d._launch_event(item.lease, getattr(exc, "code", "PENDING_LEASE_RENEWAL_FAILED"))
                    return
                item.renew_at = time.monotonic() + d.policy.heartbeat_seconds
            if (self.closed or d.closed or d.pending.get(job_id) is not item
                    or time.monotonic() < item.retry_at
                    or d.host_group.sample()["active_processes"] >= d.policy.max_running):
                return
            try:
                await d._launch(item.lease)
            except ExecutionError as exc:
                if exc.code == "EXECUTION_HOST_CAPACITY_BUSY":
                    item.retry_at = time.monotonic() + self.policy.supervision_interval_ms / 1000
                    d._launch_event(item.lease, exc.code)
                    return
                d.pending.pop(job_id, None)
                from .diagnostics import report_launch_failure
                report_launch_failure(item.lease, exc)
                self._fail_later(item.lease, "WORKER_START_FAILED", retryable=True)
                self.last_error = exc.code
            except Exception as exc:
                d.pending.pop(job_id, None)
                from .diagnostics import report_launch_failure
                report_launch_failure(item.lease, exc)
                self._fail_later(item.lease, "WORKER_START_FAILED", retryable=True)
                self.last_error = type(exc).__name__
            else:
                d.pending.pop(job_id, None)
                d._launch_event(item.lease, "PENDING_WORKER_STARTED")
        finally:
            self.wakeup("pending_complete")

    async def _reconcile(self, epoch):
        d = self.dispatcher
        timing_started = safe_stamp()
        try:
            await d._store("reap")
            if d.planning_sweep:
                async with d.sessions() as session:
                    async with session.begin():
                        notifications = await d.planning_sweep(session, d.policy)
                if notifications and d.planning_publisher:
                    await asyncio.wait_for(d.planning_publisher(notifications),
                                           timeout=d.policy.heartbeat_seconds)
            # Each acquisition is a distinct caller-owned transaction, with
            # its own fresh source check and COMMIT. Never retain the global
            # budget lock across jobs or infer authority from cached counters.
            claim_started = time.monotonic()
            acquired = 0
            while (not self.closed and not d.closed
                    and len(d.active) + len(d.pending) + len(self.failure_tasks) < d.policy.max_running
                    and d.host_group.sample()["active_processes"] + len(d.pending)
                        + len(self.failure_tasks) < d.policy.max_running):
                if acquired >= self.policy.max_claims_per_pass:
                    self.counters["claim_count_stops"] += 1
                    break
                if acquired and (time.monotonic() - claim_started) * 1000 >= self.policy.max_claim_time_ms:
                    # Do not cancel an in-flight claim at a diagnostic budget:
                    # after COMMIT it either has a local reservation or expires
                    # under normal DB authority if the owner itself is stopped.
                    self.counters["claim_budget_stops"] += 1
                    break
                self.counters["claims"] += 1
                lease = await d._store("claim", d.owner + ":" + str(uuid4()),
                                       source_sha256=d.identity["sha256"])
                if lease is None:
                    break
                from .dispatcher import PendingLaunch
                now = time.monotonic()
                d.pending[lease.job_id] = PendingLaunch(lease, now, now,
                                                       now + d.policy.heartbeat_seconds)
                acquired += 1
                self.counters["positive_claims"] += 1
                self.counters["max_claims_in_pass"] = max(self.counters["max_claims_in_pass"], acquired)
                self.wakeup("capacity")
                # Native supervision, launch/renewal and competing dispatchers
                # can make progress between independent acquisitions.
                await asyncio.sleep(0)
            if d.outbox_publisher:
                await d.outbox_publisher()
            if d.progress_publisher:
                await asyncio.wait_for(d.progress_publisher(), timeout=d.policy.heartbeat_seconds)
            self.last_queue = await d._store("queue")
            self.queue_epoch = epoch
            self.error_streak = 0
            self.last_error = None
        except Exception as exc:
            self.counters["reconciliation_errors"] += 1
            self.error_streak += 1
            self.last_error = getattr(exc, "code", type(exc).__name__)
            # Retry even if no further notification arrives; cap exponent and
            # retain the wake epoch across a failed/in-flight reconciliation.
            delay_ms = min(self.policy.error_retry_max_ms,
                self.policy.error_retry_initial_ms * 2 ** min(self.error_streak - 1, 16))
            self.next_reconcile = time.monotonic() + delay_ms / 1000
            self.epoch += 1
        finally:
            self.next_fallback = time.monotonic() + self.policy.fallback_interval_ms / 1000
            record_to(getattr(d, "timing", None), "dispatch_reconciliation", timing_started,
                      "raised" if self.error_streak else "returned")

    async def tick(self):
        if self.closed:
            return
        await self.start()
        d = self.dispatcher
        self.counters["supervision_ticks"] += 1
        await d._supervise_active(deferred_failure=self._fail_later)
        for mapping in (self.pending_tasks, self.failure_tasks):
            for key, task in list(mapping.items()):
                if task.done():
                    if not task.cancelled():
                        task.result()
                    del mapping[key]
        now = time.monotonic()
        for job_id, item in list(d.pending.items()):
            if now - item.started >= d.policy.max_runtime_seconds:
                task = self.pending_tasks.get(job_id)
                if task and not task.done():
                    task.cancel()
                d.pending.pop(job_id, None)
                d._launch_event(item.lease, "WORKER_START_CAPACITY_TIMEOUT")
                self._fail_later(item.lease, "WORKER_START_CAPACITY_TIMEOUT")
            elif job_id not in self.pending_tasks and (
                    now >= item.renew_at or (now >= item.retry_at
                    and d.host_group.sample()["active_processes"] < d.policy.max_running)):
                task = asyncio.create_task(self._pending_action(job_id, item))
                self.pending_tasks[job_id] = task
                task.add_done_callback(self._signal)
        if self.reconcile_task is not None and self.reconcile_task.done():
            self.reconcile_task.result()
            self.reconcile_task = None
        due_fallback = now >= self.next_fallback
        if (self.reconcile_task is None and now >= self.next_reconcile
                and (self.epoch != self.consumed_epoch or due_fallback)):
            # Consume BEFORE starting async work. A notification arriving while
            # any SQL/claim/COMMIT awaits remains dirty for the next pass.
            self.consumed_epoch = self.epoch
            self.next_reconcile = now + self.policy.min_reconcile_interval_ms / 1000
            self.counters["reconciliations"] += 1
            if due_fallback:
                self.counters["fallback_reconciliations"] += 1
            self.reconcile_task = asyncio.create_task(self._reconcile(self.consumed_epoch))
            self.reconcile_task.add_done_callback(self._signal)
        d._record_telemetry()

    async def wait(self):
        """Wait for a hint/completion or the next monotonic safety deadline."""
        self.event.clear()
        now = time.monotonic()
        timeout = self.policy.supervision_interval_ms / 1000
        if self.reconcile_task is None:
            due = self.next_reconcile if self.epoch != self.consumed_epoch else max(
                self.next_reconcile, self.next_fallback)
            timeout = min(timeout, max(0.0, due - now))
        try:
            await asyncio.wait_for(self.event.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            pass

    def idle(self):
        d = self.dispatcher
        return (self.last_queue is not None and self.queue_epoch == self.epoch
                and not self.last_queue.get("outstanding", 0)
                and not d.active and not d.pending and self.reconcile_task is None
                and not self.pending_tasks and not self.failure_tasks)

    def snapshot(self):
        return {"policy": asdict(self.policy), "counters": dict(self.counters),
                "wakeups": dict(self.wakeups), "epoch": self.epoch,
                "consumed_epoch": self.consumed_epoch, "queue_epoch": self.queue_epoch,
                "last_queue": self.last_queue, "last_error": self.last_error,
                "error_streak": self.error_streak,
                "reconciliation_in_flight": self.reconcile_task is not None,
                "pending_tasks": len(self.pending_tasks), "failure_tasks": len(self.failure_tasks),
                "listener": self.listener.snapshot() if self.listener else None}

    async def close(self):
        self.closed = True
        self.event.set()
        if self.listener:
            await self.listener.close()
        tasks = [task for task in [self.reconcile_task, *self.pending_tasks.values(),
                                  *self.failure_tasks.values()] if task is not None]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self.reconcile_task = None
        self.pending_tasks.clear()
        self.failure_tasks.clear()
