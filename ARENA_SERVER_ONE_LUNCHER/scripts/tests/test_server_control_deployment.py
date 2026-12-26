"""Inventory is an exact copy list, never a source-hash admission gate."""
from __future__ import annotations

import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server_control import deployment


class DeploymentInventoryTests(unittest.TestCase):
    def closure(self, files, seeds=("app/main.py",)):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        backend = Path(temporary.name) / "Server"
        for relative, source in files.items():
            path = backend / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding="utf-8")
        return {path.relative_to(backend).as_posix() for path in deployment.local_python_dependency_closure(
            backend, [backend / relative for relative in seeds])}

    def test_upgrade_function_model_import_and_package_initializers_are_included(self):
        found = self.closure({
            "migrations/versions/0057_contacts.py": "def upgrade():\n from app.database.models.chat_contact import ContactRequest\n",
            "app/__init__.py": "",
            "app/database/__init__.py": "",
            "app/database/models/__init__.py": "from .fixed_betting import FixedBetOffer\n",
            "app/database/models/chat_contact.py": "class ContactRequest: pass\n",
            "app/database/models/fixed_betting.py": "class FixedBetOffer: pass\n",
            "app/database/models/unrelated.py": "raise RuntimeError('must not execute or copy')\n",
        }, seeds=("migrations/versions/0057_contacts.py",))
        self.assertEqual(found, {"migrations/versions/0057_contacts.py", "app/__init__.py", "app/database/__init__.py",
                                 "app/database/models/__init__.py", "app/database/models/chat_contact.py",
                                 "app/database/models/fixed_betting.py"})

    def test_relative_imports_parent_initializers_and_cycles_keep_exact_reachable_source(self):
        found = self.closure({
            "app/__init__.py": "",
            "app/main.py": "from .features import view\n",
            "app/features/__init__.py": "from . import support\n",
            "app/features/view.py": "from ..common import Value\n",
            "app/features/support.py": "from . import view\n",
            "app/common.py": "class Value: pass\n",
            "app/unrelated.py": "raise RuntimeError('not reachable')\n",
        })
        self.assertEqual(found, {"app/__init__.py", "app/main.py", "app/features/__init__.py", "app/features/view.py",
                                 "app/features/support.py", "app/common.py"})

    def test_literal_dynamic_lazy_exports_and_embedded_worker_imports_are_never_executed(self):
        found = self.closure({
            "app/main.py": "import importlib as loader\nloader.import_module('app.direct')\nfrom app import lazy, bootstrap\n",
            "app/direct.py": "raise RuntimeError('inventory never imports modules')\n",
            "app/lazy/__init__.py": "from importlib import import_module as load\n_EXPORTS={'name':'.implementation'}\ndef __getattr__(name):\n module=_EXPORTS.get(name)\n return load(module,__name__)\n",
            "app/lazy/implementation.py": "raise RuntimeError('inventory never imports lazy modules')\n",
            "app/bootstrap.py": "BOOTSTRAP = \"import importlib\\nworker=importlib.import_module('app.worker')\\n\"\n",
            "app/worker.py": "raise RuntimeError('inventory never starts worker')\n",
            "app/not_reachable.py": "",
        })
        self.assertEqual(found, {"app/main.py", "app/direct.py", "app/lazy/__init__.py", "app/lazy/implementation.py",
                                 "app/bootstrap.py", "app/worker.py"})

    def test_dependency_closure_excludes_operator_data_test_upload_and_runtime_files(self):
        found = self.closure({
            "app/main.py": "from app.tests import fixture\nfrom app.uploads import customer\nfrom app.data import saved\nfrom app.runtime import bundled\nimport app.needed\n",
            "app/needed.py": "",
            "app/tests/fixture.py": "",
            "app/uploads/customer.py": "",
            "app/data/saved.py": "",
            "app/runtime/bundled.py": "",
            "app/.env": "PASSWORD=preserve\n",
            "app.env": "PASSWORD=preserve\n",
            "config/game_config.yaml": "operator: preserve\n",
        }, seeds=("app/main.py", "app/tests/fixture.py", "app/.env", "app.env", "config/game_config.yaml"))
        self.assertEqual(found, {"app/main.py", "app/needed.py"})

    def test_invalid_reachable_python_cannot_silently_truncate_copy_list(self):
        with self.assertRaises(SyntaxError):
            self.closure({"app/main.py": "import app.broken\n", "app/broken.py": "def broken(\n"})

    def test_scoped_inventory_contains_graph_and_new_helpers_but_no_operator_data(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            launcher, backend = root / "ARENA_SERVER_ONE_LUNCHER", root / "Server"
            files = [launcher / "start_server.bat", launcher / "scripts/server_control_bootstrap.py",
                     launcher / "scripts/server_control/requirements.txt", launcher / "scripts/server_control/deployment.py"]
            files += [backend / relative for relative in deployment.CONTROL_FILES]
            files += [backend / "migrations/env.py", backend / "migrations/versions/9999_dynamic.py",
                      backend / "migrations/bootstrap/0001_frozen.sql", backend / "app/services/control_center_future.py"]
            for path in files:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("# fixture source\n", encoding="utf-8")
            for relative in ("app.env", "app/.env", "data/retained.db", "test-results/test.py", "migrations/__pycache__/cached.pyc"):
                path = backend / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("preserve\n", encoding="utf-8")
            inventory = deployment.inventory(launcher, backend)
            self.assertIn("Server/migrations/versions/9999_dynamic.py", inventory)
            self.assertIn("Server/migrations/bootstrap/0001_frozen.sql", inventory)
            self.assertIn("Server/app/services/control_center_future.py", inventory)
            self.assertIn("ARENA_SERVER_ONE_LUNCHER/scripts/server_control/deployment.py", inventory)
            self.assertIsNone(inventory["ARENA_SERVER_ONE_LUNCHER/COMPATIBILITY_FILES.json"])
            self.assertFalse(any(name.endswith((".env", ".db", ".pyc")) or "test-results" in name for name in inventory))
            (launcher / deployment.INVENTORY_FILE).write_text(json.dumps(inventory), encoding="utf-8")
            with patch.object(deployment, "__file__", str(launcher / "scripts/server_control/deployment.py")):
                self.assertEqual(deployment.missing_server_files(backend), [])
                self.assertEqual(deployment.required_copy_list(), sorted(inventory))
                # Local custom source is supported. Presence/semantic contracts
                # matter; inventory SHA equality is not used to admit START.
                (backend / "app/main.py").write_text("# locally maintained custom source\n", encoding="utf-8")
                self.assertEqual(deployment.missing_server_files(backend), [])
                (backend / "app/services/control_center_prepare.py").unlink()
                self.assertEqual(deployment.missing_server_files(backend), ["app/services/control_center_prepare.py"])


if __name__ == "__main__":
    unittest.main()
