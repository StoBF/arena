"""One OS-owned startup gate per installation, including separate GUI processes."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import time


class StartupCancelled(RuntimeError):
    pass


def generation(directory: Path) -> bytes:
    try:
        return (directory / "stop-generation").read_bytes()
    except FileNotFoundError:
        return b""


def request_stop(directory: Path):
    directory.mkdir(parents=True, exist_ok=True)
    temporary = directory / f".stop-{os.getpid()}-{time.time_ns()}"
    temporary.write_bytes(os.urandom(24))
    temporary.replace(directory / "stop-generation")


@contextmanager
def startup_lock(directory: Path, *, cancelled=lambda: False, timeout=1800):
    """Lock is released by Windows on crash; never unlink a live lock file."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / "startup.lock").open("a+b") as stream:
        stream.seek(0, 2)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        deadline = time.monotonic() + timeout
        while True:
            if cancelled():
                raise StartupCancelled("START скасовано командою STOP; API не запускався.")
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Інший контролер ще виконує START або міграцію. Перегляньте журнал запуску.") from None
                time.sleep(.1)
        try:
            if cancelled():
                raise StartupCancelled("START скасовано командою STOP; API не запускався.")
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_UN)
