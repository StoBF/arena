"""A backend dependency report must not require the GUI's Qt installation."""
from __future__ import annotations

import hashlib
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server_control import probe


class BackendEnvironmentProbeTests(unittest.TestCase):
    def test_full_backend_probe_verifies_python_only_then_actual_backend_dependencies(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            backend = root / "Server"
            backend.mkdir()
            selected = backend / "app.env"
            selected.write_text("# fixture only\n", encoding="utf-8")
            settings = SimpleNamespace(DATABASE_URL="postgresql+asyncpg://fixture@127.0.0.1:55331/owned_test",
                                       HOST="127.0.0.1", PORT=18081, APP_ENV="testing", REDIS_URL="",
                                       RUN_ALEMBIC_ON_STARTUP=False)
            contract = {"settings": settings, "metadata": {"configuration_file": str(selected),
                        "config_sha256": hashlib.sha256(selected.read_bytes()).hexdigest(),
                        "settings_module": str(backend / "app/core/config.py"),
                        "settings_source": {"host": "backend_settings", "port": "backend_settings", "database": "backend_settings"}}}
            dependencies = {"ok": True, "dependencies_ok": True,
                            "source_compatibility": {"ok": True, "checks": [], "missing": []}}
            with patch("server_control.installation.resolve_backend", return_value=backend), \
                 patch("server_control.verify_environment.verify", return_value=({"status": "ok"}, 0)) as verify, \
                 patch("server_control.dependencies.inspect_runtime", return_value=dependencies) as inspect_dependencies, \
                 patch("server_control.backend_contract.read_backend_configuration", return_value=contract), \
                 patch("server_control.postgres.diagnose", return_value={"status": "running"}):
                result = probe.inspect(root, full=True, include_database=False)
            verify.assert_called_once_with(python_only=True)
            inspect_dependencies.assert_called_once_with(backend)
            checks = {check["name"]: check for check in result["checks"]}
            self.assertTrue(checks["dependencies"]["ok"])
            self.assertEqual(checks["dependencies"]["detail"], dependencies)
            self.assertTrue(checks["source_compatibility"]["ok"])


if __name__ == "__main__":
    unittest.main()
