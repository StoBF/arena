"""Windows read-only package handles for an explicitly bounded source lifetime.

Only stdlib is imported: a trusted bootstrap can verify these bytes before loading
application modules. Existing source files cannot be written/deleted while held;
directory handles prohibit rename. Namespace additions are detected when the
inventory is verified, not by an atomic filesystem/PostgreSQL transaction. This
does not defend against a compromised OS, administrator, or Python process.
"""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import stat
import sys


class SourceFenceError(ValueError):
    def __init__(self, detail: str, *, code: str = "EXECUTION_SOURCE_MISMATCH"):
        self.code, self.detail = code, detail
        super().__init__(f"{code}: {detail}")


class _FileInformation(ctypes.Structure):
    _fields_ = [("attributes", wintypes.DWORD), ("created", wintypes.FILETIME),
        ("accessed", wintypes.FILETIME), ("written", wintypes.FILETIME),
        ("volume", wintypes.DWORD), ("size_high", wintypes.DWORD),
        ("size_low", wintypes.DWORD), ("links", wintypes.DWORD),
        ("index_high", wintypes.DWORD), ("index_low", wintypes.DWORD)]


class SourceFence:
    """Explicit acquire/verify/release of one local application source package."""
    def __init__(self, root=None):
        # resolve() would hide a symlink/junction before the reparse check.
        self.root = Path(os.path.abspath(os.fspath(root if root is not None else Path(__file__).absolute().parents[2])))
        self._handles = []
        self._snapshot = None
        self._api = None

    @property
    def active(self):
        return self._snapshot is not None

    @property
    def file_count(self):
        return len(self._snapshot[0]) if self._snapshot is not None else 0

    @property
    def directory_count(self):
        return len(self._snapshot[1]) if self._snapshot is not None else 0

    @staticmethod
    def _stat(path):
        value = path.lstat()
        if stat.S_ISLNK(value.st_mode) or getattr(value, "st_file_attributes", 0) & 0x400:
            raise SourceFenceError(f"reparse/symlink package path: {path}")
        return value

    def _inventory(self):
        for ancestor in reversed((self.root, *self.root.parents)):
            value = self._stat(ancestor)
            if not stat.S_ISDIR(value.st_mode):
                raise SourceFenceError(f"source ancestor is not a directory: {ancestor}")
        files, directories = {}, {}
        pending = [self.root]
        while pending:
            directory = pending.pop()
            value = self._stat(directory)
            if not stat.S_ISDIR(value.st_mode):
                raise SourceFenceError("package directory changed type")
            relative = directory.relative_to(self.root).as_posix()
            directories[relative] = (value.st_dev, value.st_ino)
            with os.scandir(directory) as entries:
                children = sorted(entries, key=lambda entry: entry.name)
            for entry in children:
                path = directory / entry.name
                value = self._stat(path)
                if entry.name.startswith(".") or entry.name == "__pycache__":
                    continue
                if stat.S_ISDIR(value.st_mode):
                    pending.append(path)
                elif path.suffix in {".py", ".json"}:
                    if not stat.S_ISREG(value.st_mode):
                        raise SourceFenceError(f"non-regular source file: {path}")
                    files[path.relative_to(self.root).as_posix()] = (
                        value.st_dev, value.st_ino, value.st_size, value.st_mtime_ns,
                        value.st_mode, getattr(value, "st_file_attributes", 0))
        if not files:
            raise SourceFenceError("empty source inventory")
        return files, directories

    def _native(self):
        if sys.platform != "win32":
            raise SourceFenceError("source handle fencing is qualified only on Windows",
                                   code="EXECUTION_HOST_UNSUPPORTED")
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
            ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        api.CreateFileW.restype = wintypes.HANDLE
        api.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(_FileInformation)]
        api.GetFileInformationByHandle.restype = wintypes.BOOL
        api.CloseHandle.argtypes = [wintypes.HANDLE]
        api.CloseHandle.restype = wintypes.BOOL
        return api

    def _hold(self, path, *, directory):
        # OPEN_REPARSE_POINT prevents following a reparse introduced after stat.
        flags = 0x00200000 | (0x02000000 if directory else 0)
        access, sharing = (0x80, 0x1 | 0x2) if directory else (0x80000000, 0x1)
        handle = self._api.CreateFileW(str(path), access, sharing, None, 3, flags, None)
        if handle == ctypes.c_void_p(-1).value or handle is None:
            error = ctypes.get_last_error()
            raise SourceFenceError(f"cannot fence source path (winerror={error}): {path}")
        self._handles.append(handle)
        info = _FileInformation()
        if not self._api.GetFileInformationByHandle(handle, ctypes.byref(info)):
            raise SourceFenceError(f"cannot verify fenced file handle: {path}")
        if info.attributes & 0x400 or bool(info.attributes & 0x10) != directory:
            raise SourceFenceError(f"fenced path changed type or became reparse: {path}")

    def acquire(self):
        if self.active:
            self.verify_inventory()
            return self
        try:
            self._api = self._native()
            before = self._inventory()
            for relative in sorted(before[1]):
                self._hold(self.root / relative, directory=True)
            for relative in sorted(before[0]):
                self._hold(self.root / relative, directory=False)
            if self._inventory() != before:
                raise SourceFenceError("source inventory changed during handle acquisition")
            self._snapshot = before
            return self
        except BaseException as exc:
            self.close()
            if isinstance(exc, OSError):
                raise SourceFenceError(f"source package access failed: {exc}") from exc
            raise

    def verify_inventory(self):
        if not self.active:
            raise SourceFenceError("source fence is not acquired")
        try:
            if self._inventory() != self._snapshot:
                raise SourceFenceError("source inventory changed while fenced")
        except OSError as exc:
            raise SourceFenceError(f"source inventory unavailable: {exc}") from exc

    def close(self):
        handles, self._handles = self._handles, []
        self._snapshot = None
        if self._api is not None:
            for handle in reversed(handles):
                self._api.CloseHandle(handle)

    def __enter__(self):
        return self.acquire()

    def __exit__(self, exc_type, exc, traceback):
        self.close()
