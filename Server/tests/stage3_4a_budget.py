"""Fail-closed, serial, resumable Windows integration budget. No production imports.

Use *one* supervisor process, with Budget(...) as budget, for setup, services,
checks, idle periods and teardown. Call finish() only after verified cleanup.
A clean pause may resume in another supervisor on the same boot. A crash, a
live descendant on pause, or loss of the accounting receipt is not a reset.

wall_s and cpu_s are conservative upper bounds supplied by the frozen plan,
not replacements for SCC's per-stage deadlines. Services (including every
operation that may touch PostgreSQL) must opt in to service=True. On budget
pressure they must observe ARENA_QA_BUDGET_STOP at safe boundaries, NOT stop
an in-flight migration. Only explicitly disposable non-service probes may
be forcibly cancelled. Commands and captured output are never persisted here.
"""
from __future__ import annotations

import ctypes as C
import hashlib
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import uuid


class BudgetError(RuntimeError):
    pass


def _seconds(value):
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise BudgetError("expected a finite positive reservation")
    return value


class _Accounting(C.Structure):
    _fields_ = [(name, C.c_int64) for name in ("user", "kernel", "period_user", "period_kernel")] + [
        (name, C.c_uint32) for name in ("faults", "total", "active", "terminated")]


class _Job:
    """No breakaway or kill-on-close. Windows accounts exited grandchildren too."""

    def __init__(self, name=None, *, join=False):
        if os.name != "nt":
            raise BudgetError("Windows Job Object accounting unavailable")
        api = self.api = C.WinDLL("kernel32", use_last_error=True)
        handle, dword = C.c_void_p, C.c_uint32
        for fn, result, args in (
            ("CreateJobObjectW", handle, [handle, C.c_wchar_p]),
            ("OpenJobObjectW", handle, [dword, C.c_int, C.c_wchar_p]),
            ("GetCurrentProcess", handle, []),
            ("OpenProcess", handle, [dword, C.c_int, dword]),
            ("AssignProcessToJobObject", C.c_int, [handle, handle]),
            ("QueryInformationJobObject", C.c_int, [handle, dword, handle, dword, handle]),
            ("IsProcessInJob", C.c_int, [handle, handle, C.POINTER(C.c_int)]),
            ("TerminateJobObject", C.c_int, [handle, dword]),
            ("CloseHandle", C.c_int, [handle]),
        ):
            proc = getattr(api, fn)
            proc.argtypes, proc.restype = args, result
        self.name = name
        C.set_last_error(0)
        self.handle = (api.OpenJobObjectW(1, False, name) if join  # JOB_OBJECT_ASSIGN_PROCESS
                       else api.CreateJobObjectW(None, name))
        if not self.handle:
            raise C.WinError(C.get_last_error())
        if not join and name and C.get_last_error() == 183:
            self.close()
            raise BudgetError("refusing existing job")
        # Assign the supervisor before the first spawn. An unrelated process
        # can never be added by PID. No race between Popen and assignment.
        if join or not name:
            if not api.AssignProcessToJobObject(self.handle, api.GetCurrentProcess()):
                err = C.get_last_error()
                self.close()
                raise C.WinError(err)

    def sample(self):
        info = _Accounting()
        if not self.api.QueryInformationJobObject(self.handle, 1, C.byref(info), C.sizeof(info), None):
            raise C.WinError(C.get_last_error())
        return (info.user + info.kernel) / 10_000_000, info.total, info.active

    def contains(self, pid):
        process = self.api.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not process:
            raise C.WinError(C.get_last_error())
        try:
            result = C.c_int()
            if not self.api.IsProcessInJob(process, self.handle, C.byref(result)):
                raise C.WinError(C.get_last_error())
            return bool(result.value)
        finally:
            self.api.CloseHandle(process)

    def cancel_probe(self):
        if not self.name:
            raise BudgetError("cannot cancel the integration job")
        if not self.api.TerminateJobObject(self.handle, 124):
            raise C.WinError(C.get_last_error())

    def close(self):
        self.api.CloseHandle(self.handle)


def _digest(obj):
    raw = json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


