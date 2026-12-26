"""Fresh-process tests of the maintained config loader, with no SQL/services.

Only a copy of config.py and non-secret settings are written to owned temporary
directories. The actual installation's app.env/app/.env are never read/written.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


SERVER = Path(__file__).resolve().parents[1]
CONFIG = SERVER / "app/core/config.py"
PROBE = """
import json,runpy,sys
m=runpy.run_path(sys.argv[1])
s=m['settings']
print(json.dumps({'configuration_file':str(m['configuration_file']()),'port':s.PORT,'host':s.HOST,
 'database_url':s.DATABASE_URL,'port_source':m['configuration_source']('PORT','APP_PORT'),
 'database_source':m['configuration_source']('DATABASE_URL')}))
"""


class ConfigurationSelectionTests(unittest.TestCase):
    def setUp(self):
        scratch = SERVER / "test-results"
        scratch.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="config-selection-", dir=scratch)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.backend = self.root / "Backend with spaces"
        self.module = self.backend / "app/core/config.py"
        self.module.parent.mkdir(parents=True)
        shutil.copyfile(CONFIG, self.module)
        self.cwd = self.root / "unrelated working directory"
        self.cwd.mkdir()
        self.environment = {key: value for key, value in os.environ.items()
                            if not key.upper().startswith(("ARENA_", "MVP_", "PG")) and key not in {
                                "DATABASE_URL", "HOST", "PORT", "APP_PORT", "APP_ENV", "JWT_SECRET_KEY",
                                "ALLOW_DEV_JWT_SECRET_FALLBACK"}}
        self.environment.update(APP_ENV="development", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1",
                                JWT_SECRET_KEY="isolated-config-selection-never-authenticates-anywhere")

    def settings(self, relative, port, db):
        path = self.backend / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"HOST=127.0.0.1\nPORT={port}\nDATABASE_URL=postgresql+asyncpg://fixture@127.0.0.1:5432/{db}\n", encoding="utf-8")
        return path.resolve()

    def probe(self, **overrides):
        environment = dict(self.environment, **overrides)
        process = subprocess.run([sys.executable, "-B", "-c", PROBE, str(self.module)], cwd=self.cwd,
                                 env=environment, capture_output=True, text=True, encoding="utf-8",
                                 errors="replace", timeout=20,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return process

    def result(self, **overrides):
        process = self.probe(**overrides)
        self.assertEqual(process.returncode, 0, process.stderr)
        return json.loads(process.stdout.strip().splitlines()[-1])

    def test_existing_application_env_is_not_shadowed_by_update_file(self):
        self.settings("app.env", 18081, "installed_test")
        selected = self.settings("app/.env", 18082, "legacy_test")
        value = self.result()
        self.assertEqual(Path(value["configuration_file"]), selected)
        self.assertEqual(value["port"], 18082)
        self.assertTrue(value["database_url"].endswith("/legacy_test"))
        self.assertEqual(value["database_source"], "dotenv")

    def test_existing_legacy_file_remains_fallback(self):
        legacy = self.settings("app/.env", 18082, "legacy_test")
        value = self.result()
        self.assertEqual(Path(value["configuration_file"]), legacy)
        self.assertEqual(value["port"], 18082)
        self.assertTrue(value["database_url"].endswith("/legacy_test"))

    def test_explicit_absolute_file_overrides_both_defaults(self):
        self.settings("app.env", 18081, "installed_test")
        self.settings("app/.env", 18082, "legacy_test")
        explicit = self.settings("settings with spaces/operator.env", 18083, "explicit_test")
        value = self.result(ARENA_ENV_FILE=str(explicit))
        self.assertEqual(Path(value["configuration_file"]), explicit)
        self.assertEqual(value["port"], 18083)
        self.assertTrue(value["database_url"].endswith("/explicit_test"))

    def test_explicit_relative_file_is_relative_to_backend_not_cwd(self):
        explicit = self.settings("settings with spaces/operator.env", 18083, "explicit_test")
        value = self.result(ARENA_ENV_FILE="settings with spaces/operator.env")
        self.assertEqual(Path(value["configuration_file"]), explicit)
        self.assertEqual(value["port"], 18083)

    def test_missing_explicit_file_fails_instead_of_switching_to_defaults(self):
        self.settings("app.env", 18081, "installed_test")
        process = self.probe(ARENA_ENV_FILE="missing operator.env")
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("missing operator.env", process.stderr)
        self.assertNotIn("installed_test", process.stdout)

    def test_process_database_and_port_override_selected_dotenv(self):
        installed = self.settings("app.env", 18081, "installed_test")
        value = self.result(PORT="18084", DATABASE_URL="postgresql+asyncpg://fixture@127.0.0.1:5432/process_test")
        self.assertEqual(Path(value["configuration_file"]), installed)
        self.assertEqual(value["port"], 18084)
        self.assertTrue(value["database_url"].endswith("/process_test"))
        self.assertEqual(value["port_source"], "process_environment")
        self.assertEqual(value["database_source"], "process_environment")

    def test_process_alias_port_is_not_shadowed_by_canonical_dotenv_port(self):
        self.settings("app.env", 18081, "installed_test")
        value = self.result(APP_PORT="18085")
        self.assertEqual(value["port"], 18085)
        self.assertEqual(value["port_source"], "process_environment")

    def test_testing_process_does_not_load_installation_dotenv(self):
        installed = self.settings("app.env", 18081, "installed_test")
        value = self.result(APP_ENV="testing", DATABASE_URL="postgresql+asyncpg://fixture@127.0.0.1:5432/isolated_test")
        self.assertEqual(Path(value["configuration_file"]), installed)
        self.assertEqual(value["port"], 8081)
        self.assertTrue(value["database_url"].endswith("/isolated_test"))


if __name__ == "__main__":
    unittest.main()
