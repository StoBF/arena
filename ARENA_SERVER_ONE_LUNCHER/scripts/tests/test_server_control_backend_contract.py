"""Fresh-process legacy/backend source-contract regressions, never SQL."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1]
SCRATCH = SCRIPTS.parents[1] / "Server/test-results"
PROBE = """
import json,sys
from pathlib import Path
sys.path.insert(0,sys.argv[1])
from server_control.backend_contract import read_backend_configuration,audit_backend_capabilities,BackendContractError
try:
 if len(sys.argv)>4 and sys.argv[4]=='foreign':
  sys.path.insert(0,sys.argv[3]);import app.core.config
 value=read_backend_configuration(Path(sys.argv[2]))
 print(json.dumps({'ok':True,'metadata':value['metadata'],'audit':audit_backend_capabilities(Path(sys.argv[2])) if len(sys.argv)>4 and sys.argv[4]=='audit' else None}))
except BackendContractError as e:
 print(json.dumps({'ok':False,'code':e.code,'message':str(e)}))
"""
SETTINGS = """
from pathlib import Path
class Settings:
 DATABASE_URL='postgresql+asyncpg://fixture:never-public-source-marker@127.0.0.1:5432/contract_test'
 HOST='127.0.0.1'
 PORT=8081
 APP_ENV='development'
 REDIS_URL=''
 RUN_ALEMBIC_ON_STARTUP=False
settings=Settings()
"""


class BackendContractTests(unittest.TestCase):
    def setUp(self):
        SCRATCH.mkdir(exist_ok=True)
        temporary = tempfile.TemporaryDirectory(prefix="backend-contract-", dir=SCRATCH)
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.backend = self.root / "Backend with spaces"
        (self.backend / "app/core").mkdir(parents=True)
        self.selected = self.backend / "loader selected.env"
        self.selected.write_text("# no credentials in this fixture file\n", encoding="utf-8")
        # A decoy app.env must never be guessed over the actual loader's path.
        (self.backend / "app.env").write_text("# unrelated configuration\n", encoding="utf-8")

    def config(self, path_fields, settings=SETTINGS):
        (self.backend / "app/core/config.py").write_text(settings + "\n" + path_fields + "\n", encoding="utf-8")

    def probe(self, mode="", foreign=None):
        environment = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        environment.pop("PYTHONPATH", None)
        result = subprocess.run([sys.executable, "-B", "-c", PROBE, str(SCRIPTS), str(self.backend), str(foreign or ""), mode],
                                cwd=self.root, env=environment, capture_output=True, text=True, encoding="utf-8",
                                errors="replace", timeout=25,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(result.returncode, 0, "Source-only backend contract subprocess failed")
        self.assertNotIn("never-public-source-marker", result.stdout)
        return json.loads(result.stdout.strip().splitlines()[-1])

    def test_real_legacy_module_without_new_callable_helpers_uses_its_env_path(self):
        self.config("_ENV_PATH=Path(__file__).resolve().parents[2]/'loader selected.env'")
        result = self.probe()
        self.assertTrue(result["ok"])
        self.assertEqual(Path(result["metadata"]["configuration_file"]), self.selected)
        self.assertEqual(set(result["metadata"]["settings_source"].values()), {"backend_settings"})

    def test_public_loader_selected_path_is_supported_without_legacy_field(self):
        self.config("CONFIGURATION_FILE=Path(__file__).resolve().parents[2]/'loader selected.env'")
        result = self.probe()
        self.assertTrue(result["ok"])
        self.assertEqual(Path(result["metadata"]["configuration_file"]), self.selected)

    def test_matching_public_and_legacy_paths_are_accepted(self):
        self.config("CONFIGURATION_FILE=Path(__file__).resolve().parents[2]/'loader selected.env'\n_ENV_PATH=CONFIGURATION_FILE")
        self.assertTrue(self.probe()["ok"])

    def test_conflicting_loader_paths_fail_without_guessing(self):
        self.config("CONFIGURATION_FILE=Path(__file__).resolve().parents[2]/'loader selected.env'\n_ENV_PATH=Path(__file__).resolve().parents[2]/'app.env'")
        self.assertEqual(self.probe()["code"], "BACKEND_CONFIGURATION_PATH_CONFLICT")

    def test_absent_path_contract_never_guesses_existing_app_env(self):
        self.config("")
        self.assertEqual(self.probe()["code"], "BACKEND_CONFIGURATION_PATH_MISSING")

    def test_invalid_loader_path_type_fails(self):
        self.config("CONFIGURATION_FILE=123")
        self.assertEqual(self.probe()["code"], "BACKEND_CONFIGURATION_PATH_INVALID")

    def test_missing_setting_is_source_error_without_fallback_default(self):
        self.config("_ENV_PATH=Path(__file__).resolve().parents[2]/'loader selected.env'", SETTINGS.replace(" RUN_ALEMBIC_ON_STARTUP=False\n", ""))
        self.assertEqual(self.probe()["code"], "BACKEND_SETTINGS_INCOMPLETE")

    def test_cached_foreign_backend_settings_are_rejected(self):
        self.config("_ENV_PATH=Path(__file__).resolve().parents[2]/'loader selected.env'")
        foreign = self.root / "foreign backend"
        (foreign / "app/core").mkdir(parents=True)
        (foreign / "app/core/config.py").write_text(SETTINGS + "\n_ENV_PATH=Path(__file__).resolve().parents[2]/'app.env'\n", encoding="utf-8")
        self.assertEqual(self.probe("foreign", foreign)["code"], "BACKEND_MODULE_MISMATCH")

    def test_source_audit_aggregates_missing_backend_capabilities(self):
        self.config("_ENV_PATH=Path(__file__).resolve().parents[2]/'loader selected.env'")
        result = self.probe("audit")
        self.assertTrue(result["ok"])
        self.assertFalse(result["audit"]["ok"])
        missing = result["audit"]["missing"]
        for expected in ("app.services.control_center_prepare", "app.services.control_center_startup",
                         "app.core.log_redaction", "app.services.schema_version"):
            self.assertIn(expected, missing)
        self.assertIn("migrations/env.py (managed connection)", missing)
        self.assertIn("alembic.ini + migrations (single installed graph)", missing)

    def test_nested_import_error_preserves_cause_and_redacts_credentials(self):
        (self.backend / "app/core/broken_helper.py").write_text(
            "raise ImportError(\"cannot import name 'configuration_file'; postgresql+asyncpg://user:never-public-source-marker@localhost/contract_test password=another-private-marker\")\n",
            encoding="utf-8")
        self.config("", "from .broken_helper import configuration_file\n")
        result = self.probe()
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "BACKEND_CONFIGURATION_IMPORT_FAILED")
        self.assertIn("ImportError", result["message"])
        self.assertIn("cannot import name 'configuration_file'", result["message"])
        self.assertNotIn("another-private-marker", result["message"])


if __name__ == "__main__":
    unittest.main()
