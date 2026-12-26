"""Subprocess I/O for Windows ASGI loops that cannot own pipe transports.

Uvicorn's reload/multi-worker mode can use SelectorEventLoop on Windows.
That loop has no asyncio subprocess transport. Keep the same isolated child
and containment handshake, using bounded pipe reads on executor threads only
on that unsupported path. No execution runs inside the API process.
"""
from __future__ import annotations

import asyncio
import subprocess
import sys


class _PipeReader:
    def __init__(self, stream):
        self.stream = stream

    async def read(self, size):
        data = await asyncio.to_thread(self.stream.read, size)
        if not data:
            self.stream.close()
        return data


class _PipeWriter:
    def __init__(self, stream):
        self.stream = stream
        self.pending = bytearray()

    def write(self, data):
        # The dispatcher writes only after all Job Object assignments succeed.
        self.pending.extend(data)

    async def drain(self):
        data = bytes(self.pending)
        self.pending.clear()

        def send():
            view = memoryview(data)
            while view:
                written = self.stream.write(view)
                if not written:
                    raise BrokenPipeError("worker input closed")
                view = view[written:]
            self.stream.flush()

        await asyncio.to_thread(send)

    def close(self):
        self.stream.close()


class _ThreadedProcess:
    def __init__(self, process):
        self.process = process
        self.pid = process.pid
        self.stdin = _PipeWriter(process.stdin)
        self.stdout = _PipeReader(process.stdout)
        self.stderr = _PipeReader(process.stderr)

    @property
    def returncode(self):
        return self.process.poll()

    async def wait(self):
        return await asyncio.to_thread(self.process.wait)

    def kill(self):
        self.process.kill()


async def create_worker_process(*command, env, creationflags):
    kwargs = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                  env=env, creationflags=creationflags)
    try:
        return await asyncio.create_subprocess_exec(*command, **kwargs)
    except NotImplementedError:
        if sys.platform != "win32":
            raise
    # A cancelled launch must not abandon an uncontained, pipe-blocked child.
    creation = asyncio.create_task(asyncio.to_thread(subprocess.Popen, list(command),
                                                    bufsize=0, **kwargs))
    try:
        process = await asyncio.shield(creation)
    except asyncio.CancelledError:
        async def reap_unassigned():
            try:
                abandoned = await creation
            except Exception:
                return
            try:
                abandoned.kill()
                await asyncio.to_thread(abandoned.wait)
            finally:
                for stream in (abandoned.stdin, abandoned.stdout, abandoned.stderr):
                    stream.close()

        cleanup = asyncio.create_task(reap_unassigned())
        # Shutdown can deliver another cancellation while Popen is finishing.
        # The unassigned child must still be reaped before this launch returns.
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                continue
        cleanup.result()
        raise
    return _ThreadedProcess(process)
