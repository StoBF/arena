"""Windows Job Object containment for the declared isolated worker host.

Venv Python may be a redirector spawning another interpreter. Contain, measure
and terminate the whole tree. A parent crash closes the owning handle in the OS.
Unsupported hosts fail admission rather than silently dropping containment.
"""
import ctypes
from ctypes import wintypes
import sys

from .contract import ExecutionError
from .resources import process_resources


class _BasicLimits(ctypes.Structure):
    _fields_ = [("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
        ("flags", wintypes.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
        ("active_limit", wintypes.DWORD), ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD)]


class _IO(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in ("reads", "writes", "other", "read_bytes", "write_bytes", "other_bytes")]


class _Limits(ctypes.Structure):
    _fields_ = [("basic", _BasicLimits), ("io", _IO), ("process_memory", ctypes.c_size_t),
        ("job_memory", ctypes.c_size_t), ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t)]


class _Accounting(ctypes.Structure):
    _fields_ = [(name, ctypes.c_longlong) for name in ("user", "kernel", "period_user", "period_kernel")] + [
        (name, wintypes.DWORD) for name in ("faults", "total_processes", "active_processes", "terminated_processes")]


class JobGroup:
    def __init__(self, *, name=None, max_processes=None):
        if max_processes is not None and (type(max_processes) is not int or not 1 <= max_processes <= 0xFFFFFFFF):
            raise ExecutionError("INVALID_EXECUTION_POLICY", "native process-count representation")
        if sys.platform != "win32":
            raise ExecutionError("EXECUTION_HOST_UNSUPPORTED", "Y containment currently qualified on Windows only")
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.api.CreateJobObjectW.restype = wintypes.HANDLE
        self.api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.api.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p]
        self.api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.api.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]
        self.api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        self.api.OpenProcess.restype = wintypes.HANDLE
        self.handle = self.api.CreateJobObjectW(None, name)
        already_exists = ctypes.get_last_error() == 183
        if not self.handle:
            raise ExecutionError("WORKER_CONTAINMENT_FAILED", "CreateJobObject")
        self.peak_rss = 0
        if already_exists and max_processes is not None:
            existing = _Limits()
            accounting = _Accounting()
            if (not self.api.QueryInformationJobObject(self.handle, 9, ctypes.byref(existing), ctypes.sizeof(existing), None)
                    or not self.api.QueryInformationJobObject(self.handle, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None)):
                self.close()
                raise ExecutionError("WORKER_CONTAINMENT_FAILED", "existing host limits")
            if existing.basic.active_limit != max_processes:
                self.close()
                raise ExecutionError("EXECUTION_POLICY_MISMATCH", "restart dispatchers to change host process ceiling")
        limits = _Limits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if max_processes is not None:
            limits.basic.flags |= 0x8  # JOB_OBJECT_LIMIT_ACTIVE_PROCESS
            limits.basic.active_limit = max_processes
        if not self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            self.close()
            raise ExecutionError("WORKER_CONTAINMENT_FAILED", "SetInformationJobObject")

    def assign(self, pid, *, capacity_backpressure=False):
        process = self.api.OpenProcess(0x100 | 0x1 | 0x1000, False, pid)
        if not process:
            raise ExecutionError("WORKER_CONTAINMENT_FAILED", "OpenProcess")
        try:
            if not self.api.AssignProcessToJobObject(self.handle, process):
                # Capture immediately: cleanup/native observations may change
                # the thread-local error. Only the shared host quota is a
                # retryable admission condition; other containment failures
                # (including private owner/attempt limits) stay fail-closed.
                error = ctypes.get_last_error()
                code = ("EXECUTION_HOST_CAPACITY_BUSY" if capacity_backpressure and error == 1816
                        else "WORKER_CONTAINMENT_FAILED")
                raise ExecutionError(code, f"AssignProcessToJobObject winerror={error}")
        finally:
            self.api.CloseHandle(process)

    def sample(self):
        accounting = _Accounting()
        if not self.api.QueryInformationJobObject(self.handle, 1, ctypes.byref(accounting), ctypes.sizeof(accounting), None):
            raise ExecutionError("WORKER_CONTAINMENT_FAILED", "job accounting")
        # Two passes tolerate a child starting between count and list reads.
        count = max(16, accounting.active_processes + 8)
        for _ in range(3):
            class Pids(ctypes.Structure):
                _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD), ("ids", ctypes.c_size_t * count)]
            values = Pids()
            if self.api.QueryInformationJobObject(self.handle, 3, ctypes.byref(values), ctypes.sizeof(values), None):
                pids = list(values.ids[:values.listed])
                break
            count = max(count * 2, values.assigned + 8)
        else:
            raise ExecutionError("WORKER_CONTAINMENT_FAILED", "job process list")
        members = [value for pid in pids if (value := process_resources(pid)) is not None]
        rss = sum(value["rss"] for value in members)
        self.peak_rss = max(self.peak_rss, rss)
        return {"rss": rss, "peak_rss_observed": self.peak_rss,
                "cpu": (accounting.user + accounting.kernel) / 10_000_000,
                "active_processes": accounting.active_processes, "total_processes": accounting.total_processes,
                "pids": pids, "measurement": "owned_job_tree_accounting"}

    def kill(self):
        if self.handle:
            self.api.TerminateJobObject(self.handle, 74)

    def close(self):
        if self.handle:
            self.api.CloseHandle(self.handle)
            self.handle = None
