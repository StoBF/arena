"""Prerequisite tests; installers are mocked, never run against retained venvs."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server_control import dependencies


class DependenciesTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.backend = self.root / "Backend with spaces"
        (self.backend / "app").mkdir(parents=True)
        (self.backend / "app/main.py").touch()
        (self.backend / "requirements.txt").write_text("sqlalchemy[asyncio]\ngreenlet\n", encoding="utf-8")
        self.python = self.root / "Selected Python/python.exe"
        self.python.parent.mkdir()
        self.python.touch()
        self.state = {}
        self.messages = []
        self.healthy = {"ok": True, "checks": [], "missing": [], "driver": {"ok": True}}
        self.missing = {"ok": False, "repairable": True, "checks": [], "missing": ["greenlet"]}

    def run_ensure(self, **kwargs):
        return dependencies.ensure_runtime(self.python, self.backend, {"APP_ENV": "testing"},
                                           state=self.state, log=self.messages.append, **kwargs)

    def test_healthy_offline_never_calls_installer(self):
        with patch.object(dependencies, "_inspect", return_value=self.healthy), \
             patch.object(dependencies, "_capture") as installer:
            result = self.run_ensure()
        self.assertTrue(result["ok"])
        installer.assert_not_called()
        self.assertFalse(self.state.get("repair_attempted"))

    def test_missing_greenlet_installs_once_same_python_and_backend_then_rechecks(self):
        progress = []
        with patch.object(dependencies, "_inspect", side_effect=[self.missing, self.healthy]) as check, \
             patch.object(dependencies, "_capture", return_value=(0, "Successfully installed greenlet")) as install:
            result = self.run_ensure(install_timeout=123, progress=progress.append)
        self.assertTrue(result["ok"])
        self.assertTrue(self.state["repair_attempted"])
        self.assertEqual(check.call_count, 2)
        command = install.call_args.args[0]
        self.assertEqual(command[0], self.python.resolve())
        self.assertEqual(command[1:3], ["-m", "pip"])
        self.assertEqual(command[-2:], ["-r", self.backend / "requirements.txt"])
        self.assertEqual(install.call_args.kwargs["cwd"], self.backend.resolve())
        self.assertEqual(install.call_args.kwargs["env"]["APP_ENV"], "testing")
        self.assertEqual(install.call_args.kwargs["timeout"], 123)
        self.assertEqual([event["code"] for event in progress], ["DEPENDENCIES_VERIFY_RUNNING",
                         "DEPENDENCIES_INSTALL_RUNNING", "DEPENDENCIES_REVERIFY_RUNNING", "DEPENDENCIES_READY"])

    def test_failed_installer_is_not_repeated_by_another_start(self):
        with patch.object(dependencies, "_inspect", return_value=self.missing), \
             patch.object(dependencies, "_capture", return_value=(1, "Network unavailable")) as install:
            for _ in range(2):
                with self.assertRaises(dependencies.DependencyError):
                    self.run_ensure()
        self.assertEqual(install.call_count, 1)

    def test_successful_installer_still_requires_fresh_import_check(self):
        with patch.object(dependencies, "_inspect", side_effect=[self.missing, self.missing]), \
             patch.object(dependencies, "_capture", return_value=(0, "")):
            with self.assertRaises(dependencies.DependencyError) as raised:
                self.run_ensure()
        self.assertEqual(raised.exception.receipt["installer_exit_code"], 0)
        self.assertFalse(raised.exception.receipt["ok"])

    def test_configuration_error_does_not_invoke_installer(self):
        broken = {"ok": False, "repairable": False, "checks": [],
                  "driver": {"ok": False, "error": "ArgumentError"}}
        with patch.object(dependencies, "_inspect", return_value=broken), \
             patch.object(dependencies, "_capture") as installer:
            with self.assertRaises(dependencies.DependencyError):
                self.run_ensure()
        installer.assert_not_called()

    def test_missing_manifest_is_not_a_fallback_install(self):
        (self.backend / "requirements.txt").unlink()
        with patch.object(dependencies, "_inspect", return_value=self.missing), \
             patch.object(dependencies, "_capture") as installer:
            with self.assertRaises(dependencies.DependencyError):
                self.run_ensure()
        installer.assert_not_called()

    def test_installer_output_is_redacted_before_log_callback(self):
        output = "index https://person:secret@example.invalid/simple https://privatebaretoken@example.invalid password=hidden token=hide"
        with patch.object(dependencies, "_inspect", side_effect=[self.missing, self.healthy]), \
             patch.object(dependencies, "_capture", return_value=(0, output)):
            self.run_ensure()
        displayed = "\n".join(self.messages)
        for secret in ("person", "secret@", "hidden", "hide", "privatebaretoken"):
            self.assertNotIn(secret, displayed)

    def test_installer_timeout_is_separate_and_attempt_is_retained(self):
        with patch.object(dependencies, "_inspect", return_value=self.missing), \
             patch.object(dependencies, "_capture", side_effect=subprocess.TimeoutExpired(["pip"], 45)):
            with self.assertRaises(dependencies.DependencyError) as raised:
                self.run_ensure(install_timeout=45)
        self.assertTrue(self.state["repair_attempted"])
        self.assertIn("45", str(raised.exception))

    def test_inspection_parses_only_structured_last_line(self):
        output = "untrusted import output\n" + json.dumps(self.healthy) + "\n"
        with patch.object(dependencies, "_capture", return_value=(0, output)) as process:
            result = dependencies._inspect(self.python, self.backend, {}, 12)
        self.assertTrue(result["ok"])
        self.assertEqual(process.call_args.args[0][0], self.python)
        self.assertIn("--backend", process.call_args.args[0])

    def test_private_snapshot_is_consumed_and_never_appears_in_public_receipt(self):
        private_environment = {"DATABASE_URL": "postgresql+asyncpg://user:never-log-this@localhost/owned_test",
                               "HOST": "127.0.0.1", "PORT": "8081", "NEW_DOTENV_SETTING": "loaded-once"}
        payload = dict(self.healthy, _effective_environment=private_environment)
        environment = {"ORIGINAL": "preserved"}
        with patch.object(dependencies, "_capture", return_value=(0, json.dumps(payload))) as process:
            receipt = dependencies._inspect(self.python, self.backend, environment, 12, private_environment=True)
        self.assertTrue(receipt["ok"])
        self.assertEqual(environment["DATABASE_URL"], private_environment["DATABASE_URL"])
        self.assertEqual(environment["ORIGINAL"], "preserved")
        self.assertNotIn("_effective_environment", receipt)
        self.assertNotIn("never-log-this", json.dumps(receipt))
        self.assertIn("--private-environment", process.call_args.args[0])

    def test_unexpected_private_child_field_is_stripped_from_public_inspection(self):
        payload = dict(self.healthy, _effective_environment={"PASSWORD": "never-log-this"})
        with patch.object(dependencies, "_capture", return_value=(0, json.dumps(payload))):
            receipt = dependencies._inspect(self.python, self.backend, {}, 12)
        self.assertNotIn("never-log-this", json.dumps(receipt))

    def test_missing_private_snapshot_fails_closed_for_lifecycle(self):
        with patch.object(dependencies, "_capture", return_value=(0, json.dumps(self.healthy))):
            receipt = dependencies._inspect(self.python, self.backend, {}, 12, private_environment=True)
        self.assertFalse(receipt["ok"])
        self.assertFalse(receipt["repairable"])

    def test_ensure_runtime_updates_original_environment_without_exposing_credentials(self):
        environment = {"APP_ENV": "testing"}
        payload = dict(self.healthy, _effective_environment={"DATABASE_URL": "private-resolved-url",
                                                           "HOST": "127.0.0.1", "PORT": "8081"})
        with patch.object(dependencies, "_capture", return_value=(0, json.dumps(payload))):
            receipt = dependencies.ensure_runtime(self.python, self.backend, environment,
                                                  state={}, log=self.messages.append)
        self.assertEqual(environment["DATABASE_URL"], "private-resolved-url")
        self.assertEqual(environment["PORT"], "8081")
        self.assertNotIn("private-resolved-url", json.dumps(receipt) + "\n".join(self.messages))

    def test_import_probe_reports_exact_missing_greenlet_without_secret_text(self):
        original = dependencies.importlib.import_module
        def import_module(name):
            if name == "greenlet":
                raise ModuleNotFoundError("secret should not appear", name="greenlet")
            return original(name)
        with patch.object(dependencies.importlib, "import_module", side_effect=import_module):
            receipt = dependencies.inspect_runtime(self.backend)
        self.assertFalse(receipt["ok"])
        self.assertTrue(receipt["repairable"])
        self.assertEqual(receipt["missing"], ["greenlet"])
        self.assertNotIn("secret", json.dumps(receipt))

    def test_real_email_schema_wrapped_import_failure_is_repaired_by_existing_installer(self):
        backend = Path(__file__).resolve().parents[3] / "Server"
        scripts = Path(__file__).resolve().parents[1]
        # Exercise the actual account schema in a separate process. Pydantic
        # hides its ModuleNotFoundError behind ImportError; the direct mandatory
        # import must still identify the missing package before any SQL/source
        # preparation. No package is removed from the selected environment.
        code = """
