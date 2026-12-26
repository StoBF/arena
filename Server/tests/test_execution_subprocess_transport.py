"""Real Windows Selector-loop pipes, admission handshake and cancellation."""
import asyncio
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.services.battle_execution.dispatcher import _bounded_output
from app.services.battle_execution.subprocess_transport import create_worker_process, _ThreadedProcess


@unittest.skipUnless(sys.platform == "win32", "Windows-specific ASGI loop regression")
class WindowsWorkerTransportTests(unittest.TestCase):
    def selector(self, operation):
        with asyncio.Runner(loop_factory=asyncio.SelectorEventLoop) as runner:
            return runner.run(operation)

    def test_selector_preserves_input_after_containment_and_bounded_dual_output(self):
        async def check():
            from app.services.battle_execution.process_group import JobGroup
            with tempfile.TemporaryDirectory() as directory:
                marker = Path(directory) / "received-input"
                code = ("import sys,time,pathlib;data=sys.stdin.buffer.readline();"
                        "pathlib.Path(sys.argv[1]).write_text(str(len(data)));"
                        "time.sleep(.2);sys.stdout.buffer.write(b'o'*200000);"
                        "sys.stdout.flush();sys.stderr.buffer.write(b'e'*200000)")
                process = await create_worker_process(sys._base_executable, "-c", code, str(marker),
                    env=dict(os.environ), creationflags=subprocess.DETACHED_PROCESS)
                group = JobGroup(max_processes=2)
                reader = asyncio.create_task(_bounded_output(process))
                try:
                    await asyncio.sleep(.1)
                    self.assertFalse(marker.exists(), "No input reaches uncontained child")
                    group.assign(process.pid)
                    self.assertEqual(group.sample()["active_processes"], 1)
                    process.stdin.write(b'x' * 1048576 + b'\n')
                    await process.stdin.drain()
                    process.stdin.close()
                    beats = 0
                    while not reader.done():
                        await asyncio.sleep(.02)
                        beats += 1
                    stdout, stderr = await reader
                    self.assertGreater(beats, 2, "API event loop remains responsive during blocking pipes")
                    self.assertEqual(stdout, b'o' * 65536)
                    self.assertEqual(stderr, b'e' * 65536)
                    self.assertEqual(marker.read_text(), "1048577")
                    self.assertEqual(await process.wait(), 0)
                    self.assertEqual(group.sample()["active_processes"], 0)
                finally:
                    group.kill()
                    await process.wait()
                    await reader
                    group.close()
        self.selector(check())

    def test_cancelled_creation_reaps_uncontained_child_and_closes_pipes(self):
        async def check():
            entered, release = threading.Event(), threading.Event()
            created = []
            popen = subprocess.Popen

            def delayed(*args, **kwargs):
                entered.set()
                if not release.wait(3):
                    raise TimeoutError("test creation gate")
                process = popen(*args, **kwargs)
                created.append(process)
                return process

            with patch("app.services.battle_execution.subprocess_transport.subprocess.Popen", delayed):
                task = asyncio.create_task(create_worker_process(sys._base_executable, "-c",
                    "import sys;sys.stdin.buffer.readline()", env=dict(os.environ),
                    creationflags=subprocess.DETACHED_PROCESS))
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                task.cancel()
                await asyncio.sleep(.01)
                task.cancel()  # Repeated shutdown cancellation must not cancel cleanup.
                await asyncio.sleep(.01)
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            self.assertEqual(len(created), 1)
            self.assertIsNotNone(created[0].poll())
            self.assertTrue(all(pipe.closed for pipe in (created[0].stdin, created[0].stdout, created[0].stderr)))
        self.selector(check())

    def test_native_proactor_transport_is_preserved(self):
        async def check():
            process = await create_worker_process(sys._base_executable, "-c", "print('native')",
                env=dict(os.environ), creationflags=subprocess.DETACHED_PROCESS)
            self.assertNotIsInstance(process, _ThreadedProcess)
            process.stdin.close()
            stdout, stderr = await _bounded_output(process)
            self.assertEqual(stdout.strip(), b'native')
            self.assertEqual(stderr, b'')
            self.assertEqual(process.returncode, 0)
        asyncio.run(check())

    def test_other_spawn_failures_are_not_retried_through_another_transport(self):
        async def check():
            with patch("asyncio.create_subprocess_exec", AsyncMock(side_effect=PermissionError)), \
                    patch("app.services.battle_execution.subprocess_transport.subprocess.Popen") as popen:
                with self.assertRaises(PermissionError):
                    await create_worker_process("blocked", env={}, creationflags=0)
                popen.assert_not_called()
        self.selector(check())


if __name__ == "__main__":
    unittest.main()
