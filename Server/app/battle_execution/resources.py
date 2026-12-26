"""Small native process telemetry helper; no agent-wide process enumeration."""
import os
import sys


def process_resources(pid, handle=None):
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        psapi = ctypes.WinDLL("psapi", use_last_error=True)
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        owned = handle is None
        handle = handle or kernel.OpenProcess(0x1000 | 0x10, False, pid)
        if not handle:
            return None
        class Counters(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
                (name, ctypes.c_size_t) for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
        try:
            counters = Counters()
            counters.cb = ctypes.sizeof(counters)
            psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
            if not psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
                return None
            times = [wintypes.FILETIME() for _ in range(4)]
            kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            kernel.GetProcessTimes(handle, *(ctypes.byref(value) for value in times))
            cpu = sum((value.dwHighDateTime << 32) | value.dwLowDateTime for value in times[2:]) / 10_000_000
            return {"rss": counters.WorkingSetSize, "peak_rss": counters.PeakWorkingSetSize, "cpu": cpu}
        finally:
            if owned:
                kernel.CloseHandle(handle)
    try:
        from pathlib import Path
        stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return {"rss": int(stat[21]) * os.sysconf("SC_PAGE_SIZE"), "peak_rss": None,
                "cpu": (int(stat[11]) + int(stat[12])) / os.sysconf("SC_CLK_TCK")}
    except (OSError, IndexError, ValueError):
        return None


class ProcessMonitor:
    """Retain a Windows process handle to read actual final CPU after exit."""
    def __init__(self, pid):
        self.pid, self.handle = pid, None
        if sys.platform == "win32":
            import ctypes
            from ctypes import wintypes
            function = ctypes.windll.kernel32.OpenProcess
            function.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            function.restype = wintypes.HANDLE
            self.handle = function(0x1000 | 0x10, False, pid)

    def sample(self):
        return process_resources(self.pid, self.handle)

    def close(self):
        if self.handle:
            import ctypes
            from ctypes import wintypes
            function = ctypes.windll.kernel32.CloseHandle
            function.argtypes = [wintypes.HANDLE]
            function(self.handle)
            self.handle = None
