"""Direct/split installation resolution; no backend service is launched."""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server_control.installation import confirm_backend, resolve_backend, resolve_backend_python


class InstallationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.outer = Path(temporary.name) / "installation with spaces"
        self.outer.mkdir()
        self.root = self.outer / "ARENA_SERVER_ONE_LUNCHER"
        self.root.mkdir()

    def backend(self, path):
        (path / "app").mkdir(parents=True)
        (path / "app/main.py").write_text("# Unlaunched fixture.\n", encoding="utf-8")
        return path

    def python(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
        return path

    def test_direct_installation_is_selected(self):
        backend = self.backend(self.root / "Server")
        self.assertEqual(resolve_backend(self.root, strict=True), backend)

    def test_recognized_source_panel_selects_sibling_backend_with_spaces(self):
        backend = self.backend(self.outer / "Server")
        self.assertEqual(resolve_backend(self.root, strict=True), backend)

    def test_control_center_name_supports_same_split_layout(self):
        backend = self.backend(self.outer / "Server")
        root = self.outer / "ARENA_SERVER_CONTROL_CENTER"
        root.mkdir()
        self.assertEqual(resolve_backend(root, strict=True), backend)

    def test_arbitrary_folder_does_not_scan_parent_installation(self):
        self.backend(self.outer / "Server")
        root = self.outer / "unrelated panel"
        root.mkdir()
        self.assertEqual(resolve_backend(root), root / "Server")
        with self.assertRaises(RuntimeError):
            resolve_backend(root, strict=True)

    def test_two_valid_backends_prefer_existing_direct_installation(self):
        self.backend(self.outer / "Server")
        direct = self.backend(self.root / "Server")
        self.assertEqual(resolve_backend(self.root, strict=True), direct)

    def test_broken_existing_direct_backend_never_falls_through_to_sibling(self):
        self.backend(self.outer / "Server")
        direct = self.root / "Server"
        direct.mkdir()
        self.assertEqual(resolve_backend(self.root), direct)
        with self.assertRaises(RuntimeError):
            resolve_backend(self.root, strict=True)

    def test_missing_backend_is_actionable_without_implicit_other_installation(self):
        self.assertEqual(resolve_backend(self.root), self.root / "Server")
        with self.assertRaises(RuntimeError) as error:
            resolve_backend(self.root, strict=True)
        self.assertIn(str(self.root / "Server/app/main.py"), str(error.exception))

    def test_first_existing_backend_python_is_kept_even_if_broken(self):
        backend = self.backend(self.outer / "Server")
        first = self.python(backend / ".venv/Scripts/python.exe")
        self.python(self.outer / "Server.venv/Scripts/python.exe")
        self.python(self.root / "runtime/python/python.exe")
        self.assertEqual(resolve_backend_python(self.root), first)

    def test_split_backend_uses_its_installation_sibling_venv_before_development_python(self):
        self.backend(self.outer / "Server")
        selected = self.python(self.outer / "Server.venv/Scripts/python.exe")
        self.python(self.outer / ".codex-venv/Scripts/python.exe")
        self.assertEqual(resolve_backend_python(self.root), selected)

    def test_panel_runtime_is_available_only_after_backend_python_candidates(self):
        self.backend(self.outer / "Server")
        selected = self.python(self.root / "runtime/python/python.exe")
        self.assertEqual(resolve_backend_python(self.root), selected)

    def test_python_for_different_backend_is_rejected(self):
        self.backend(self.outer / "Server")
        with self.assertRaises(RuntimeError):
            resolve_backend_python(self.root, self.root / "OtherServer")

    def test_runner_expected_backend_must_match_selected_backend(self):
        backend = self.backend(self.outer / "Server")
        self.assertEqual(confirm_backend(self.root, str(backend)), backend)
        with self.assertRaises(RuntimeError):
            confirm_backend(self.root, self.outer / "foreign backend")

    def test_existing_bootstrap_uses_resolver_and_pins_backend_for_existing_gui(self):
        backend = self.backend(self.outer / "Server")
        source = Path(__file__).resolve().parents[1] / "server_control_bootstrap.py"
        specification = importlib.util.spec_from_file_location("arena_bootstrap_installation_test", source)
        bootstrap = importlib.util.module_from_spec(specification)
        specification.loader.exec_module(bootstrap)
        with patch.object(bootstrap, "ROOT", self.root), \
                patch.dict(os.environ, {}, clear=False), \
                patch.object(bootstrap.subprocess, "call", return_value=0) as launch:
            os.environ.pop("ARENA_CONTROL_BACKEND_ROOT", None)
            self.assertEqual(bootstrap.main(), 0)
        arguments, options = launch.call_args
        self.assertIn("scripts.server_control.gui", arguments[0])
        self.assertEqual(options["cwd"], str(self.root))
        self.assertEqual(options["env"]["ARENA_CONTROL_BACKEND_ROOT"], str(backend))

    def test_actual_runner_rejects_mismatched_backend_before_app_import(self):
        runner = Path(__file__).resolve().parents[1] / "server_control/runner.py"
        environment = os.environ.copy()
        environment["ARENA_CONTROL_BACKEND_ROOT"] = str(self.outer / "foreign backend")
        environment["PYTHONUTF8"] = "1"
        # run_name prevents the normal runner main from launching an app.
        code = "import runpy,sys;runpy.run_path(sys.argv[1],run_name='installation_import_check')"
        result = subprocess.run([sys.executable, "-B", "-c", code, str(runner)],
            env=environment, capture_output=True, text=True, encoding="utf-8", timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("backend", result.stderr)
        self.assertNotIn("app.main", result.stderr)


if __name__ == "__main__":
    unittest.main()
