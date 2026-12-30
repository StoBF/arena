"""Focused managed-preparation regressions; no retained database is opened."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

os.environ["APP_ENV"] = "testing"
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///control_prepare_unit_test.db"
os.environ["JWT_SECRET_KEY"] = "isolated-control-prepare-unit-secret-only"

from alembic.script import ScriptDirectory
from sqlalchemy.engine import make_url
from app.services import control_center_prepare as module


class Rows:
    def __init__(self, value):
        self.value = value
    def scalar(self):
        return self.value
    scalar_one = scalar
    def scalars(self):
        return self
    def __iter__(self):
        return iter(self.value)
    def all(self):
        return self.value


class Context:
    def __init__(self, value):
        self.value = value
    def __enter__(self):
        return self.value
    def __exit__(self, *args):
        return False


class Connection:
    def __init__(self):
        self.statements = []
        self.commits = 0
        self.rollbacks = 0
        self.connection = type("Raw", (), {"driver_connection": type("Driver", (), {"cancel": lambda self: None})()})()
    def execute(self, query, parameters=None):
        self.statements.append(str(query))
        return Rows(True)
    def commit(self):
        self.commits += 1
    def rollback(self):
        self.rollbacks += 1
    def begin(self):
        return Context(self)
    def in_transaction(self):
        return False


class Engine:
    def __init__(self):
        self.connection = Connection()
        self.disposed = False
    def connect(self):
        return Context(self.connection)
    def dispose(self):
        self.disposed = True


class PreparationTests(unittest.TestCase):
    def setUp(self):
        self.config = module.alembic_configuration("postgresql+psycopg2://fixture:password@localhost:5432/fixture_test")
        self.script = ScriptDirectory.from_config(self.config)

    def test_real_0053_graph_reaches_stage3(self):
        required, path = module.upgrade_path(self.script, ["0053_recipe_widget_policy"])
        self.assertEqual(required, "0063_hero_hp_recovery")
        self.assertEqual(path, ["0054_bounded_arena_scheduling", "0055_fixed_coin_betting", "0056_sponsor_board_bindings", "0057_chat_contacts",
                                "0058_stage1_wallet", "0059_stage1_activity", "0060_stage1_items", "0061_stage1_finality", "0062_dodge_lesson", "0063_hero_hp_recovery"])

    def test_current_schema_has_no_upgrade(self):
        required, path = module.upgrade_path(self.script, ["0063_hero_hp_recovery"])
        self.assertEqual(path, [])
        self.assertEqual(required, "0063_hero_hp_recovery")

    def test_unknown_revision_is_not_stamped_or_adopted(self):
        with self.assertRaises(module.PreparationError) as error:
            module.upgrade_path(self.script, ["9999_newer_or_unknown"])
        self.assertEqual(error.exception.code, "SCHEMA_INCOMPATIBLE")

    def test_multiple_database_heads_are_incompatible(self):
        with self.assertRaises(module.PreparationError) as error:
            module.upgrade_path(self.script, ["0053_recipe_widget_policy", "0063_hero_hp_recovery"])
        self.assertEqual(error.exception.code, "SCHEMA_DIVERGENT")

    def test_empty_graph_uses_real_supported_bootstrap(self):
        _, path = module.upgrade_path(self.script, [])
        self.assertEqual(path[0], "0001")
        self.assertEqual(path[-1], "0063_hero_hp_recovery")

    def test_url_percent_credentials_survive_config_interpolation(self):
        url = "postgresql+psycopg2://fixture:percent%25password@localhost/fixture_test"
        self.assertEqual(module.alembic_configuration(url).get_main_option("sqlalchemy.url"), url)

    def test_unversioned_non_public_view_is_not_empty(self):
        class Fake:
            def execute(self, query):
                value = str(query)
                return Rows([("custom", "retained_view")]) if "pg_class" in value else Rows(None)
        with self.assertRaises(module.PreparationError) as error:
            module.schema_state(Fake())
        self.assertEqual(error.exception.code, "SCHEMA_UNVERSIONED_POPULATED")

    def test_empty_existing_database_is_distinguished(self):
        class Fake:
            def execute(self, query):
                return Rows([]) if "pg_class" in str(query) else Rows(None)
        self.assertEqual(module.schema_state(Fake()), ([], []))

    def test_backup_env_has_exact_target_and_no_inherited_pg_override(self):
        url = make_url("postgresql+asyncpg://fixture:p%40ss@localhost:5432/hero_manager?sslmode=require")
        with patch.dict(os.environ, {"PGDATABASE": "wrong", "PGSERVICE": "wrong", "PGPORT": "9999"}):
            environment = module.dump_environment(url)
        self.assertEqual(environment["PGDATABASE"], "hero_manager")
        self.assertEqual(environment["PGPORT"], "5432")
        self.assertEqual(environment["PGPASSWORD"], "p@ss")
        self.assertEqual(environment["PGSSLMODE"], "require")
        self.assertNotIn("PGSERVICE", environment)

    def test_error_redacts_password_and_connection_url(self):
        result = module._safe_error("postgresql://fixture:private@localhost/db password=private\nDETAIL hidden", ["private"])
        self.assertNotIn("private", result)
        self.assertNotIn("DETAIL", result)

    def run_preparation(self, revisions, **replacements):
        engine = Engine()
        events = []
        identities = {"database": "fixture_test", "port": 5432, "data_directory": "D:/fixture/data", "server_version_num": "170002"}
        changes = dict(create_engine=lambda *args, **kwargs: engine,
            database_identity=lambda *args: identities,
            schema_state=lambda *args: (revisions, []),
            verify_required_schema=lambda *args: None,
            ensure_quiescent=lambda *args: None,
            create_backup=lambda *args: {"path": "D:/fixture/backups/full.sql", "size": 200, "sha256": "fixture"})
        changes.update(replacements)
        with patch.multiple(module, **changes), patch.object(module.command, "upgrade") as migration:
            result = module.prepare_database({"protocol": 1}, database_url="postgresql+asyncpg://fixture:private@localhost:5432/fixture_test", emit=events.append)
        return result, events, migration, engine

    def test_known_old_schema_backs_up_then_upgrades_same_start(self):
        result, events, migration, engine = self.run_preparation(["0053_recipe_widget_policy"])
        self.assertTrue(result["ok"], result)
        self.assertEqual(migration.call_count, 10)
        self.assertEqual(result["revision_before"], "0053_recipe_widget_policy")
        self.assertEqual(result["revision_after"], "0063_hero_hp_recovery")
        self.assertEqual(result["backup_path"], "D:/fixture/backups/full.sql")
        self.assertTrue(engine.disposed)
        self.assertLess([event["code"] for event in events].index("BACKUP_COMPLETE"), [event["code"] for event in events].index("MIGRATION_RUNNING"))
        self.assertTrue(any("pg_advisory_unlock" in sql for sql in engine.connection.statements))

    def test_partial_schema_rejected_before_upgrade_is_reported_as_committed(self):
        def malformed(connection, required):
            raise module.PreparationError("SCHEMA_VERIFY_FAILED", "missing required structure")

        result, events, migration, _ = self.run_preparation(
            ["0053_recipe_widget_policy"], verify_required_schema=malformed)
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "SCHEMA_VERIFY_FAILED")
        self.assertEqual(result["revision_after"], result["revision_before"])
        self.assertEqual(result["migrated_revisions"], [])
        self.assertEqual(result["backup_path"], "D:/fixture/backups/full.sql")
        self.assertEqual(events[-1]["code"], "SCHEMA_VERIFY_BEFORE_COMMIT")
        self.assertEqual(migration.call_count, 10)

    def test_current_schema_creates_no_backup_and_runs_no_migration(self):
        def unexpected(*args):
            self.fail("Current schema must not create backup")
        result, _, migration, _ = self.run_preparation(["0063_hero_hp_recovery"], create_backup=unexpected)
        self.assertTrue(result["ok"], result)
        self.assertEqual(migration.call_count, 0)
        self.assertIsNone(result["backup_path"])

    def test_plan_authenticates_known_old_schema_without_backup_or_mutation(self):
        engine = Engine()
        def unexpected(*args):
            self.fail("Plan-only must not quiesce writers, create backup or require current schema")
        with patch.multiple(module, create_engine=lambda *a, **k: engine,
            database_identity=lambda *a: {"database": "fixture_test"},
            schema_state=lambda *a: (["0053_recipe_widget_policy"], []),
            ensure_quiescent=unexpected, create_backup=unexpected, verify_required_schema=unexpected), \
            patch.object(module.command, "upgrade") as migration:
            result = module.prepare_database({"plan_only": True}, database_url="postgresql+asyncpg://fixture:private@localhost/fixture_test")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["code"], "DATABASE_PLAN_READY")
        self.assertTrue(result["needs_upgrade"])
        self.assertEqual(result["current_revision"], "0053_recipe_widget_policy")
        self.assertEqual(len(result["pending_revisions"]), 10)
        self.assertEqual(migration.call_count, 0)
        self.assertFalse(any("set_config" in sql for sql in engine.connection.statements))

    def test_current_plan_verifies_real_required_schema_without_migration(self):
        engine = Engine()
        checked = []
        with patch.multiple(module, create_engine=lambda *a, **k: engine,
            database_identity=lambda *a: {"database": "fixture_test"},
            schema_state=lambda *a: (["0063_hero_hp_recovery"], []),
            verify_required_schema=lambda *a: checked.append(a)), patch.object(module.command, "upgrade") as migration:
            result = module.prepare_database({"plan_only": True}, database_url="postgresql+asyncpg://fixture:private@localhost/fixture_test")
        self.assertTrue(result["ok"], result)
        self.assertFalse(result["needs_upgrade"])
        self.assertEqual(len(checked), 1)
        self.assertEqual(migration.call_count, 0)

    def test_backup_failure_prevents_all_migrations(self):
        def failed(*args):
            raise module.PreparationError("BACKUP_FAILED", "specific pg_dump failure")
        result, _, migration, _ = self.run_preparation(["0053_recipe_widget_policy"], create_backup=failed)
        self.assertEqual(result["code"], "BACKUP_FAILED")
        self.assertEqual(result["stage"], "backup")
        self.assertEqual(migration.call_count, 0)
        self.assertEqual(result["revision_after"], "0053_recipe_widget_policy")

    def test_cancel_after_backup_never_runs_migration(self):
        cancelled = threading.Event()
        engine = Engine()
        def backup(*args):
            cancelled.set()
            return {"path": "D:/fixture/backups/kept.sql", "size": 200}
        with patch.multiple(module, create_engine=lambda *a, **k: engine,
            database_identity=lambda *a: {"database": "fixture_test"},
            schema_state=lambda *a: (["0053_recipe_widget_policy"], []),
            ensure_quiescent=lambda *a: None, create_backup=backup), patch.object(module.command, "upgrade") as migration:
            result = module.prepare_database({}, database_url="postgresql+asyncpg://fixture:private@localhost/fixture_test", cancelled=cancelled)
        self.assertTrue(result["cancelled"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["backup_path"], "D:/fixture/backups/kept.sql")
        self.assertEqual(migration.call_count, 0)

    def test_failed_migration_retains_backup_failed_revision_and_original_error(self):
        engine = Engine()
        def unlock_fails(query, parameters=None):
            if "pg_advisory_unlock" in str(query):
                raise RuntimeError("secondary connection cleanup failure")
            return Rows(True)
        engine.connection.execute = unlock_fails
        def fail_migration(config, revision):
            if revision == "0055_fixed_coin_betting":
                raise RuntimeError("specific migration DDL failure")
        with patch.multiple(module, create_engine=lambda *a, **k: engine,
            database_identity=lambda *a: {"database": "fixture_test"},
            schema_state=lambda *a: (["0053_recipe_widget_policy"], []),
            ensure_quiescent=lambda *a: None,
            create_backup=lambda *a: {"path": "D:/fixture/backups/kept.sql", "size": 200}), \
            patch.object(module.command, "upgrade", side_effect=fail_migration):
            result = module.prepare_database({}, database_url="postgresql+asyncpg://fixture:private@localhost/fixture_test")
        self.assertFalse(result["ok"])
        self.assertEqual(result["failed_revision"], "0055_fixed_coin_betting")
        self.assertEqual(result["revision_after"], "0053_recipe_widget_policy")
        self.assertEqual(result["backup_path"], "D:/fixture/backups/kept.sql")
        self.assertEqual(result["message"], "specific migration DDL failure")

    def test_stop_during_migration_waits_for_outer_transaction_boundary(self):
        cancelled = threading.Event()
        engine = Engine()
        def request_stop(config, revision):
            cancelled.set()
        with patch.multiple(module, create_engine=lambda *a, **k: engine,
            database_identity=lambda *a: {"database": "fixture_test"},
            schema_state=lambda *a: (["0053_recipe_widget_policy"], []),
            ensure_quiescent=lambda *a: None,
            create_backup=lambda *a: {"path": "D:/fixture/backups/kept.sql", "size": 200}), \
            patch.object(module.command, "upgrade", side_effect=request_stop) as migration, \
            patch.object(module, "verify_required_schema") as verify:
            result = module.prepare_database({}, database_url="postgresql+asyncpg://fixture:private@localhost/fixture_test", cancelled=cancelled)
        self.assertEqual(migration.call_count, 10)
        verify.assert_called_once_with(engine.connection, "0063_hero_hp_recovery")
        self.assertTrue(result["cancelled"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["revision_after"], "0063_hero_hp_recovery")
        self.assertEqual(len(result["migrated_revisions"]), 10)

    def test_dispose_failure_preserves_original_migration_error_revision_and_backup(self):
        engine = Engine()
        engine.dispose = lambda: (_ for _ in ()).throw(RuntimeError("cleanup failure private"))
        with patch.multiple(module, create_engine=lambda *a, **k: engine,
            database_identity=lambda *a: {"database": "fixture_test"},
            schema_state=lambda *a: (["0053_recipe_widget_policy"], []),
            ensure_quiescent=lambda *a: None,
            create_backup=lambda *a: {"path": "D:/fixture/backups/kept.sql", "size": 200}), \
            patch.object(module.command, "upgrade", side_effect=RuntimeError("original migration failure")):
            result = module.prepare_database({}, database_url="postgresql+asyncpg://fixture:private@localhost/fixture_test")
        self.assertEqual(result["code"], "MIGRATION_FAILED")
        self.assertEqual(result["message"], "original migration failure")
        self.assertEqual(result["failed_revision"], "0054_bounded_arena_scheduling")
        self.assertEqual(result["revision_after"], "0053_recipe_widget_policy")
        self.assertEqual(result["backup_path"], "D:/fixture/backups/kept.sql")
        self.assertIn("cleanup_warning", result)
        self.assertNotIn("private", result["cleanup_warning"])

    def test_dispose_failure_after_success_fails_closed_without_rewriting_actual_revision(self):
        with patch.object(Engine, "dispose", side_effect=RuntimeError("cleanup failure private")):
            result, _, migration, _ = self.run_preparation(["0063_hero_hp_recovery"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "cleanup")
        self.assertEqual(result["code"], "DATABASE_CLEANUP_FAILED")
        self.assertEqual(result["revision_after"], "0063_hero_hp_recovery")
        self.assertEqual(result["current_revision"], "0063_hero_hp_recovery")
        self.assertEqual(migration.call_count, 0)
        self.assertNotIn("private", result["message"])

    def test_backup_command_does_not_expose_credentials(self):
        captured = {}
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            executable = root / "bin" / "pg_dump.exe"
            executable.parent.mkdir()
            executable.write_bytes(b"fixture")
            pgdata = root / "data"
            pgdata.mkdir()
            def run(args, **kwargs):
                kwargs["stdout"].write(b"pg_dump (PostgreSQL) 17.2")
                return type("Result", (), {"returncode": 0})()
            class Child:
                returncode = 0
                def __init__(self, args, **kwargs):
                    captured.update(args=args, environment=kwargs["env"])
                    Path(args[-1]).write_bytes(b"-- PostgreSQL database dump\n" + b"-- fixture\n" * 20 + b"-- PostgreSQL database dump complete\n")
                def wait(self, **kwargs):
                    return 0
            with patch.object(module.subprocess, "run", run), patch.object(module.subprocess, "Popen", Child):
                backup = module.create_backup(make_url("postgresql://fixture:private@localhost/fixture_test"),
                    {"data_directory": str(pgdata), "server_version_num": "170002"},
                    {"pg_dump_exe": str(executable), "backup_directory": str(root / "backup with spaces")}, threading.Event())
            self.assertTrue(Path(backup["path"]).is_file())
        self.assertNotIn("private", json.dumps(captured["args"]))
        self.assertNotIn("--dbname", captured["args"])
        self.assertEqual(captured["environment"]["PGPASSWORD"], "private")


class CapabilityContractTests(unittest.TestCase):
    SAFE_ENV = "from alembic import context\ncontext.configure(connection=context.config.attributes['connection'])\ncontext.run_migrations()\n"

    def environment(self, source, *, revision_prefix="", provider_source=None):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "migrations/versions").mkdir(parents=True)
        (root / "alembic.ini").write_text("[alembic]\nscript_location=migrations\nsqlalchemy.url=driver://user:pass@localhost/db\npath_separator=os\n", encoding="utf-8")
        (root / "migrations/versions/one.py").write_text(revision_prefix + "revision='semantic_capability_head'\ndown_revision=None\n"
            "def upgrade(): raise AssertionError('Capability probe executed migration!')\n"
            "def downgrade(): raise AssertionError('Capability probe executed downgrade!')\n", encoding="utf-8")
        (root / "migrations/env.py").write_text(source, encoding="utf-8")
        (root / "app/services").mkdir(parents=True)
        if provider_source is None:
            provider_source = ("from pathlib import Path\nfrom alembic.config import Config\nfrom alembic.script import ScriptDirectory\n"
                "def application_alembic_head():\n    root=Path(__file__).resolve().parents[2]\n"
                "    config=Config(str(root/'alembic.ini'))\n    config.set_main_option('script_location',str(root/'migrations'))\n"
                "    heads=ScriptDirectory.from_config(config).get_heads()\n    return heads[0] if len(heads)==1 else None\n")
        (root / "app/services/schema_version.py").write_text(provider_source, encoding="utf-8")
        return root

    def probe(self, source, **options):
        import app.services as package
        root = self.environment(source, **options)
        name = "app.services.schema_version"
        old_module = sys.modules.pop(name, None)
        absent = object()
        old_attribute = getattr(package, "schema_version", absent)
        try:
            with patch.object(module, "SERVER_ROOT", root), patch.object(package, "__path__", [str(root / "app/services")]):
                return module.describe_capabilities()
        finally:
            sys.modules.pop(name, None)
            if old_module is not None:
                sys.modules[name] = old_module
            if old_attribute is absent:
                if hasattr(package, "schema_version"):
                    delattr(package, "schema_version")
            else:
                package.schema_version = old_attribute

    def test_refactored_env_with_subscript_connection_passes_semantic_contract(self):
        result = self.probe("from alembic import context\n"
            "cfg=context.config\n"
            "provided=cfg.attributes['connection']\n"
            "context.configure(connection=provided)\n"
            "with context.begin_transaction():\n    context.run_migrations()\n")
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["required_revision"], "semantic_capability_head")
        self.assertEqual(result["protocol"], 1)
        self.assertTrue(result["supplied_connection"]["provided_connection_used"])
        self.assertTrue(result["supplied_connection"]["external_transaction_preserved"])
        self.assertEqual(result["supplied_connection"]["migration_steps_executed"], 0)
        self.assertEqual(result["supplied_connection"]["configured_database_connections"], 0)
        self.assertTrue(result["graph"]["ok"])
        self.assertEqual(result["graph"]["schema_provider_revision"], "semantic_capability_head")

    def assert_dynamic_import_cannot_connect(self, **options):
        original_connect = module.sqlalchemy.engine.Engine.connect
        external_attempts = []
        def prevent_external_io(engine, *args, **kwargs):
            if engine.dialect.name != "sqlite":
                external_attempts.append(engine.dialect.name)
                raise AssertionError("External test guard prevented actual database IO")
            return original_connect(engine, *args, **kwargs)
        with patch.object(module.sqlalchemy.engine.Engine, "connect", prevent_external_io):
            result = self.probe(self.SAFE_ENV, **options)
        self.assertFalse(result["ok"])
        self.assertEqual(external_attempts, [], "The semantic probe's own guards must intercept dynamic import IO")
        self.assertEqual(result["supplied_connection"]["configured_database_connections"], 0)
        self.assertFalse(result["graph"]["ok"])

    def test_revision_module_import_is_inside_connection_guards(self):
        self.assert_dynamic_import_cannot_connect(revision_prefix="from sqlalchemy import create_engine\ncreate_engine('postgresql+psycopg2://probe@127.0.0.1:65430/probe_test').connect()\n")

    def test_schema_provider_module_import_is_inside_connection_guards(self):
        self.assert_dynamic_import_cannot_connect(provider_source="from sqlalchemy import create_engine\ncreate_engine('postgresql+psycopg2://probe@127.0.0.1:65430/probe_test').connect()\ndef application_alembic_head(): return 'semantic_capability_head'\n")

    def test_schema_provider_resolution_is_inside_connection_guards(self):
        self.assert_dynamic_import_cannot_connect(provider_source="from sqlalchemy import create_engine\ndef application_alembic_head():\n    create_engine('postgresql+psycopg2://probe@127.0.0.1:65430/probe_test').connect()\n    return 'semantic_capability_head'\n")

    def test_schema_provider_and_actual_graph_must_agree(self):
        result = self.probe(self.SAFE_ENV, provider_source="def application_alembic_head(): return 'different_head'\n")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "SOURCE_GRAPH_MISMATCH")

    def test_legacy_env_opening_its_own_engine_is_rejected_before_connection(self):
        result = self.probe("from alembic import context\nfrom sqlalchemy import engine_from_config,pool\n"
            "engine=engine_from_config(context.config.get_section(context.config.config_ini_section),prefix='sqlalchemy.',poolclass=pool.NullPool)\n"
            "with engine.connect() as connection:\n    context.configure(connection=connection)\n    context.run_migrations()\n")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "CONTROL_ENV_CONNECTION_UNSAFE")
        self.assertIn("замість", result["message"])
        self.assertEqual(result["supplied_connection"]["configured_database_connections"], 0)

    def test_env_may_not_commit_external_owner_transaction(self):
        result = self.probe("from alembic import context\n"
            "connection=context.config.attributes['connection']\nconnection.commit()\n"
            "context.configure(connection=connection)\ncontext.run_migrations()\n")
        self.assertFalse(result["ok"])
        self.assertFalse(result["supplied_connection"]["external_transaction_preserved"])
        self.assertEqual(result["code"], "CONTROL_ENV_CONNECTION_UNSAFE")

    def test_direct_postgres_driver_cannot_escape_capability_guard(self):
        result = self.probe("import psycopg2\npsycopg2.connect('postgresql://sentinel:private@127.0.0.1:65430/never_contact_this')\n")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "CONTROL_ENV_CONNECTION_UNSAFE")
        self.assertNotIn("private", json.dumps(result))
        self.assertEqual(result["supplied_connection"]["configured_database_connections"], 0)

    def test_capability_probe_rejects_ddl_even_on_its_memory_sentinel(self):
        result = self.probe("from alembic import context\nfrom sqlalchemy import text\n"
            "context.config.attributes['connection'].execute(text('CREATE TABLE forbidden_mutation(id integer)'))\n")
        self.assertFalse(result["ok"])
        self.assertEqual(result["code"], "CONTROL_ENV_CONNECTION_UNSAFE")
        self.assertEqual(result["supplied_connection"]["migration_steps_executed"], 0)

    def test_actual_installed_env_uses_exact_connection_without_database_io(self):
        result = module.describe_capabilities()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["required_revision"], "0063_hero_hp_recovery")
        self.assertTrue(result["features"]["supplied_connection"])


if __name__ == "__main__":
    unittest.main()
