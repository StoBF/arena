"""Bounded private observations; never an authority or artifact input.

Process CPU during an interval includes other threads. Thread CPU is measured
on the thread actually performing that interval. Nested intervals overlap.
No database request or filesystem operation is performed by this collector.
"""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
import os
import threading
import time


PHASES = frozenset({
    "bootstrap_private_input", "bootstrap_guard_module", "bootstrap_fence",
    "bootstrap_inventory", "bootstrap_worker_import", "worker_main_dependencies",
    "worker_lifetime_fence", "worker_attempt_dependencies", "worker_engine_setup",
    "worker_database_verify", "worker_start_transaction", "worker_payload_transaction",
    "start_lease_checks", "start_input_checksum", "start_source_fence", "start_loadout_import",
    "start_loadout_verify", "start_profile_import", "start_profile_verify", "start_transition",
    "start_flush", "start_commit", "start_sql", "start_locking_sql",
    "worker_prior_transaction", "worker_heartbeat_transaction", "worker_prefix_transaction",
    "worker_stage_transaction", "worker_fail_transaction", "worker_finalization_transaction",
    "worker_finalize_body", "worker_confirm_finalization", "worker_execute_await",
    "worker_engine_dispose", "execution_dependencies", "execution_input_validation",
    "execution_kernel", "execution_result_serialization", "execution_source_verification",
    "execution_artifact_encoding", "artifact_validation",
    "dispatch_reconciliation", "dispatch_claim_transaction", "dispatch_process_creation",
    "dispatch_containment", "dispatch_private_input_drain",
})
_current = ContextVar("arena_execution_timing", default=None)


def stamp():
    """Small explicit clock tuple; callers must not use it for lease authority."""
    return (time.perf_counter_ns(), time.process_time_ns(), time.thread_time_ns(), threading.get_ident())


class TimingCollector:
    def __init__(self, seed=None):
        self._lock = threading.Lock()
        self._first = []
        self._last = deque(maxlen=48)
        self._totals = {}
        self.dropped_records = 0
        self.observation_errors = 0
        self.start_backend_pid = None
        self.pid = os.getpid()
        before = time.perf_counter_ns()
        utc = time.time_ns()
        after = time.perf_counter_ns()
        self.anchor = {"perf_before_ns": before, "unix_time_ns": utc, "perf_after_ns": after}
        if type(seed) is list:
            for row in seed[:16]:
                if type(row) is dict:
                    self.record(row.get("phase"), row.get("start"), row.get("end"), row.get("outcome", "returned"))

    def record(self, phase, start, end, outcome="returned"):
        try:
            if (phase not in PHASES or type(start) not in (tuple, list) or type(end) not in (tuple, list)
                    or len(start) != 4 or len(end) != 4
                    or any(type(value) is not int for value in (*start, *end))
                    or start[3] != end[3] or any(end[i] < start[i] for i in range(3))
                    or outcome not in {"returned", "raised"}):
                self.observation_errors += 1
                return
            row = {"phase": phase, "start_ns": start[0], "end_ns": end[0],
                   "wall_ns": end[0]-start[0], "process_cpu_ns": end[1]-start[1],
                   "thread_cpu_ns": end[2]-start[2], "thread_id": start[3], "outcome": outcome}
            with self._lock:
                total = self._totals.setdefault(phase, {"count": 0, "raised": 0, "wall_ns": 0,
                    "process_cpu_ns": 0, "thread_cpu_ns": 0, "first_start_ns": start[0],
                    "last_end_ns": end[0], "max_wall_ns": 0})
                total["count"] += 1
                total["raised"] += outcome == "raised"
                for key in ("wall_ns", "process_cpu_ns", "thread_cpu_ns"):
                    total[key] += row[key]
                total["first_start_ns"] = min(total["first_start_ns"], start[0])
                total["last_end_ns"] = max(total["last_end_ns"], end[0])
                total["max_wall_ns"] = max(total["max_wall_ns"], row["wall_ns"])
                if len(self._first) < 16:
                    self._first.append(row)
                else:
                    self.dropped_records += len(self._last) == self._last.maxlen
                    self._last.append(row)
        except Exception:
            # Diagnostic failure must not change a result, exception or fence.
            self.observation_errors += 1

    def export(self):
        try:
            with self._lock:
                return {"version": "execution_timing_v1", "pid": self.pid,
                    "start_backend_pid": self.start_backend_pid,
                    "clock": "local perf_counter_ns; DB timestamps are a separate clock domain",
                    "clock_anchor": dict(self.anchor),
                    "cpu_scope": "process includes concurrent threads; thread is interval's executing thread; nested phases overlap",
                    "phases": {key: dict(value) for key, value in self._totals.items()},
                    "records": [dict(row) for row in (*self._first, *self._last)],
                    "record_limit": 64, "dropped_records": self.dropped_records,
                    "observation_errors": self.observation_errors}
        except Exception:
            return {"version": "execution_timing_v1", "unavailable": True}


