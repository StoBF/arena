"""Real ControlRuntime failure/check-store regression without PG/API/SQL."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
SCRATCH = SCRIPTS.parents[1] / "Server/test-results"
sys.path.insert(0, str(SCRIPTS))
from server_control.dependencies import _inspect
from server_control.runtime import ControlRuntime


class DiagnosticsStateTests(unittest.TestCase):
    def test_completed_dependencies_survive_configuration_failure_in_every_view(self):
        SCRATCH.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="diagnostics-state-", dir=SCRATCH) as temporary:
            root = Path(temporary)
            backend = root / "Server"
            (backend / "app/core").mkdir(parents=True)
            (backend / "app/main.py").write_text("# Must never be imported in this source-only failure case.\n", encoding="utf-8")
            config = backend / "app/core/config.py"
            config.write_text("raise ImportError(\"cannot import name 'configuration_file'; postgresql+asyncpg://fixture:diagnostics-private-password@localhost/owned_test\")\n", encoding="utf-8")
            runtime = ControlRuntime(root)
            runtime.python = Path(sys.executable)
            # A source error must never make this regression invoke pip against
            # the developer interpreter if that interpreter lacks prerequisites.
            initial = _inspect(runtime.python, backend, runtime._environment(), 35)
            self.assertTrue(initial.get("dependencies_ok"), "Actual test interpreter dependencies unavailable; no installer was run")
            result = runtime.start()
            self.assertFalse(result["ok"])
            self.assertIn("cannot import name 'configuration_file'", result["error"])
            self.assertIsNone(runtime._process)
            self.assertFalse(runtime._dependency_state.get("repair_attempted"))
            progress = runtime.progress()
            diagnostics = runtime.diagnostics()
            checks = progress["checks"]
            self.assertEqual(checks, result["checks"])
            self.assertEqual(checks, runtime._last_preflight["checks"])
            self.assertEqual(checks, diagnostics["preflight"]["checks"])
            self.assertEqual(checks, diagnostics["snapshot"]["checks"])
            by_name = {check["name"]: check for check in checks}
            self.assertEqual(by_name["dependencies"]["status"], "ok")
            self.assertTrue(by_name["dependencies"]["ok"])
            self.assertEqual(by_name["configuration"]["status"], "error")
            self.assertEqual(by_name["source_compatibility"]["status"], "error")
            self.assertIn("ImportError", json.dumps(by_name["configuration"]))
            self.assertIn("configuration_file", json.dumps(by_name["configuration"]))
            self.assertNotIn("diagnostics-private-password", json.dumps(diagnostics))
            self.assertEqual(progress["startup_attempt"], 1)
            self.assertEqual(runtime._last_preflight["startup_attempt"], 1)
            # A later attempt reads the actual source again. Configuration can
            # succeed independently while other source capabilities still fail.
            config.write_text("""
from pathlib import Path
_ENV_PATH=Path(__file__).resolve().parents[2]/'app.env'
class Settings:
 DATABASE_URL='postgresql+asyncpg://fixture@127.0.0.1:55331/owned_test'
 HOST='127.0.0.1'
 PORT=18081
 APP_ENV='development'
 REDIS_URL=''
 RUN_ALEMBIC_ON_STARTUP=False
settings=Settings()
""", encoding="utf-8")
            again = runtime.start()
            self.assertFalse(again["ok"], "Intentionally absent source capabilities were unexpectedly accepted")
            self.assertEqual(again["startup_attempt"], 2)
            updated = {check["name"]: check for check in again["checks"]}
            self.assertEqual(updated["dependencies"]["status"], "ok")
            self.assertEqual(updated["configuration"]["status"], "ok")
            self.assertEqual(updated["source_compatibility"]["status"], "error")
            self.assertEqual(again["checks"], runtime.diagnostics()["snapshot"]["checks"])
            self.assertIsNone(runtime._process)


if __name__ == "__main__":
    unittest.main()
