"""Real config subprocess pipeline; no SQL, API, installer or retained .env.

Maintained backend Python source and the actual migration graph are copied to
a temporary backend so the semantic Alembic probe can import real models. All
subprocesses use the actual interpreter, dependency imports, configuration
probe and ControlRuntime freeze method; app.main/lifespan are never started.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SCRIPTS = Path(__file__).resolve().parents[1]
WORKSPACE = SCRIPTS.parents[1]
SERVER = WORKSPACE / "Server"
sys.path.insert(0, str(SCRIPTS))
from server_control import dependencies
from server_control.runtime import ControlRuntime


PROBE = """
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from server_control.probe import inspect
print(json.dumps(inspect(Path(sys.argv[2]),full=False)))
"""
SETTINGS = """
import hashlib,json,sys
sys.path.insert(0,sys.argv[1])
from app.core.config import settings,configuration_file
print(json.dumps({'database_sha256':hashlib.sha256(settings.DATABASE_URL.encode()).hexdigest(),
 'host':settings.HOST,'port':settings.PORT,'redis_empty':not settings.REDIS_URL,
 'craft_worker_enabled':settings.CRAFT_WORKER_ENABLED,'configuration_file':str(configuration_file())}))
"""


class ConfigurationPipelineTests(unittest.TestCase):
    def test_real_private_pipeline_survives_original_edit_and_new_default_file(self):
        scratch = SERVER / "test-results"
        scratch.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="configuration-pipeline-", dir=scratch) as temporary:
            for explicit in (True, False):
                with self.subTest(explicit_file=explicit):
                    root = Path(temporary) / ("explicit installation" if explicit else "environment installation")
                    backend = root / "Server"
                    (backend / "app/core").mkdir(parents=True)
                    for source in (SERVER / "app").rglob("*.py"):
                        if any(part in {"__pycache__", ".venv", "venv", ".vscode", "tests"} for part in source.relative_to(SERVER).parts):
                            continue
                        target = backend / source.relative_to(SERVER)
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(source, target)
                    # The compatibility gate audits the actual installed
                    # source capabilities. Copy just those source files and
                    # migration graph, never a backend/runtime installation.
                    for relative in ("app/core/log_redaction.py", "app/database/base.py",
                                     "app/services/control_center_prepare.py", "app/services/control_center_startup.py",
                                     "app/services/schema_version.py", "alembic.ini"):
                        target = backend / relative
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(SERVER / relative, target)
                    shutil.copytree(SERVER / "migrations", backend / "migrations",
                                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
                    (backend / "requirements.txt").write_text("# Installer must never run in this healthy test.\n", encoding="utf-8")
                    environment = {key: value for key, value in os.environ.items() if key.upper() in {
                        "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC", "TEMP", "TMP", "USERPROFILE",
                        "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "HOMEDRIVE", "HOMEPATH", "NUMBER_OF_PROCESSORS",
                        "PROCESSOR_ARCHITECTURE", "OS"}}
                    environment.update(APP_ENV="development", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
                    secret = "isolated-never-public-freeze-marker"
                    database = f"postgresql+asyncpg://fixture:{secret}@127.0.0.1:55331/immutable_target_test"
                    values = {"DATABASE_URL": database, "HOST": "127.0.0.1", "PORT": "18081",
                              "JWT_SECRET_KEY": "isolated-pipeline-jwt-never-authenticates-anywhere"}
                    original = backend / "operator settings/selected.env"
                    if explicit:
                        original.parent.mkdir()
                        original.write_text("\n".join(f"{key}={value}" for key, value in values.items()) + "\n", encoding="utf-8")
                        environment["ARENA_ENV_FILE"] = str(original)
                    else:
                        environment.update(values)
                    state, logs = {}, []
                    receipt = self.private_inspection(backend, environment, state, logs)
                    self.assertTrue(receipt["ok"])
                    self.assertTrue(receipt["driver"]["ok"])
                    self.assertEqual(receipt["driver"]["driver"], "asyncpg")
                    self.assertFalse(receipt["repair_attempted"])
                    public = self.child("first probe", PROBE, [str(SCRIPTS), str(root)], environment, backend)
                    self.assertTrue(public["ok"], "Real configuration probe failed")
                    public_again = self.child("repeat probe", PROBE, [str(SCRIPTS), str(root)], environment, backend)
                    self.assertTrue(public_again["ok"], "Second real configuration probe failed")
                    self.assertEqual(public["config"]["settings_signature"], public_again["config"]["settings_signature"],
                                     "Generated worker IDs made equivalent fresh-process targets differ")
                    runtime = ControlRuntime(root)
                    runtime.python = Path(sys.executable)
                    runtime._startup_environment = environment
                    runtime._dependency_state = state
                    runtime.config = public["config"]
                    runtime._remember_initial_configuration(receipt)
                    runtime._freeze_configuration()
                    frozen = runtime._environment()
                    frozen_file = Path(frozen["ARENA_ENV_FILE"])
                    self.assertTrue(frozen_file.is_file())
                    self.assertNotEqual(frozen_file, original)
                    self.assertFalse(secret in frozen_file.read_text(encoding="utf-8"), "Secret persisted in frozen dotenv")
                    injected = "\n".join([
                        "DATABASE_URL=postgresql+asyncpg://other:other-secret@localhost:5432/foreign_test",
                        "HOST=0.0.0.0", "PORT=19999", "REDIS_URL=redis://localhost:6379/9",
                        "CRAFT_WORKER_ENABLED=false", "JWT_SECRET_KEY=foreign-pipeline-secret-never-used",
                    ]) + "\n"
                    if explicit:
                        original.write_text(injected, encoding="utf-8")
                    # Simulate the missing-default-file edge without touching
                    # the real installation's Server/app.env or app/.env.
                    (backend / "app.env").write_text(injected, encoding="utf-8")
                    snapshot = self.child("frozen settings", SETTINGS, [str(backend)], frozen, backend)
                    self.assertEqual(snapshot["database_sha256"], hashlib.sha256(database.encode()).hexdigest())
                    self.assertEqual(snapshot["host"], "127.0.0.1")
                    self.assertEqual(snapshot["port"], 18081)
                    self.assertTrue(snapshot["redis_empty"], "Previously unset setting injected by a changed dotenv")
                    self.assertTrue(snapshot["craft_worker_enabled"], "Default worker setting changed after freeze")
                    self.assertEqual(Path(snapshot["configuration_file"]), frozen_file)
                    self.assertFalse(secret in json.dumps(receipt) + json.dumps(public) + "\n".join(logs),
                                     "Secret leaked through a public receipt/log")
                    self.assertFalse("_effective_environment" in receipt, "Private environment leaked in public receipt")
                    if explicit:
                        with self.assertRaises(RuntimeError):
                            runtime._check_configuration()

    def private_inspection(self, backend, environment, state, logs):
        # Run the actual private check exactly once, with its normal 35 s
        # limit. A separate public preflight both warms imports and cannot
        # guarantee that ensure_runtime won't subsequently attempt pip.
        capture = dependencies._capture
        expected = [Path(sys.executable).resolve(), "-B", Path(dependencies.__file__).resolve(),
                    "--inspect", "--backend", backend.resolve(), "--private-environment"]

        def inspect_only(arguments, **kwargs):
            if arguments != expected:
                self.fail("Only a private dependency inspection is permitted; installer blocked")
            return capture(arguments, **kwargs)

        started = time.monotonic()
        with patch.object(dependencies, "_capture", inspect_only):
            try:
                return dependencies.ensure_runtime(Path(sys.executable), backend, environment,
                                                   state=state, log=logs.append)
            except dependencies.DependencyError as exc:
                code = exc.receipt.get("code")
                reason = code if code in ("DEPENDENCY_INSPECTION_TIMEOUT", "DEPENDENCY_PROBE_EXIT_FAILED",
                                          "BACKEND_SOURCE_INCOMPLETE") else "verification failed"
                raise self.failureException(
                    f"Private inspection: {reason} after {time.monotonic() - started:.2f}s") from None

    def child(self, phase, code, arguments, environment, cwd):
        # No decoding in background reader threads. Never include a raw
        # command, private child output or credentials in a failure message.
        started = time.monotonic()
        try:
            result = subprocess.run([sys.executable, "-B", "-c", code, *arguments], cwd=cwd,
                                    env=environment, capture_output=True, timeout=35,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired:
            raise self.failureException(f"{phase}: timed out after {time.monotonic() - started:.2f}s") from None
        for stream in ("stdout", "stderr"):
            raw = getattr(result, stream)
            if not isinstance(raw, bytes):
                self.fail(f"{phase}: {stream} reader failed")
            try:
                raw.decode("utf-8")
            except UnicodeDecodeError as exc:
                raise self.failureException(f"{phase}: invalid UTF-8 in {stream} at byte {exc.start}") from None
        self.assertEqual(result.returncode, 0, f"{phase}: nonzero exit after {time.monotonic() - started:.2f}s")
        try:
            return json.loads(result.stdout.strip().splitlines()[-1])
        except (IndexError, json.JSONDecodeError):
            raise self.failureException(f"{phase}: missing or malformed JSON") from None

    def test_pipeline_child_rejects_bad_exit_and_reader_failures(self):
        for status, stderr, reason in ((1, b"", "nonzero exit"), (0, None, "reader failed"),
                                       (0, bytes([255]), "invalid UTF-8")):
            result = subprocess.CompletedProcess([], status, b'{"ok":true}', stderr)
            with self.subTest(reason=reason), patch.object(subprocess, "run", return_value=result):
                with self.assertRaisesRegex(AssertionError, reason):
                    self.child("fixture", "", [], {}, SERVER)


if __name__ == "__main__":
    unittest.main()