@contextmanager
def collection(seed=None):
    collector = None
    token = None
    try:
        collector = _current.get()
        if collector is None:
            collector = TimingCollector(seed)
            token = _current.set(collector)
    except Exception:
        collector = None
    try:
        yield collector
    finally:
        if token is not None:
            _current.reset(token)


@contextmanager
def span(phase):
    collector = _current.get()
    started = None
    if collector is not None:
        try:
            started = stamp()
        except Exception:
            pass
    outcome = "returned"
    try:
        yield
    except BaseException:
        outcome = "raised"
        raise
    finally:
        if started is not None:
            try:
                collector.record(phase, started, stamp(), outcome)
            except Exception:
                pass


def record_to(collector, phase, started, outcome="returned"):
    """For launch diagnostics outside an inherited worker ContextVar."""
    try:
        if collector is not None and started is not None:
            collector.record(phase, started, stamp(), outcome)
    except Exception:
        pass


def safe_collector():
    try:
        return TimingCollector()
    except Exception:
        return None


@contextmanager
def start_sql(engine):
    """Time the child's first transaction only; never retain SQL, values or credentials.

    The engine is private to this attempt and the heartbeat starts afterwards.
    A locking statement includes driver, network, execution and potential lock wait.
    No lock wait is inferred from its duration. The PID permits a separate SQL observer.
    """
    collector = _current.get()
    if collector is None:
        yield
        return
    from sqlalchemy import event
    hooks = []
    pending = None

    def before(conn, cursor, statement, params, context, many):
        nonlocal pending
        try:
            if collector.start_backend_pid is None:
                collector.start_backend_pid = conn.connection.driver_connection.get_server_pid()
            locking = "FOR UPDATE" in statement or "FOR SHARE" in statement
            pending = (stamp(), locking)
        except Exception:
            collector.observation_errors += 1

    def after(*_):
        nonlocal pending
        if pending is None:
            return
        started, locking = pending
        pending = None
        record_to(collector, "start_sql", started)
        if locking:
            record_to(collector, "start_locking_sql", started)

    try:
        for key, listener in (("before_cursor_execute", before), ("after_cursor_execute", after)):
            try:
                event.listen(engine.sync_engine, key, listener)
                hooks.append((key, listener))
            except Exception:
                collector.observation_errors += 1
                break
        yield
    finally:
        for key, listener in hooks:
            try:
                event.remove(engine.sync_engine, key, listener)
            except Exception:
                collector.observation_errors += 1


def safe_stamp():
    try:
        return stamp()
    except Exception:
        return None


@contextmanager
def observed(collector, phase):
    started = safe_stamp() if collector is not None else None
    outcome = "returned"
    try:
        yield
    except BaseException:
        outcome = "raised"
        raise
    finally:
        record_to(collector, phase, started, outcome)
