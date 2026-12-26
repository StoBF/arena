"""Controller ordering/cancellation regressions, without real service mutations."""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server_control import lifecycle, postgres
from server_control.runtime import ControlRuntime


class ControllerStartupTests(unittest.TestCase):
    @staticmethod
    def healthy_response():
        return {"ok": True, "status_code": 200, "data": {
            "status": "ready", "ready": True, "code": "READY",
            "checks": {name: {"ok": True, "code": code} for name, code in (
                ("database", "DATABASE_OK"), ("schema", "SCHEMA_CURRENT"),
                ("combat_v2_authority", "AUTHORITY_CONFIGURATION_VALID"),
                ("redis", "REDIS_DISABLED"), ("startup", "STARTUP_COMPLETE"))}}}

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.runtime = ControlRuntime(self.root)
        self.runtime.python = Path(sys.executable)
        self.env = self.root / "Server" / "app.env"
        self.env.parent.mkdir()
        self.env.write_text("PORT=8081\n", encoding="utf-8")
        self.runtime.config = {"host": "127.0.0.1", "port": 8081, "base_url": "http://127.0.0.1:8081",
            "backend_root": str(self.env.parent), "config_file": str(self.env),
            "config_sha256": hashlib.sha256(self.env.read_bytes()).hexdigest(),
            "settings_module": str(self.env.parent / "app/core/config.py"), "settings_signature": "a" * 64,
            "database": {"kind": "postgresql", "host": "localhost", "port": 5432, "name": "fixture_test"}}
        self.process = MagicMock(pid=43001, returncode=None)
        self.process.poll.return_value = None
        self.process.stdout.readline.return_value = ""
        self.owner = MagicMock(pid=43001)
        self.owner.create_time.return_value = 2000.0
        self.owner.children.return_value = []
        self.events = []

    def dependency_receipt(self):
        return {"ok": True, "dependencies_ok": True, "python": sys.executable, "version": "fixture",
            "configuration_file": self.runtime.config["config_file"],
            **{name: self.runtime.config[name] for name in ("config_sha256", "settings_module", "settings_signature")}}

    def fixture(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        runtime = self.runtime
        stack.enter_context(patch("server_control.dependencies.ensure_runtime", side_effect=lambda *a, **k: self.events.append("dependencies") or self.dependency_receipt()))
        stack.enter_context(patch.object(runtime, "discover", side_effect=lambda: self.events.append("configuration") or runtime.config))
        # These fixtures isolate lifecycle ordering; actual backend import
        # compatibility has separate subprocess acceptance regressions.
        stack.enter_context(patch.object(runtime, "_check_backend_imports", return_value={"ok": True}))
        stack.enter_context(patch.object(runtime, "_port_free", return_value=True))
        stack.enter_context(patch.object(runtime, "_ready_listener_owned", return_value=True))
        stack.enter_context(patch.object(postgres, "start_existing", side_effect=lambda *a: self.events.append("postgres") or {"status": "RUNNING", "reason": "owned fixture"} ))
        stack.enter_context(patch.object(runtime, "_wait_postgres_usable"))
        stack.enter_context(patch.object(runtime, "_register_api", side_effect=lambda: setattr(runtime, "_launched_target", json.loads(json.dumps(runtime._target())))))
        stack.enter_context(patch("server_control.runtime.psutil.Process", return_value=self.owner))
        stack.enter_context(patch.object(runtime, "_read_output"))
        def request(path, **kwargs):
            if path == "/health/ready":
                return self.healthy_response()
            return {"ok": True, "data": {"identity": {"pid": 43001, "repository_root": str(self.root),
                                                          "backend_root": str(runtime.backend_root), "managed": True}}}
        stack.enter_context(patch.object(runtime, "_request", side_effect=request))
        preparation = stack.enter_context(patch.object(runtime, "_prepare_database", side_effect=lambda **k: self.events.append("plan" if k.get("plan_only") else "prepare") or {"ok": True, "needs_upgrade": False}))
        spawn = stack.enter_context(patch("server_control.runtime.subprocess.Popen", side_effect=lambda *a, **k: self.events.append("api") or self.process))
        return preparation, spawn

    def test_preparation_completes_before_api_is_created(self):
        _, spawn = self.fixture()
        result = self.runtime.start()
        self.assertTrue(result["ok"], result)
        self.assertEqual(self.events, ["dependencies", "configuration", "postgres", "prepare", "api"])
        self.assertEqual(spawn.call_count, 1)

    def test_missing_route_fails_after_import_without_readiness_timeout(self):
        _, spawn = self.fixture()
        with patch.object(self.runtime, "_request", return_value={"ok": False, "status_code": 404,
                          "data": {"detail": "Not Found"}}) as request, patch("server_control.runtime.time.sleep") as sleep:
            result = self.runtime.start()
        self.assertFalse(result["ok"])
        self.assertEqual(result["preparation_state"]["code"], "READINESS_ROUTE_FAILED")
        self.assertIn("GET /health/ready", result["error"])
        self.assertIn("404", result["error"])
        self.assertIn(str(self.runtime.log_path), result["error"])
        self.assertEqual(spawn.call_count, 1)
        self.assertEqual(request.call_count, 1)
        sleep.assert_not_called()

    def test_incomplete_or_contradictory_response_cannot_be_ready(self):
        for key in ("status", "code", "ready", "checks"):
            response = self.healthy_response()
            del response["data"][key]
            self.assertFalse(ControlRuntime.readiness_check(response)["ok"], key)
        for name in self.healthy_response()["data"]["checks"]:
            response = self.healthy_response()
            response["data"]["checks"][name]["ok"] = False
            self.assertFalse(ControlRuntime.readiness_check(response)["ok"], name)
            del response["data"]["checks"][name]
            self.assertFalse(ControlRuntime.readiness_check(response)["ok"], name)
        response = self.healthy_response()
        response["status_code"] = 503
        self.assertFalse(ControlRuntime.readiness_check(response)["ok"])

    def test_preparation_failure_never_launches_api(self):
        preparation, spawn = self.fixture()
        preparation.side_effect = RuntimeError("backup failed at exact stage")
        result = self.runtime.start()
        self.assertFalse(result["ok"])
        self.assertIn("backup failed", result["error"])
        self.assertEqual(spawn.call_count, 0)

    def test_change_between_initial_snapshot_and_discovery_stops_before_postgres(self):
        _, spawn = self.fixture()
        def discovery():
            self.env.write_text("PORT=8081\nREDIS_URL=redis://127.0.0.1:63999/0\n", encoding="utf-8")
            self.runtime.config.update(config_sha256=hashlib.sha256(self.env.read_bytes()).hexdigest(), settings_signature="b" * 64)
            return self.runtime.config
        with patch.object(self.runtime, "discover", side_effect=discovery):
            result = self.runtime.start()
        self.assertFalse(result["ok"], result)
        self.assertEqual(spawn.call_count, 0)
        self.assertNotIn("postgres", self.events)
        self.assertEqual(result["preparation_state"]["code"], "BACKEND_CONFIGURATION_CHANGED_DURING_START")
        self.assertIn("REDIS_URL=", self.env.read_text(encoding="utf-8"))

    def test_changed_settings_module_between_children_is_rejected(self):
        _, spawn = self.fixture()
        def discovery():
            self.runtime.config["settings_module"] = str(self.root / "foreign/core/config.py")
            return self.runtime.config
        with patch.object(self.runtime, "discover", side_effect=discovery):
            result = self.runtime.start()
        self.assertFalse(result["ok"], result)
        self.assertEqual(spawn.call_count, 0)
        self.assertIn("settings_module", result["error"])

    def test_incomplete_configuration_receipt_never_enters_discovery(self):
        self.fixture()
        with patch("server_control.dependencies.ensure_runtime", return_value={"ok": True}), \
                patch.object(self.runtime, "discover") as discovery:
            result = self.runtime.start()
        self.assertFalse(result["ok"])
        discovery.assert_not_called()

    def test_second_start_reuses_healthy_owned_server_with_plan_only(self):
        preparation, spawn = self.fixture()
        self.assertTrue(self.runtime.start()["ok"])
        result = self.runtime.start()
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["reused"])
        self.assertEqual([call.kwargs for call in preparation.call_args_list], [{}, {"plan_only": True}])
        self.assertEqual(spawn.call_count, 1)

    def test_changed_configuration_cannot_reuse_a_foreign_ready_endpoint(self):
        preparation, spawn = self.fixture()
        self.assertTrue(self.runtime.start()["ok"])
        self.runtime.config["port"] = 8082
        self.runtime.config["base_url"] = "http://127.0.0.1:8082"
        with patch.object(self.runtime, "_port_free", return_value=False), \
                patch.object(self.runtime, "_ready_listener_owned", return_value=False):
            result = self.runtime.start()
        self.assertFalse(result["ok"], result)
        self.assertEqual(spawn.call_count, 1)
        self.assertEqual(preparation.call_count, 1)
        self.assertTrue(self.runtime.owned)
        self.process.stdin.write.assert_not_called()

    def test_nested_database_target_is_frozen_after_launch(self):
        self.fixture()
        self.assertTrue(self.runtime.start()["ok"])
        target = self.runtime._launched_target
        self.runtime.config["database"]["name"] = "different_fixture_test"
        self.assertEqual(target["database"]["name"], "fixture_test")

    def test_stop_after_prepare_boundary_prevents_pending_api_launch(self):
        preparation, spawn = self.fixture()
        def prepared_then_stop(**kwargs):
            self.runtime.request_stop()
            return {"ok": True, "needs_upgrade": False, "backup_path": "kept fixture backup"}
        preparation.side_effect = prepared_then_stop
        result = self.runtime.start()
        self.assertFalse(result["ok"])
        self.assertEqual(spawn.call_count, 0)

    def test_stop_cancels_waiter_before_it_enters_start_implementation(self):
        entered = threading.Event()
        results = []
        def queued():
            entered.set()
            results.append(self.runtime.start())
        with lifecycle.startup_lock(self.runtime.directory), \
                patch("server_control.dependencies.ensure_runtime") as dependency, \
                patch.object(self.runtime, "_start_impl") as implementation:
            thread = threading.Thread(target=queued)
            thread.start()
            self.assertTrue(entered.wait(2))
            # Wait only for this known contender to enter its lock loop.
            time.sleep(.15)
            self.runtime.request_stop()
            thread.join(3)
            self.assertFalse(thread.is_alive())
        self.assertFalse(results[0]["ok"])
        self.assertEqual(dependency.call_count, 0)
        self.assertEqual(implementation.call_count, 0)

    def test_stop_between_ui_click_and_worker_cancels_that_same_click(self):
        action = self.runtime.start_action()
        self.runtime.request_stop()
        with patch("server_control.dependencies.ensure_runtime") as dependency, \
                patch.object(self.runtime, "_start_impl") as implementation:
            result = action()
        self.assertFalse(result["ok"])
        self.assertEqual(dependency.call_count, 0)
        self.assertEqual(implementation.call_count, 0)

    def test_successful_protocol_cannot_hide_nonzero_preparation_exit(self):
        self.runtime._start_generation = lifecycle.generation(self.runtime.directory)
        self.runtime._configuration_digest = self.runtime.config["config_sha256"]
        child = MagicMock(returncode=7)
        child.poll.return_value = 7
        child.stdout = io.StringIO(json.dumps({"event": "result", "ok": True,
            "complete": True, "code": "DATABASE_PREPARED", "stage": "prepared"}) + "\n")
        with patch("server_control.startup.subprocess.Popen", return_value=child):
            with self.assertRaises(RuntimeError) as error:
                self.runtime._prepare_database()
        self.assertIn("7", str(error.exception))

    def failed_readiness(self, checks):
        return {"ok": False, "status_code": 503, "data": {"status": "not_ready", "ready": False,
            "code": "NOT_READY", "checks": checks}}

    def assert_terminal_readiness(self, failed_check):
        _, spawn = self.fixture()
        health = self.failed_readiness({failed_check: {"ok": False, "code": "EXPECTED_TERMINAL_FAILURE"}})
        with patch.object(self.runtime, "_request", return_value=health) as request, \
                patch("server_control.runtime.time.sleep") as sleep:
            result = self.runtime.start()
        self.assertFalse(result["ok"], result)
        self.assertEqual(spawn.call_count, 1)
        self.assertEqual(request.call_count, 1)
        sleep.assert_not_called()
        self.assertIn("EXPECTED_TERMINAL_FAILURE", result["error"])

    def test_database_readiness_failure_is_terminal_without_70_second_wait(self):
        self.assert_terminal_readiness("database")

    def test_schema_readiness_failure_is_terminal_without_70_second_wait(self):
        self.assert_terminal_readiness("schema")

    def test_failed_required_task_is_terminal_without_70_second_wait(self):
        _, spawn = self.fixture()
        health = self.failed_readiness({"startup": {"ok": False, "code": "BACKGROUND_TASKS_NOT_READY"}})
        def request(path, **kwargs):
            if path == "/health/ready":
                return health
            return {"ok": True, "data": {"startup": {"checks": {"background_tasks": True,
                "startup_failure": False}, "tasks": {"cleanup_task": {"present": True, "done": True}}}}}
        with patch.object(self.runtime, "_request", side_effect=request) as requests, \
                patch("server_control.runtime.time.sleep") as sleep:
            result = self.runtime.start()
        self.assertFalse(result["ok"], result)
        self.assertEqual(spawn.call_count, 1)
        self.assertEqual(requests.call_count, 2)
        sleep.assert_not_called()
        self.assertIn("BACKGROUND_TASKS_NOT_READY", result["error"])

    def test_failed_lifespan_is_terminal_without_70_second_wait(self):
        self.fixture()
        health = self.failed_readiness({"startup": {"ok": False, "code": "BACKGROUND_TASKS_NOT_READY"}})
        def request(path, **kwargs):
            return health if path == "/health/ready" else {"ok": True, "data": {"startup": {
                "checks": {"background_tasks": True, "startup_failure": True}, "tasks": {}}}}
        with patch.object(self.runtime, "_request", side_effect=request), \
                patch("server_control.runtime.time.sleep") as sleep:
            result = self.runtime.start()
        self.assertFalse(result["ok"], result)
        sleep.assert_not_called()

    def test_first_worker_heartbeat_is_transient_then_ready(self):
        _, spawn = self.fixture()
        reads = []
        def request(path, **kwargs):
            if path == "/health/ready":
                reads.append(path)
                if len(reads) == 1:
                    return self.failed_readiness({"startup": {"ok": False, "code": "BACKGROUND_TASKS_NOT_READY"}})
                return self.healthy_response()
            return {"ok": True, "data": {"identity": {"pid": 43001, "repository_root": str(self.root),
                                                          "backend_root": str(self.runtime.backend_root), "managed": True},
                "startup": {"checks": {"background_tasks": True, "startup_failure": False},
                            "tasks": {"crafting_task": {"present": True, "done": False}}}}}
        with patch.object(self.runtime, "_request", side_effect=request), \
                patch("server_control.runtime.time.sleep") as sleep:
            result = self.runtime.start()
        self.assertTrue(result["ok"], result)
        self.assertEqual(spawn.call_count, 1)
        self.assertEqual(len(reads), 2)
        sleep.assert_called_once_with(.35)

    def simulate_owned_process_exit(self):
        self.process.poll.side_effect = lambda: self.process.returncode
        def wait(**kwargs):
            self.process.returncode = 0
            return 0
        self.process.wait.side_effect = wait
        def spawn(*args, **kwargs):
            self.events.append("api")
            self.process.returncode = None
            return self.process
        return spawn

    def test_stop_then_start_and_restart_use_same_full_preparation(self):
        preparation, spawn = self.fixture()
        spawn.side_effect = self.simulate_owned_process_exit()
        self.assertTrue(self.runtime.start()["ok"])
        self.assertTrue(self.runtime.stop()["ok"])
        self.assertFalse(self.runtime.owned)
        self.assertTrue(self.runtime.start()["ok"])
        self.assertTrue(self.runtime.restart()["ok"])
        self.assertEqual([call.kwargs for call in preparation.call_args_list], [{}, {}, {}])
        self.assertEqual(self.events.count("dependencies"), 3)
        self.assertEqual(self.events.count("postgres"), 3)
        self.assertEqual(spawn.call_count, 3)

    def test_free_changed_port_quiesces_owned_api_and_prepares_same_start(self):
        preparation, spawn = self.fixture()
        spawn.side_effect = self.simulate_owned_process_exit()
        self.assertTrue(self.runtime.start()["ok"])
        self.runtime.config["port"] = 8082
        self.runtime.config["base_url"] = "http://127.0.0.1:8082"
        result = self.runtime.start()
        self.assertTrue(result["ok"], result)
        self.assertEqual([call.kwargs for call in preparation.call_args_list], [{}, {}])
        self.assertEqual(spawn.call_count, 2)
        self.process.stdin.write.assert_called_once_with("stop\n")
        self.assertEqual(self.runtime._launched_target["port"], 8082)

    def test_gui_captured_restart_ticket_cancelled_before_worker_creates_no_api(self):
        preparation, spawn = self.fixture()
        spawn.side_effect = self.simulate_owned_process_exit()
        self.assertTrue(self.runtime.start()["ok"])
        action = self.runtime.start_action(restart=True)
        self.runtime.request_stop()
        result = action()
        self.assertFalse(result["ok"], result)
        self.assertEqual(result["status"], "OFFLINE")
        self.assertEqual(preparation.call_count, 1)
        self.assertEqual(spawn.call_count, 1)

    def real_configuration_fixture(self):
        # A tiny explicitly disposable installation copies the maintained
        # config/launcher source. Real imports/probe subprocesses run; no app
        # lifespan, PostgreSQL, migration, API or installer is invoked.
        launcher = Path(__file__).resolve().parents[2]
        source_server = launcher.parent / "Server"
        target_scripts = self.root / "scripts" / "server_control"
        target_scripts.mkdir(parents=True)
        for source in (launcher / "scripts" / "server_control").glob("*.py"):
            shutil.copy2(source, target_scripts / source.name)
        app = self.root / "Server" / "app"
        (app / "core").mkdir(parents=True)
        (app / "__init__.py").write_text("", encoding="utf-8")
        (app / "core" / "__init__.py").write_text("", encoding="utf-8")
        # The semantic supplied-connection probe executes the real migration
        # environment, which registers actual models before doing zero SQL.
        for source in (source_server / "app").rglob("*.py"):
            if any(part in {"__pycache__", ".venv", "venv", ".vscode", "tests"} for part in source.relative_to(source_server).parts):
                continue
            target = app.parent / source.relative_to(source_server)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)
        for relative in ("app/core/log_redaction.py", "app/database/base.py", "app/services/control_center_prepare.py",
                         "app/services/control_center_startup.py", "app/services/schema_version.py", "alembic.ini"):
            target = app.parent / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_server / relative, target)
        shutil.copytree(source_server / "migrations", app.parent / "migrations",
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        shutil.copy2(source_server / "requirements.txt", app.parent / "requirements.txt")
        database_url = "postgresql+asyncpg://fixture_user:fixture-private-only@127.0.0.1:65430/snapshot_target_test"
        self.env.write_text("APP_ENV=development\nJWT_SECRET_KEY=fixture-private-jwt-not-used\n"
            + "DATABASE_URL=" + database_url + "\nPORT=48083\nREDIS_URL=\nRUN_ALEMBIC_ON_STARTUP=false\n", encoding="utf-8")
        self.runtime.config = {}
        self.runtime.python = Path(sys.executable)
        return database_url

    def test_real_dependency_snapshot_and_config_probe_share_target_without_sql(self):
        database_url = self.real_configuration_fixture()
        snapshots = []
        script = ("import json;from app.core.config import settings;"
                  "print(json.dumps({'port':settings.PORT,'database':settings.DATABASE_URL}))")
        def discovery_only():
            configuration = self.runtime.discover()
            self.runtime._freeze_configuration()
            # Changing the original file cannot redirect the already prepared
            # child environment, and controller rejects the changed digest.
            self.env.write_text("PORT=48084\nDATABASE_URL=postgresql+asyncpg://wrong@localhost/wrong_test\n", encoding="utf-8")
            checked = subprocess.run([sys.executable, "-B", "-c", script], cwd=self.runtime.backend_root,
                env=self.runtime._environment(), capture_output=True, text=True, timeout=30)
            self.assertEqual(checked.returncode, 0, checked.stderr)
            snapshots.append((configuration, json.loads(checked.stdout)))
            self.runtime._check_configuration()
            return {"ok": True}
        operating_keys = ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
        clean = {key: value for key, value in os.environ.items() if key.upper() in operating_keys}
        with patch.dict(os.environ, clean, clear=True), \
                patch.object(self.runtime, "_start_impl", side_effect=discovery_only):
            result = self.runtime.start()
        self.assertFalse(result["ok"], result)
        self.assertEqual(len(snapshots), 1)
        configuration, child = snapshots[0]
        self.assertEqual(configuration["port"], 48083)
        self.assertEqual(configuration["database"]["name"], "snapshot_target_test")
        self.assertEqual(child, {"port": 48083, "database": database_url})
        self.assertFalse(self.runtime._dependency_state.get("repair_attempted", False))
        public = json.dumps({"result": result, "logs": self.runtime.logs()})
        self.assertNotIn("fixture-private-only", public)
        self.assertNotIn("fixture-private-jwt-not-used", public)

    def test_real_snapshot_rejects_new_dotenv_default_before_discovery_without_sql(self):
        self.real_configuration_fixture()
        # A previously absent Redis key is not in the private environment.
        # Re-reading the edited dotenv would introduce it only in discovery.
        self.env.write_text(self.env.read_text(encoding="utf-8").replace("REDIS_URL=\n", ""), encoding="utf-8")
        seen = []
        def discovery_only():
            with self.env.open("a", encoding="utf-8") as handle:
                handle.write("REDIS_URL=redis://127.0.0.1:63999/0\n")
            configuration = self.runtime.discover()
            seen.append(configuration)
            self.runtime._freeze_configuration()
            self.fail("A changed dotenv must be rejected before API or SQL preparation")
        operating_keys = ("SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP", "USERPROFILE", "APPDATA", "LOCALAPPDATA")
        clean = {key: value for key, value in os.environ.items() if key.upper() in operating_keys}
        with patch.dict(os.environ, clean, clear=True), patch.object(self.runtime, "_start_impl", side_effect=discovery_only):
            result = self.runtime.start()
        self.assertFalse(result["ok"], result)
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0]["redis_configured"])
        self.assertEqual(result["preparation_state"]["code"], "BACKEND_CONFIGURATION_CHANGED_DURING_START")
        self.assertIn("settings_signature", result["error"])
        self.assertIn("REDIS_URL=redis://127.0.0.1:63999/0", self.env.read_text(encoding="utf-8"))

    def test_two_runtime_windows_serialize_the_complete_start(self):
        second = ControlRuntime(self.root)
        second.python = Path(sys.executable)
        entered, release = threading.Event(), threading.Event()
        active = 0
        maximum = 0
        gate = threading.Lock()
        def implementation():
            nonlocal active, maximum
            with gate:
                active += 1
                maximum = max(maximum, active)
                entered.set()
            release.wait(3)
            with gate:
                active -= 1
            return {"ok": True}
        with patch("server_control.dependencies.ensure_runtime", return_value=self.dependency_receipt()), \
                patch.object(self.runtime, "_start_impl", side_effect=implementation), \
                patch.object(second, "_start_impl", side_effect=implementation):
            threads = [threading.Thread(target=runtime.start) for runtime in (self.runtime, second)]
            threads[0].start()
            self.assertTrue(entered.wait(2))
            threads[1].start()
            time.sleep(.15)
            release.set()
            for thread in threads:
                thread.join(4)
                self.assertFalse(thread.is_alive())
        self.assertEqual(maximum, 1)

    def test_os_lock_excludes_a_separate_python_process(self):
        # The parent's -X utf8 does not choose the redirected child's Windows
        # encoding. Keep pipes binary and serialize even the localized error
        # as ASCII-safe JSON. A reader failure must not look like exclusion.
        code = """
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from server_control.lifecycle import startup_lock
try:
    with startup_lock(Path(sys.argv[2]), timeout=.2):
        print("ACQUIRED")
except TimeoutError as exc:
    print(json.dumps({"outcome": "excluded", "error": type(exc).__name__,
                      "message": str(exc)}, ensure_ascii=True), file=sys.stderr)
    raise SystemExit(23)
"""
        command = [sys.executable, "-B", "-c", code, str(Path(__file__).resolve().parents[1]),
                   str(self.runtime.directory)]

        def contender(utf8):
            env = os.environ.copy()
            env.pop("PYTHONIOENCODING", None)
            env.pop("PYTHONUTF8", None)
            if utf8:
                env["PYTHONUTF8"] = "1"
            result = subprocess.run(command, env=env, capture_output=True, timeout=5)
            self.assertIsInstance(result.stdout, bytes, "Lock child stdout reader failed")
            self.assertIsInstance(result.stderr, bytes, "Lock child stderr reader failed")
            return result.returncode, result.stdout.decode("ascii"), result.stderr.decode("ascii")

        with lifecycle.startup_lock(self.runtime.directory):
            for utf8 in (False, True):
                with self.subTest(child_utf8=utf8):
                    status, stdout, stderr = contender(utf8)
                    self.assertEqual(status, 23)
                    self.assertNotIn("ACQUIRED", stdout)
                    error = json.loads(stderr)
                    self.assertEqual(error["outcome"], "excluded")
                    self.assertEqual(error["error"], "TimeoutError")
                    self.assertTrue(error["message"])
        # The same command must succeed once the parent releases the lock.
        status, stdout, stderr = contender(False)
        self.assertEqual(status, 0)
        self.assertEqual(stdout.strip(), "ACQUIRED")
        self.assertEqual(stderr, "")


if __name__ == "__main__":
    unittest.main()