class Budget:
    def __init__(self, outdir, *, cleanup_wall_s=180, cleanup_cpu_s=50,
                 wall_s=5400, cpu_s=1400, grace_s=3, predecessor=None):
        self.root = Path(outdir).resolve()
        self.path = self.root / "budget.json"
        self.predecessor = Path(predecessor).resolve() if predecessor is not None else None
        self.origin = self.root / ".budget-origin"
        self.limits = dict(wall_s=_seconds(wall_s), cpu_s=_seconds(cpu_s),
                           cleanup_wall_s=_seconds(cleanup_wall_s), cleanup_cpu_s=_seconds(cleanup_cpu_s))
        if wall_s > 5400 or cpu_s > 1400 or cleanup_wall_s >= wall_s or cleanup_cpu_s >= cpu_s:
            raise BudgetError("invalid run limits")
        self.grace = _seconds(grace_s)
        self._gate = threading.Lock()
        self.clock = time.monotonic
        self.job = None
        self._closed = False

    def _acquire(self):
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = (self.root / ".budget-lock").open("a+b")
        try:
            self.lock.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:  # deterministic accounting tests only
                import fcntl
                fcntl.flock(self.lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.lock.close()
            raise BudgetError("another budget supervisor owns this run") from exc

    def _open(self):
        now = self.clock()
        boot = time.time() - now  # same monotonic epoch; reject reboot or clock discontinuity
        if self.path.exists() or self.origin.exists():
            try:
                doc = json.loads(self.path.read_bytes())
                seal = doc.pop("sha256")
                if (seal != _digest(doc) or doc["id"] != self.origin.read_text(encoding="ascii")
                        or doc["limits"] != self.limits or doc["state"] != "paused"
                        or doc["last"]["coverage"] != "complete"
                        or abs(doc["epoch"] - boot) > 2 or now < doc["last"]["monotonic"]
                        or not 0 <= doc["start"] <= doc["last"]["monotonic"]
                        or not 0 <= doc["last"]["cpu_s"] <= self.limits["cpu_s"]
                        or doc["last"]["active_processes"] != 1):
                    raise BudgetError("invalid, incomplete or sealed budget; cannot resume")
            except (OSError, KeyError, TypeError, ValueError) as exc:
                raise BudgetError("missing or corrupt budget accounting") from exc
            if self.predecessor is not None and (self.predecessor / ".budget-successor").read_text("ascii") != doc["id"]:
                raise BudgetError("wrong predecessor")
            self.offset = doc["last"]["cpu_s"]
        else:
            doc = dict(id=uuid.uuid4().hex, version=1, start=now, epoch=boot,
                       limits=self.limits, supervisors=[], commands=[])
            with self.origin.open("x", encoding="ascii") as stream:
                stream.write(doc["id"])
                stream.flush()
                os.fsync(stream.fileno())
            self.offset = 0
            if self.predecessor is not None:
                # A code change after teardown gets a NEW immutable results series,
                # not another budget. The predecessor stays sealed and cannot fork.
                earlier = self.predecessor
                try:
                    prior = json.loads((earlier / "budget.json").read_bytes())
                    seal = prior.pop("sha256")
                except (OSError, KeyError, TypeError, ValueError) as exc:
                    raise BudgetError("missing or corrupt predecessor") from exc
                if (seal != _digest(prior) or prior["id"] != (earlier / ".budget-origin").read_text("ascii")
                        or prior["state"] != "finished" or prior["budget_pass"] is not True
                        or prior["limits"] != self.limits or prior["last"]["coverage"] != "complete"
                        or prior["last"]["active_processes"] != 1 or abs(prior["epoch"] - boot) > 2
                        or not 0 <= prior["start"] <= prior["last"]["monotonic"] <= now
                        or not 0 <= prior["last"]["cpu_s"] <= self.limits["cpu_s"]):
                    raise BudgetError("cannot establish the previous series' deadline")
                try:
                    with (earlier / ".budget-successor").open("x", encoding="ascii") as stream:
                        stream.write(doc["id"])
                        stream.flush()
                        os.fsync(stream.fileno())
                except FileExistsError:
                    raise BudgetError("series already has a successor") from None
                self.offset = prior["last"]["cpu_s"]
                doc.update(predecessor_sha256=seal, start=prior["start"], epoch=prior["epoch"],
                           separate_cpu_bounds=prior.get("separate_cpu_bounds", {}))
        self.data = doc
        self.last_cpu = self.offset
        self.last_wall = now
        self.uncertain = None
        try:
            self.job = _Job()
        except (BudgetError, OSError) as exc:
            self.uncertain = type(exc).__name__ + ":" + str(getattr(exc, "winerror", None))
        doc["state"] = "running"
        doc["supervisors"].append(dict(pid=os.getpid(), monotonic=now, cpu_offset_s=self.offset))
        self._save()

    def __enter__(self):
        self._acquire()
        try:
            self._open()
            return self
        except BaseException:
            self._release()
            raise

    def _release(self):
        if self.job is not None:
            self.job.close()
        self.lock.close()
        self._closed = True

    def snapshot(self):
        if self._closed:
            raise BudgetError("supervisor closed")
        now = self.clock()
        total = active = None
        if now < self.last_wall:
            self.uncertain = "nonmonotonic clock"
        self.last_wall = max(now, self.last_wall)
        if not self.uncertain:
            try:
                used, total, active = self.job.sample()
                used += self.offset
                if not math.isfinite(used) or used < self.last_cpu or not 1 <= active <= total:
                    raise BudgetError("invalid job counters")
                self.last_cpu = used
            except (OSError, BudgetError) as exc:
                self.uncertain = type(exc).__name__
        elapsed = self.last_wall - self.data["start"]
        return dict(monotonic=self.last_wall, elapsed_s=elapsed, cpu_s=self.last_cpu,
                    remaining_wall_s=self.limits["wall_s"] - elapsed,
                    remaining_cpu_s=0 if self.uncertain else self.limits["cpu_s"] - self.last_cpu - sum(self.data.get("separate_cpu_bounds", {}).values()),
                    active_processes=active, total_processes=total,
                    coverage="incomplete" if self.uncertain else "complete", error=self.uncertain)

    def debit_external_bound(self, label, ceiling_s):
        """Account an exceptional, separately bounded cleanup without inventing measured CPU."""
        if self._closed or self._gate.locked() or self.data['state'] != 'running':
            raise BudgetError("cannot alter a closed or active command")
        charges = self.data.setdefault("separate_cpu_bounds", {})
        if not label or label in charges:
            raise BudgetError("duplicate or unnamed external charge")
        charges[label] = _seconds(ceiling_s)
        self._save()

    def contains(self, pid):
        if self.job is None:
            return False
        return self.job.contains(pid)

    def remaining(self):
        s = self.snapshot()
        return s["remaining_wall_s"], s["remaining_cpu_s"]

    def _save(self):
        self.data["last"] = self.snapshot()
        tmp = self.path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as file:
            json.dump(dict(self.data, sha256=_digest(self.data)), file, indent=2, allow_nan=False)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, self.path)

    def _denial(self, point, wall, cpu, cleanup):
        if point["coverage"] != "complete":
            return "incomplete accounting"
        for key, amount in (("wall_s", wall), ("cpu_s", cpu)):
            reserve = 0 if cleanup else self.limits["cleanup_" + key]
            if point["remaining_" + key] <= amount + reserve:
                return "insufficient " + key
        return None

    def run(self, label, argv, *, cwd=None, env=None, wall_s, cpu_s, service=False, cleanup=False):
        """One admitted command. Use unique non-secret labels, never pass secrets in argv."""
        if not self._gate.acquire(False):
            raise BudgetError("overlapping command")
        try:
            if self._closed or self.data["state"] != "running":
                raise BudgetError("run not open")
            if not label or any(row["label"] == label for row in self.data["commands"]):
                raise BudgetError("empty or reused command label")
            _seconds(wall_s)
            _seconds(cpu_s)
            row = dict(label=label, id=uuid.uuid4().hex, wall_s=wall_s, cpu_s=cpu_s,
                       service=service, cleanup=cleanup, status="admitting", returncode=None,
                       pid=None, elapsed_s=0, measured_cpu_s=0)
            self.data["commands"].append(row)
            self._save()
            point = row["before"] = self.snapshot()
            reason = self._denial(point, wall_s, cpu_s, cleanup)
            if reason:
                row["reason"] = reason
                if not (cleanup and service):
                    row["status"] = "NOT RUN"
                    self._save()
                    return dict(row, output=b"")
                # A guard-verified teardown must still run after an overrun.
                # This is not permission to start any other workload.
                self.data["emergency_cleanup"] = True
            return self._execute(row, argv, cwd, env)
        finally:
            self._gate.release()

    def _execute(self, row, argv, cwd, env):
        start = row["before"]
        stop = self.root / ("stop-" + row["id"])
        child_env = dict(os.environ if env is None else env, ARENA_QA_BUDGET_STOP=str(stop))
        row["status"] = "running"
        probe = None
        proc = None
        output = b""
        capture = None
        try:
            if not row["service"] and os.name == "nt":
                # A separate, nested job *only* for cancellable probes. The
                # bootstrap assigns itself before starting the probe tree.
                probe = _Job("Local\\arena-probe-" + row["id"])
                argv = [sys.executable, "-B", str(Path(__file__).resolve()), probe.name, *argv]
            # Do not let a service grandchild's inherited pipe keep the owner
            # waiting for EOF after the actual command exited (Windows pg_ctl).
            if row["service"]:
                capture = tempfile.TemporaryFile()
            proc = subprocess.Popen(argv, cwd=cwd, env=child_env, stdin=subprocess.DEVNULL,
                                    stdout=capture or subprocess.PIPE, stderr=subprocess.STDOUT)
            row["pid"] = proc.pid
            self._save()
            cancel = None
            grace = min(self.grace, row["wall_s"] / 4)
            while True:
                p = self.snapshot()
                elapsed = p["monotonic"] - start["monotonic"]
                cpu = p["cpu_s"] - start["cpu_s"]
                if cancel is None and (self.uncertain or elapsed >= row["wall_s"] - grace
                                       or cpu >= row["cpu_s"]):
                    cancel = p["monotonic"]
                    row["cancel_at"] = p
                    row["reason"] = ("accounting lost" if self.uncertain else
                                     "CPU limit" if cpu >= row["cpu_s"] else "wall deadline")
                    if not row["cleanup"]:
                        stop.touch(exist_ok=False)
                    self._save()
                if (cancel is not None and not row["service"] and not row.get("forced")
                        and p["monotonic"] >= cancel + grace):
                    row["forced"] = True
                    if probe is not None:
                        probe.cancel_probe()
                    # Covers an unresponsive wrapper before it joins the
                    # probe job. This handle is never selected by a saved PID.
                    if proc.poll() is None:
                        proc.kill()
                try:
                    output, _ = proc.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
            row["returncode"] = proc.returncode
            row["status"] = "PASS" if not proc.returncode and cancel is None else "FAIL"
        except OSError as exc:
            row.update(status="FAIL", exception=type(exc).__name__, errno=exc.errno)
            if proc and proc.poll() is None:
                stop.touch(exist_ok=True)
                output, _ = proc.communicate()
                row["returncode"] = proc.returncode
        finally:
            if capture is not None:
                with capture:
                    capture.seek(0)
                    output = capture.read()
            if probe is not None:
                probe.close()
            end = row["after"] = self.snapshot()
            row["elapsed_s"] = end["monotonic"] - start["monotonic"]
            row["measured_cpu_s"] = end["cpu_s"] - start["cpu_s"]
            row["processes_created"] = (end["total_processes"] - start["total_processes"]
                                         if end["coverage"] == "complete" else None)
            if (self.uncertain or row["elapsed_s"] > row["wall_s"]
                    or row["measured_cpu_s"] > row["cpu_s"]):
                row["status"] = "FAIL"
                row.setdefault("reason", "accounting or command bound exceeded")
            self._save()
        return dict(row, output=output)

    def finish(self):
        if self._gate.locked() or self.data["state"] != "running":
            raise BudgetError("cannot finish an active command or a sealed run")
        end = self.snapshot()
        self.data.update(state="finished", cpu_coverage=end["coverage"],
                         budget_pass=not self.uncertain and end["active_processes"] == 1
                         and end["remaining_wall_s"] >= 0 and end["remaining_cpu_s"] >= 0
                         and not self.data.get("emergency_cleanup"))
        self._save()
        return self.data

    def __exit__(self, kind, value, tb):
        try:
            if self.data["state"] != "finished":
                s = self.snapshot()
                self.data["state"] = ("paused" if kind is None and not self.uncertain
                                      and s["active_processes"] == 1 else "incomplete")
                self._save()
        finally:
            self._release()


if __name__ == "__main__":
    # Thin child of the supervisor, never an SCC or database entry point.
    if len(sys.argv) < 3 or not sys.argv[1].startswith("Local\\arena-probe-"):
        raise SystemExit(2)
    _probe = _Job(sys.argv[1], join=True)
    try:
        raise SystemExit(subprocess.call(sys.argv[2:]))
    finally:
        _probe.close()