import importlib.abc,json,sys
sys.path.insert(0,sys.argv[1]);sys.path.insert(0,sys.argv[2])
class MissingEmailValidator(importlib.abc.MetaPathFinder):
 def find_spec(self,fullname,path=None,target=None):
  if fullname=='email_validator' or fullname.startswith('email_validator.'):
   raise ModuleNotFoundError('controlled missing email validator',name='email_validator')
sys.meta_path.insert(0,MissingEmailValidator())
try:
 import app.schemas.user
 schema_error=None
except Exception as error:
 schema_error=type(error).__name__
from server_control.dependencies import inspect_runtime
receipt=inspect_runtime(sys.argv[2])
print(json.dumps({'schema_error_type':schema_error,'receipt':receipt}))
"""
        environment = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        environment.pop("PYTHONPATH", None)
        process = subprocess.run([sys.executable, "-B", "-c", code, str(scripts), str(backend)],
                                 cwd=self.root, env=environment, capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=35,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(process.returncode, 0, "Source-only prerequisite regression failed")
        result = json.loads(process.stdout.strip().splitlines()[-1])
        self.assertEqual(result["schema_error_type"], "ImportError")
        receipt = result["receipt"]
        self.assertFalse(receipt["ok"])
        self.assertTrue(receipt["repairable"])
        self.assertEqual(receipt["missing"], ["email_validator"])
        self.assertNotIn("source_compatibility", receipt)
        with patch.object(dependencies, "_inspect", side_effect=[receipt, self.healthy]), \
             patch.object(dependencies, "_capture", return_value=(0, "installed pydantic[email]")) as install:
            self.assertTrue(self.run_ensure()["ok"])
        self.assertEqual(install.call_count, 1)
        command = install.call_args.args[0]
        self.assertEqual(command[0], self.python.resolve())
        self.assertEqual(command[1:3], ["-m", "pip"])
        self.assertEqual(command[-2:], ["-r", self.backend / "requirements.txt"])

    def test_generic_import_error_is_not_treated_as_missing_dependency(self):
        original = dependencies.importlib.import_module
        def import_module(name):
            if name == "email_validator":
                raise ImportError("incompatible existing package")
            return original(name)
        with patch.object(dependencies.importlib, "import_module", side_effect=import_module):
            receipt = dependencies.inspect_runtime(self.backend)
        self.assertFalse(receipt["ok"])
        self.assertFalse(receipt["repairable"])
        self.assertEqual(receipt["missing"], [])
        with patch.object(dependencies, "_inspect", return_value=receipt), \
             patch.object(dependencies, "_capture") as installer:
            with self.assertRaises(dependencies.DependencyError):
                self.run_ensure()
        installer.assert_not_called()

    def test_native_import_failure_keeps_sanitized_dll_cause_without_installer(self):
        original = dependencies.importlib.import_module
        def import_module(name):
            if name == "greenlet":
                raise ImportError("DLL load failed while importing greenlet: specified module could not be found; "
                                  "password=private-dll-password https://private-index-token@example.invalid/simple "
                                  "private-environment-secret")
            return original(name)
        with patch.dict(os.environ, {"ARENA_TEST_SECRET": "private-environment-secret"}), \
             patch.object(dependencies.importlib, "import_module", side_effect=import_module):
            receipt = dependencies.inspect_runtime(self.backend)
        self.assertFalse(receipt["ok"])
        self.assertFalse(receipt["repairable"])
        check = next(check for check in receipt["checks"] if check["module"] == "greenlet")
        self.assertEqual(check["error"], "ImportError")
        self.assertIn("DLL load failed while importing greenlet", check["message"])
        with patch.object(dependencies, "_inspect", return_value=receipt), \
             patch.object(dependencies, "_capture") as installer:
            with self.assertRaises(dependencies.DependencyError) as raised:
                self.run_ensure()
        installer.assert_not_called()
        displayed = json.dumps(receipt) + str(raised.exception)
        self.assertIn("ImportError: DLL load failed while importing greenlet", str(raised.exception))
        for secret in ("private-dll-password", "private-index-token", "private-environment-secret"):
            self.assertNotIn(secret, displayed)

    def test_native_driver_failure_preserves_cause_without_credentials_or_installer(self):
        url = Mock()
        url.get_dialect.return_value.import_dbapi.side_effect = OSError(
            "DLL load failed for configured driver: driver binary missing; password=private-driver-password "
            "https://private-driver-token@example.invalid private-driver-secret")
        configuration = {"settings": SimpleNamespace(DATABASE_URL="private-url"), "metadata": {}}
        with patch.dict(os.environ, {"ARENA_TEST_SECRET": "private-driver-secret"}), \
             patch.object(dependencies, "read_backend_configuration", return_value=configuration), \
             patch.object(dependencies, "audit_backend_capabilities", return_value={"ok": True}), \
             patch("sqlalchemy.engine.make_url", return_value=url), \
             patch.object(dependencies.importlib, "import_module", return_value=SimpleNamespace(__file__="module.py")):
            receipt = dependencies.inspect_runtime(self.backend)
        self.assertFalse(receipt["ok"])
        self.assertFalse(receipt["repairable"])
        self.assertEqual(receipt["driver"]["error"], "OSError")
        self.assertIn("configured driver: driver binary missing", receipt["driver"]["message"])
        with patch.object(dependencies, "_inspect", return_value=receipt), \
             patch.object(dependencies, "_capture") as installer:
            with self.assertRaises(dependencies.DependencyError) as raised:
                self.run_ensure()
        installer.assert_not_called()
        displayed = json.dumps(receipt) + str(raised.exception)
        self.assertIn("OSError: DLL load failed for configured driver", str(raised.exception))
        for secret in ("private-driver-password", "private-driver-token", "private-driver-secret", "private-url"):
            self.assertNotIn(secret, displayed)

    def test_configured_driver_is_imported_without_opening_a_database(self):
        dialect = Mock()
        url = Mock()
        url.get_dialect.return_value = dialect
        url.get_backend_name.return_value = "postgresql"
        url.get_driver_name.return_value = "asyncpg"
        configuration = {"settings": SimpleNamespace(DATABASE_URL="private-url"), "metadata": {}}
        with patch.object(dependencies, "read_backend_configuration", return_value=configuration), \
             patch.object(dependencies, "audit_backend_capabilities", return_value={"ok": True}), \
             patch("sqlalchemy.engine.make_url", return_value=url), \
             patch.object(dependencies.importlib, "import_module", return_value=SimpleNamespace(__file__="module.py")):
            receipt = dependencies.inspect_runtime(self.backend)
        self.assertTrue(receipt["ok"])
        url.get_dialect.assert_called_once_with(_is_async=True)
        dialect.import_dbapi.assert_called_once_with()
        self.assertEqual(receipt["driver"]["driver"], "asyncpg")
        self.assertNotIn("private-url", json.dumps(receipt))

    def test_missing_configured_driver_is_repairable(self):
        url = Mock()
        url.get_dialect.return_value.import_dbapi.side_effect = ModuleNotFoundError("no driver", name="asyncpg")
        configuration = {"settings": SimpleNamespace(DATABASE_URL="private-url"), "metadata": {}}
        with patch.object(dependencies, "read_backend_configuration", return_value=configuration), \
             patch.object(dependencies, "audit_backend_capabilities", return_value={"ok": True}), \
             patch("sqlalchemy.engine.make_url", return_value=url), \
             patch.object(dependencies.importlib, "import_module", return_value=SimpleNamespace(__file__="module.py")):
            receipt = dependencies.inspect_runtime(self.backend)
        self.assertFalse(receipt["ok"])
        self.assertTrue(receipt["repairable"])
        self.assertIn("asyncpg", receipt["missing"])

    def test_invalid_configuration_neither_leaks_url_nor_claims_missing_dependencies(self):
        configuration = {"settings": SimpleNamespace(DATABASE_URL="private-url"), "metadata": {}}
        with patch.object(dependencies, "read_backend_configuration", return_value=configuration), \
             patch.object(dependencies, "audit_backend_capabilities", return_value={"ok": True}), \
             patch("sqlalchemy.engine.make_url", side_effect=ValueError("password=private-url")), \
             patch.object(dependencies.importlib, "import_module", return_value=SimpleNamespace(__file__="module.py")):
            receipt = dependencies.inspect_runtime(self.backend)
        self.assertFalse(receipt["ok"])
        self.assertFalse(receipt["repairable"])
        self.assertNotIn("private-url", json.dumps(receipt))

    def test_incomplete_backend_source_never_invokes_pip(self):
        invalid = {"ok": False, "dependencies_ok": True, "repairable": False,
                   "source_compatibility": {"ok": False, "missing": ["app.services.control_center_prepare"]}}
        with patch.object(dependencies, "_inspect", return_value=invalid), \
             patch.object(dependencies, "_capture") as installer:
            with self.assertRaises(dependencies.DependencyError) as raised:
                self.run_ensure()
        installer.assert_not_called()
        self.assertIn("control_center_prepare", str(raised.exception))

    def test_late_import_uses_same_single_installer_attempt_and_rechecks_requested_module(self):
        missing = dict(self.missing, missing=["late_dependency"])
        with patch.object(dependencies, "_inspect", side_effect=[missing, self.healthy, missing]) as check, \
             patch.object(dependencies, "_capture", return_value=(0, "installed")) as installer:
            self.assertTrue(self.run_ensure(required_imports=("late_dependency",))["ok"])
            with self.assertRaises(dependencies.DependencyError):
                self.run_ensure(required_imports=("late_dependency",))
        self.assertEqual(installer.call_count, 1)
        self.assertTrue(all(call.kwargs["required_imports"] == ("late_dependency",) for call in check.call_args_list))

    def test_required_import_is_forwarded_to_real_child_cli(self):
        payload = dict(self.healthy, _effective_environment={"PORT": "8081"})
        with patch.object(dependencies, "_capture", return_value=(0, json.dumps(payload))) as process:
            receipt = dependencies._inspect(self.python, self.backend, {}, 12,
                                             private_environment=True, required_imports=("late_dependency.submodule",))
        self.assertTrue(receipt["ok"])
        self.assertEqual(process.call_args.args[0][-2:], ["--require-import", "late_dependency.submodule"])

    def test_requested_app_source_is_never_imported_or_repaired_by_pip(self):
        with patch.object(dependencies.importlib, "import_module", return_value=SimpleNamespace(__file__="module.py")) as imports:
            receipt = dependencies.inspect_runtime(self.backend, required_imports=("app.missing_source",))
        self.assertFalse(receipt["ok"])
        self.assertFalse(receipt["repairable"])
        self.assertTrue(receipt["dependencies_ok"])
        self.assertEqual(receipt["code"], "BACKEND_SOURCE_IMPORT_MISSING")
        self.assertNotIn("app.missing_source", [call.args[0] for call in imports.call_args_list])

    def test_real_missing_late_third_party_import_is_classified_before_backend_source(self):
        original = dependencies.importlib.import_module
        def import_module(name):
            if name == "arena_unavailable_late_dependency":
                raise ModuleNotFoundError("missing late module", name=name)
            return original(name)
        with patch.object(dependencies.importlib, "import_module", side_effect=import_module):
            receipt = dependencies.inspect_runtime(self.backend, required_imports=("arena_unavailable_late_dependency",))
        self.assertFalse(receipt["ok"])
        self.assertTrue(receipt["repairable"])
        self.assertIn("arena_unavailable_late_dependency", receipt["missing"])


if __name__ == "__main__":
    unittest.main()
