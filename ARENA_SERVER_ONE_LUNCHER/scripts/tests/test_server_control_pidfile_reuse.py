"""Read-only/mocked regressions for the deployed Windows launcher.

This never starts PostgreSQL or an API.  Binary/version, process, listener and
pg_ctl observations below are controlled fixtures; they do not prove laptop SQL.
"""
from __future__ import annotations

from pathlib import Path
import importlib.util
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server_control import postgres
from server_control.runtime import ControlRuntime


class ApplicationFrameHostPidReuseTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "pgsql"
        self.data = self.home / "data"
        (self.home / "bin").mkdir(parents=True)
        self.data.mkdir()
        for name in ("postgres.exe", "pg_ctl.exe", "pg_controldata.exe"):
            (self.home / "bin" / name).touch()
        for name in ("postgresql.conf", "pg_hba.conf"):
            (self.data / name).touch()
        for name in ("base", "global", "pg_wal"):
            (self.data / name).mkdir()
        (self.data / "global/pg_control").touch()
        (self.data / "PG_VERSION").write_text("17\n", encoding="ascii")
        self.config = {"database": {"kind": "postgresql", "host": "localhost", "port": 5432, "name": "hero_manager"}}
        self.receipts = self.root / "receipts"
        self.pid_path = self.data / "postmaster.pid"
        self.pid_bytes = f"7036\n{self.data}\n1000\n5432\n\nlocalhost\n".encode("utf-8")
        self.pid_path.write_bytes(self.pid_bytes)
        os.utime(self.pid_path, (1000, 1000))
        self.inventory = {"services": [], "processes": [], "listeners": [], "errors": []}
        self.listeners = []
        # A controlled absolute path, not a claimed laptop measurement.
        self.foreign_exe = str(self.root / "Windows/System32/ApplicationFrameHost.exe")
        self.current = self.process(7036, "ApplicationFrameHost.exe", self.foreign_exe, 2000,
                                    [self.foreign_exe])
        self.start_calls = []
        self.command_patch = patch.object(postgres, "_command", side_effect=self.command)
        self.inventory_patch = patch.object(postgres, "_inventory", side_effect=lambda: self.inventory)
        self.listeners_patch = patch.object(postgres, "_port_listeners", side_effect=lambda *_: list(self.listeners))
        self.process_patch = patch.object(postgres.psutil, "Process", side_effect=lambda _pid: self.current)
        for item in (self.command_patch, self.inventory_patch, self.listeners_patch, self.process_patch):
            item.start()
            self.addCleanup(item.stop)

    @staticmethod
    def process(pid, name, executable, created, arguments):
        process = Mock(pid=pid, info={"pid": pid, "name": name})
        process.name.return_value = name
        process.exe.return_value = str(executable)
        process.create_time.return_value = created
        process.is_running.return_value = True
        process.cmdline.return_value = arguments
        return process

    def exact_process(self, pid=8044):
        self.pid_path.write_text(f"{pid}\n{self.data}\n1000\n5432\n\nlocalhost\n", encoding="utf-8")
        return self.process(pid, "postgres.exe", self.home / "bin/postgres.exe", 1000.25,
                            [str(self.home / "bin/postgres.exe"), "-D", str(self.data)])

    def command(self, arguments, **_kwargs):
        if "start" in arguments:
            self.assertEqual(self.pid_path.read_bytes(), self.pid_bytes)
            self.start_calls.append(list(arguments))
            self.current = self.exact_process()
            self.listeners[:] = [{"host": "127.0.0.1", "port": 5432, "pid": self.current.pid}]
            return "server started"
        if "--version" in arguments:
            return f"{Path(arguments[0]).stem} (PostgreSQL) 17.2"
        if "-C" in arguments:
            return str(self.data) if arguments[arguments.index("-C") + 1] == "data_directory" else "5432"
        return "Database system identifier: 7399690671234567890"

    def approve(self):
        diagnostic = postgres.diagnose(self.root, self.config)
        return postgres.approve_existing(self.root, self.config, self.receipts,
            expected_identity=diagnostic["configured_cluster"]["approval_identity"])

    def test_application_frame_host_reusing_pid_is_stopped_not_bad_postgres(self):
        self.assertGreater(self.current.create_time(), self.pid_path.stat().st_mtime)
        result = postgres.observe(self.root, self.config)
        self.assertEqual(result["status"], "STOPPED", result)
        self.assertTrue(result["stale_pid_file"])
        self.assertNotIn("identity", result)
        evidence = result["pid_evidence"]
        self.assertEqual(evidence["code"], "FOREIGN_LIVE_PID")
        self.assertEqual(evidence["pid_file"]["mtime_utc"], "1970-01-01T00:16:40+00:00")
        self.assertEqual(evidence["pid_file"]["recorded_start"], 1000)
        self.assertEqual(evidence["process"], {"pid": 7036, "executable": self.foreign_exe,
            "name": "ApplicationFrameHost.exe", "created": 2000})
        self.assertEqual(self.pid_path.read_bytes(), self.pid_bytes)
        self.assertEqual(self.start_calls, [])

    def test_approval_then_single_start_and_repeated_start_reuses_postgres(self):
        first = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(first["status"], "AWAITING_POSTGRES_APPROVAL", first)
        self.assertFalse(first["attempted"])
        self.assertEqual(self.pid_path.read_bytes(), self.pid_bytes)
        self.approve()
        result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "STARTED", result)
        self.assertEqual(len(self.start_calls), 1)
        repeated = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(repeated["status"], "RUNNING", repeated)
        self.assertFalse(repeated["attempted"])
        self.assertEqual(len(self.start_calls), 1)

    def test_exact_starting_process_waits_without_second_pg_ctl(self):
        self.current = self.exact_process()
        observed = postgres.observe(self.root, self.config)
        self.assertEqual(observed["status"], "UNKNOWN", observed)
        self.assertEqual(observed["identity"]["pid"], 8044)
        self.assertTrue(ControlRuntime._same_starting_cluster(observed, observed["identity"]))
        result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertFalse(result["attempted"])
        self.assertEqual(self.start_calls, [])

    def test_exact_running_process_is_reused_without_approval_or_launch(self):
        self.current = self.exact_process()
        self.listeners[:] = [{"host": "127.0.0.1", "port": 5432, "pid": 8044}]
        result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "RUNNING", result)
        self.assertFalse(result["attempted"])
        self.assertEqual(self.start_calls, [])
        self.assertFalse(self.receipts.exists())

    def test_foreign_listener_is_an_actionable_conflict_not_stopped(self):
        self.listeners[:] = [{"host": "127.0.0.1", "port": 5432, "pid": 9000}]
        result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertEqual(result["observation"]["status"], "ERROR")
        self.assertFalse(result["attempted"])
        self.assertEqual(self.start_calls, [])
        self.assertEqual(self.pid_path.read_bytes(), self.pid_bytes)

    def test_access_denied_cannot_establish_foreign_process_identity(self):
        self.current.exe.side_effect = psutil.AccessDenied(7036)
        observed = postgres.observe(self.root, self.config)
        self.assertEqual(observed["status"], "UNKNOWN", observed)
        result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertFalse(result["attempted"])
        self.assertEqual(self.start_calls, [])

    def test_absent_pid_and_exit_during_inspection_remain_distinguishable(self):
        with patch.object(postgres.psutil, "Process", side_effect=psutil.NoSuchProcess(7036)):
            absent = postgres.observe(self.root, self.config)
        self.assertEqual(absent["status"], "STOPPED", absent)
        self.assertEqual(absent["pid_evidence"]["code"], "PID_ABSENT_AT_LOOKUP")
        self.current.exe.side_effect = psutil.NoSuchProcess(7036)
        late = postgres.observe(self.root, self.config)
        self.assertEqual(late["status"], "UNKNOWN", late)
        self.assertEqual(late["pid_evidence"]["code"], "EXITED_DURING_INSPECTION")
        self.assertEqual(self.pid_path.read_bytes(), self.pid_bytes)
        self.assertEqual(self.start_calls, [])

    def test_postgres_at_another_executable_path_is_not_the_application_host_case(self):
        self.current.name.return_value = "postgres.exe"
        self.current.exe.return_value = str(self.root / "other-postgres/bin/postgres.exe")
        result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertFalse(result["attempted"])
        self.assertEqual(self.start_calls, [])

    def test_inventory_denial_blocks_start_despite_foreign_pid(self):
        self.inventory["errors"].append("Process inventory: AccessDenied")
        result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertFalse(result["attempted"])
        self.assertEqual(self.start_calls, [])

    def test_selected_postmaster_without_listener_blocks_foreign_pid_start(self):
        self.inventory["processes"].append({"pid": 8044, "name": "postgres.exe",
            "executable": str(self.home / "bin/postgres.exe"), "data_directory": str(self.data)})
        result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertFalse(result["attempted"])
        self.assertEqual(self.start_calls, [])

    def test_service_ownership_keeps_portable_start_blocked(self):
        self.inventory["services"].append({"name": "postgresql-x64-17", "status": "stopped",
            "executable": str(self.home / "bin/pg_ctl.exe"), "data_directory": str(self.data)})
        result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertFalse(result["attempted"])
        self.assertEqual(self.start_calls, [])

    def test_conflicting_listener_appearing_at_final_diagnosis_prevents_launch(self):
        self.approve()
        original = postgres.diagnose
        calls = 0

        def recheck(*args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 2:
                self.listeners[:] = [{"host": "127.0.0.1", "port": 5432, "pid": 9000}]
            return original(*args, **kwargs)

        with patch.object(postgres, "diagnose", side_effect=recheck):
            result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertFalse(result["attempted"])
        self.assertEqual(self.start_calls, [])
        self.assertEqual(self.pid_path.read_bytes(), self.pid_bytes)

    def test_late_pid_change_to_starting_postmaster_prevents_pg_ctl(self):
        self.approve()
        original = postgres.diagnose
        calls = 0
        final_scan_pending = False

        def recheck(*args, **kwargs):
            nonlocal calls, final_scan_pending
            calls += 1
            result = original(*args, **kwargs)
            if calls == 2:
                final_scan_pending = True
            return result

        def inventory():
            nonlocal final_scan_pending
            if final_scan_pending:
                final_scan_pending = False
                self.current = self.exact_process()
            return self.inventory

        def command(arguments, **kwargs):
            if "start" in arguments:
                self.start_calls.append(list(arguments))
                return "already starting"
            return self.command(arguments, **kwargs)

        with patch.object(postgres, "diagnose", side_effect=recheck), \
                patch.object(postgres, "_inventory", side_effect=inventory), \
                patch.object(postgres, "_command", side_effect=command):
            result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertFalse(result["attempted"])
        self.assertEqual(result["observation"]["identity"]["pid"], 8044)
        self.assertEqual(self.start_calls, [])

    def test_pg_ctl_refusal_preserves_native_cause_log_path_and_original_pid_file(self):
        self.approve()

        def command(arguments, **kwargs):
            if "start" in arguments:
                self.start_calls.append(list(arguments))
                raise RuntimeError("FATAL: lock file postmaster.pid already exists; password=do-not-log-this")
            return self.command(arguments, **kwargs)

        with patch.object(postgres, "_command", side_effect=command):
            result = postgres.start_existing(self.root, self.config, self.receipts)
        self.assertEqual(result["status"], "BLOCKED", result)
        self.assertTrue(result["attempted"])
        self.assertFalse(result["started"])
        self.assertEqual(len(self.start_calls), 1)
        self.assertIn("FATAL: lock file postmaster.pid already exists", result["reason"])
        self.assertNotIn("do-not-log-this", result["reason"])
        self.assertEqual(result["log_path"], str(self.receipts / "postgres-start.log"))
        self.assertIn(result["log_path"], result["reason"])
        self.assertEqual(self.pid_path.read_bytes(), self.pid_bytes)

    def assert_service_probe_failure(self, failure):
        self.approve()
        service_data = self.root / "service configuration"
        service_data.mkdir()
        self.inventory["services"] = [{"name": "existing-postgresql", "status": "running",
            "executable": str(self.home / "bin/pg_ctl.exe"), "data_directory": str(service_data)}]

        def command(arguments, **kwargs):
            if "-C" in arguments and Path(arguments[-1]) == service_data:
                raise failure
            return self.command(arguments, **kwargs)

        with patch.object(postgres, "_command", side_effect=command):
            diagnostic = postgres.diagnose(self.root, self.config)
            result = postgres.start_existing(self.root, self.config, self.receipts)
        service = diagnostic["services"][0]
        self.assertEqual(service["data_directory_inspection_error"], type(failure).__name__)
        self.assertIn("Permission denied", service["data_directory_inspection_detail"])
        self.assertNotIn("do-not-log-this", str(diagnostic))
        self.assertIn("Permission denied", result["reason"])
        self.assertFalse(diagnostic["configured_cluster"]["eligible"])
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(result["attempted"])
        self.assertEqual(self.start_calls, [])
        self.assertEqual(self.pid_path.read_bytes(), self.pid_bytes)

    def test_service_probe_retains_native_reason_without_weakening_ownership(self):
        self.assert_service_probe_failure(RuntimeError(
            "postgres.exe exit 2: Permission denied; password=do-not-log-this"))

    def test_service_probe_timeout_retains_captured_native_reason(self):
        self.assert_service_probe_failure(subprocess.TimeoutExpired(
            ["postgres.exe", "-C", "data_directory"], 12,
            stderr="Permission denied; password=do-not-log-this"))


class RapidStartSerializationTests(unittest.TestCase):
    def test_three_concurrent_start_clicks_recheck_cluster_and_launch_api_once(self):
        with tempfile.TemporaryDirectory() as temporary:
            runtime = ControlRuntime(Path(temporary))
            entered, release = threading.Event(), threading.Event()
            results, failures, launches = [], [], []
            runtime.python = Path(sys.executable)
            runtime.config = {"host": "127.0.0.1", "port": 8081, "base_url": "http://127.0.0.1:8081",
                "database": {"kind": "postgresql", "host": "localhost", "port": 5432, "name": "hero_manager"}}
            identity = {"pid": 8044, "created": 1000.25, "executable": "fixture/postgres.exe",
                        "data_directory": "fixture/data", "port": 5432}
            process = MagicMock(pid=43001, returncode=None)
            process.poll.return_value = None
            process.stdout.readline.return_value = ""
            owner = MagicMock(pid=43001)
            owner.create_time.return_value = 2000.0
            owner.children.return_value = []

            def start_cluster(*_):
                entered.set()
                if not release.wait(5):
                    raise AssertionError("Controlled first START was not released")
                if not launches:
                    launches.append("one controlled initial pg_ctl mutation")
                return {"status": "RUNNING", "reason": "Exact selected cluster", "identity": identity}

            def request(path, **_kwargs):
                if path == "/health/ready":
                    return {"ok": True, "status_code": 200, "data": {
                        "status": "ready", "ready": True, "code": "READY",
                        "checks": {name: {"ok": True, "code": code} for name, code in (
                            ("database", "DATABASE_OK"), ("schema", "SCHEMA_CURRENT"),
                            ("combat_v2_authority", "AUTHORITY_CONFIGURATION_VALID"),
                            ("redis", "REDIS_DISABLED"), ("startup", "STARTUP_COMPLETE"))}}}
                return {"ok": True, "data": {"identity": {"pid": process.pid, "repository_root": str(runtime.root),
                                                               "backend_root": str(runtime.backend_root), "managed": True}}}

            def action():
                try:
                    results.append(runtime.start())
                except BaseException as exc:
                    failures.append(exc)

            with patch.object(runtime, "discover", return_value=runtime.config), \
                    patch("server_control.dependencies.ensure_runtime", return_value={"ok": True,
                        "python": sys.executable, "version": "fixture", "dependencies_ok": True,
                        "configuration_file": str(runtime.root / "Server/app/.env"), "config_sha256": None,
                        "settings_module": str(runtime.root / "Server/app/core/config.py"), "settings_signature": "pid-reuse-fixture"}), \
                    patch.object(runtime, "_freeze_configuration"), \
                    patch.object(runtime, "_check_configuration"), \
                    patch.object(runtime, "_check_backend_imports", return_value={"ok": True}), \
                    patch.object(runtime, "_register_api", side_effect=lambda: setattr(runtime, "_launched_target", runtime._target())), \
                    patch.object(runtime, "_ready_listener_owned", return_value=True), \
                    patch.object(runtime, "_prepare_database", side_effect=lambda **kwargs: {"ok": True, "needs_upgrade": False}) as preparation, \
                    patch.object(runtime, "_port_free", return_value=True), \
                    patch.object(postgres, "start_existing", side_effect=start_cluster) as start, \
                    patch.object(runtime, "_wait_postgres_usable", return_value={"ok": True}), \
                    patch.object(runtime, "_request", side_effect=request), \
                    patch("server_control.runtime.psutil.Process", return_value=owner), \
                    patch("server_control.runtime.subprocess.Popen", return_value=process) as spawn:
                threads = [threading.Thread(target=action) for _ in range(3)]
                threads[0].start()
                self.assertTrue(entered.wait(5))
                threads[1].start()
                threads[2].start()
                release.set()
                for thread in threads:
                    thread.join(5)
                    self.assertFalse(thread.is_alive())
            self.assertEqual(failures, [])
            self.assertEqual(len(results), 3)
            self.assertTrue(all(result["ok"] for result in results), results)
            self.assertEqual(start.call_count, 3)  # Every serialized START rechecks liveness.
            self.assertEqual(len(launches), 1)
            self.assertEqual([call.kwargs for call in preparation.call_args_list], [{}, {"plan_only": True}, {"plan_only": True}])
            self.assertEqual(spawn.call_count, 1)


class LauncherImportProvenanceTests(unittest.TestCase):
    def test_bootstrap_package_import_resolves_to_the_same_postgres_source(self):
        launcher = Path(__file__).resolve().parents[2]
        with patch.object(sys, "path", [str(launcher), *sys.path]):
            spec = importlib.util.find_spec("scripts.server_control.postgres")
        self.assertIsNotNone(spec)
        self.assertEqual(Path(spec.origin).resolve(), Path(postgres.__file__).resolve())
        self.assertEqual(Path(spec.origin).resolve(), launcher / "scripts/server_control/postgres.py")


if __name__ == "__main__":
    unittest.main()
