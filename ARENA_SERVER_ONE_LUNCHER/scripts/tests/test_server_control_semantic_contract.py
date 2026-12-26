"""Launcher admission of the installed preparer's semantic capability receipt.

Each case runs in a fresh selected Python process against disposable source.
The genuine preparer executes only its guarded SQLite-in-memory sentinel.
No application configuration, PostgreSQL, game SQL, migration or API runs.
The sparse fixture deliberately lacks unrelated replacement-inventory files;
that copy inventory is informational and must not reject valid semantics.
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


SCRIPTS = Path(__file__).resolve().parents[1]
SERVER = SCRIPTS.parents[1] / 'Server'
HEAD = 'semantic_launcher_contract_head'
SAFE_ENV = '''
from alembic import context
owner_connection = context.config.attributes['connection']
options = dict(connection=owner_connection, target_metadata=None)
context.configure(**options)
with context.begin_transaction():
    context.run_migrations()
'''
PROBE = '''
import json,sys,socket
from pathlib import Path
sys.path.insert(0,sys.argv[1])
network_attempts=[]
def no_network(*args,**kwargs):
    network_attempts.append(True)
    raise AssertionError('Source capability probe attempted network access')
socket.create_connection=no_network
socket.socket.connect=no_network
socket.socket.connect_ex=no_network
if len(sys.argv)>3:
    sys.path.insert(0,sys.argv[3])
    import app.services.control_center_prepare
from server_control.backend_contract import audit_backend_capabilities
result=audit_backend_capabilities(Path(sys.argv[2]))
import builtins
result['test_observation']={'network_attempts':len(network_attempts),'application_settings_imported':'app.core.config' in sys.modules,
                            'provider_calls':getattr(builtins,'arena_provider_calls',0)}
print(json.dumps(result))
'''


class SemanticLauncherContractTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='arena-semantic-contract-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.backend = self.root / 'Backend with spaces'
        self.services = self.backend / 'app/services'
        self.services.mkdir(parents=True)
        (self.backend / 'app/core').mkdir()
        # Fail immediately if a source-only audit imports real settings.
        (self.backend / 'app/core/config.py').write_text(
            "raise AssertionError('Application configuration must not be imported by source-only audit')\n", encoding='utf-8')
        self.preparer = self.services / 'control_center_prepare.py'
        shutil.copy2(SERVER / 'app/services/control_center_prepare.py', self.preparer)
        (self.services / 'control_center_startup.py').write_text(
            'async def managed_startup(): pass\nasync def verify_existing_database(): pass\n', encoding='utf-8')
        (self.services / 'schema_version.py').write_text(
            f'def application_alembic_head(): return {HEAD!r}\n', encoding='utf-8')
        (self.backend / 'app/core/log_redaction.py').write_text('def sanitize_log_text(value): return value\n', encoding='utf-8')
        (self.backend / 'migrations/versions').mkdir(parents=True)
        self.environment = self.backend / 'migrations/env.py'
        self.environment.write_text(SAFE_ENV, encoding='utf-8')
        (self.backend / 'alembic.ini').write_text('[alembic]\nscript_location=migrations\n', encoding='utf-8')
        (self.backend / 'migrations/versions/one.py').write_text(
            f'revision={HEAD!r}\ndown_revision=None\n'
            "def upgrade(): raise AssertionError('Capability probe executed a migration')\n"
            "def downgrade(): raise AssertionError('Capability probe executed a downgrade')\n", encoding='utf-8')

    def mutate_receipt(self, code):
        with self.preparer.open('a', encoding='utf-8') as stream:
            stream.write('\n_original_describe = describe_capabilities\n'
                         'def describe_capabilities():\n'
                         '    result = _original_describe()\n'
                         + ''.join('    ' + line + '\n' for line in code.splitlines())
                         + '    return result\n')

    def audit(self, *, foreign=None):
        operating = {'SYSTEMROOT', 'WINDIR', 'PATH', 'TEMP', 'TMP', 'USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'COMSPEC'}
        environment = {key: value for key, value in os.environ.items() if key.upper() in operating}
        environment.update(PYTHONUTF8='1', PYTHONDONTWRITEBYTECODE='1',
                           DATABASE_URL='postgresql+psycopg2://sentinel:semantic-private-password@127.0.0.1:65430/never_contact_this')
        arguments = [sys.executable, '-B', '-c', PROBE, str(SCRIPTS), str(self.backend)]
        if foreign:
            arguments.append(str(foreign))
        result = subprocess.run(arguments, cwd=self.root, env=environment,
                                capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=35,
                                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('semantic-private-password', result.stdout)
        report = json.loads(result.stdout.strip().splitlines()[-1])
        self.assertEqual(report['test_observation']['network_attempts'], 0)
        self.assertFalse(report['test_observation']['application_settings_imported'])
        return report

    def environment_check(self, report):
        return next(check for check in report['checks'] if check['module'] == 'migrations/env.py')

    def assert_rejected_receipt(self, mutation):
        self.mutate_receipt(mutation)
        report = self.audit()
        self.assertFalse(report['ok'])
        check = self.environment_check(report)
        self.assertFalse(check['ok'])
        self.assertEqual(check['error'], 'ALEMBIC_MANAGED_CONNECTION_UNSAFE')

    def test_refactored_environment_passes_real_semantic_probe_without_configured_connections(self):
        report = self.audit()
        self.assertTrue(report['ok'], report)
        capability = self.environment_check(report)['capabilities']
        self.assertEqual(capability['protocol'], 1)
        self.assertEqual(capability['service_protocol'], 1)
        self.assertEqual(capability['required_revision'], HEAD)
        self.assertTrue(capability['supplied_connection']['provided_connection_used'])
        self.assertTrue(capability['supplied_connection']['external_transaction_preserved'])
        self.assertEqual(capability['supplied_connection']['configured_database_connections'], 0)
        self.assertEqual(capability['supplied_connection']['migration_steps_executed'], 0)

    def test_wrong_protocol_is_rejected(self):
        self.assert_rejected_receipt("result['protocol']=2")

    def test_wrong_service_protocol_is_rejected(self):
        self.assert_rejected_receipt("result['service_protocol']=2")

    def test_boolean_protocol_cannot_masquerade_as_protocol_one(self):
        self.assert_rejected_receipt("result['protocol']=True")

    def test_boolean_service_protocol_cannot_masquerade_as_protocol_one(self):
        self.assert_rejected_receipt("result['service_protocol']=True")

    def test_boolean_connection_counter_cannot_masquerade_as_integer_zero(self):
        self.assert_rejected_receipt("result['supplied_connection']['configured_database_connections']=False")

    def test_boolean_migration_counter_cannot_masquerade_as_integer_zero(self):
        self.assert_rejected_receipt("result['supplied_connection']['migration_steps_executed']=False")

    def test_missing_required_feature_is_rejected(self):
        self.assert_rejected_receipt("result['features'].pop('backup_before_upgrade')")

    def test_false_required_feature_is_rejected(self):
        self.assert_rejected_receipt("result['features']['external_transaction_owner']=False")

    def test_configured_connection_count_must_remain_zero(self):
        self.assert_rejected_receipt("result['supplied_connection']['configured_database_connections']=1")

    def test_migration_step_count_must_remain_zero(self):
        self.assert_rejected_receipt("result['supplied_connection']['migration_steps_executed']=1")

    def test_receipt_must_keep_exact_supplied_connection(self):
        self.assert_rejected_receipt("result['supplied_connection']['provided_connection_used']=False")

    def test_receipt_must_keep_external_transaction_active(self):
        self.assert_rejected_receipt("result['supplied_connection']['external_transaction_preserved']=False")

    def test_foreign_module_file_in_receipt_is_rejected(self):
        self.assert_rejected_receipt("result['module_file']=str(SERVER_ROOT/'app/services/foreign_prepare.py')")

    def test_foreign_environment_file_in_receipt_is_rejected(self):
        self.assert_rejected_receipt("result['environment_file']=str(SERVER_ROOT/'migrations/foreign_env.py')")

    def test_preparer_revision_must_match_installed_graph(self):
        self.mutate_receipt("result['required_revision']='foreign_revision'")
        report = self.audit()
        self.assertFalse(report['ok'])
        graph = next(check for check in report['checks'] if check['module'] == 'alembic_graph')
        self.assertEqual(graph['error'], 'ALEMBIC_GRAPH_MISMATCH')

    def test_graph_receipt_is_required(self):
        self.mutate_receipt("result.pop('graph')")
        report = self.audit()
        self.assertFalse(report['ok'])
        graph = next(check for check in report['checks'] if check['module'] == 'alembic_graph')
        self.assertEqual(graph['error'], 'ALEMBIC_GRAPH_UNSAFE')

    def test_foreign_graph_or_provider_paths_are_rejected(self):
        for field in ('schema_provider_file', 'script_directory', 'ini_file'):
            with self.subTest(field=field):
                original = self.preparer.read_text(encoding='utf-8')
                self.mutate_receipt(f"result['graph'][{field!r}]=str(SERVER_ROOT/'foreign')")
                report = self.audit()
                self.assertFalse(report['ok'])
                graph = next(check for check in report['checks'] if check['module'] == 'alembic_graph')
                self.assertEqual(graph['error'], 'ALEMBIC_GRAPH_MISMATCH')
                self.preparer.write_text(original, encoding='utf-8')

    def test_revision_import_io_is_guarded_before_any_graph_load(self):
        revision = self.backend / 'migrations/versions/one.py'
        revision.write_text("import socket\nsocket.create_connection(('127.0.0.1',65430))\n" +
                            revision.read_text(encoding='utf-8'), encoding='utf-8')
        report = self.audit()
        self.assertFalse(report['ok'])
        self.assertFalse(self.environment_check(report)['ok'])

    def test_startup_import_cannot_load_provider_before_guarded_probe(self):
        (self.services / 'schema_version.py').write_text(
            "import socket\nsocket.create_connection(('127.0.0.1',65430))\n"
            f"def application_alembic_head(): return {HEAD!r}\n", encoding='utf-8')
        (self.services / 'control_center_startup.py').write_text(
            'from .schema_version import application_alembic_head\n'
            'async def managed_startup(): pass\nasync def verify_existing_database(): pass\n', encoding='utf-8')
        report = self.audit()
        self.assertFalse(report['ok'])
        startup = next(check for check in report['checks'] if check['module'] == 'app.services.control_center_startup')
        self.assertEqual(startup['status'], 'blocked')

    def test_provider_graph_resolution_is_not_replayed_by_launcher(self):
        (self.services / 'schema_version.py').write_text(
            'import builtins\n'
            'def application_alembic_head():\n'
            '    builtins.arena_provider_calls=getattr(builtins,"arena_provider_calls",0)+1\n'
            '    if builtins.arena_provider_calls>1:\n'
            '        import socket\n'
            '        socket.create_connection(("127.0.0.1",65430))\n'
            f'    return {HEAD!r}\n', encoding='utf-8')
        report = self.audit()
        self.assertTrue(report['ok'], report)
        self.assertEqual(report['test_observation']['provider_calls'], 1)

    def test_missing_preparer_and_blocked_environment_are_distinct(self):
        self.preparer.unlink()
        report = self.audit()
        module = next(check for check in report['checks'] if check['module'] == 'app.services.control_center_prepare')
        self.assertFalse(module['ok'])
        self.assertEqual(module['status'], 'missing')
        blocked = self.environment_check(report)
        self.assertIsNone(blocked['ok'])
        self.assertEqual(blocked['status'], 'blocked')
        self.assertEqual(blocked['error'], 'ALEMBIC_CONNECTION_PROBE_BLOCKED')

    def test_present_preparer_import_failure_is_incompatible_not_missing(self):
        with self.preparer.open('a', encoding='utf-8') as stream:
            stream.write("\nraise ImportError('native preparer import failure')\n")
        report = self.audit()
        module = next(check for check in report['checks'] if check['module'] == 'app.services.control_center_prepare')
        self.assertEqual(module['status'], 'incompatible')
        self.assertEqual(module['error'], 'ImportError')
        self.assertIn('native preparer import failure', module['message'])
        self.assertEqual(self.environment_check(report)['status'], 'blocked')

    def test_missing_environment_has_specific_cause(self):
        self.environment.unlink()
        report = self.audit()
        self.assertFalse(report['ok'])
        self.assertEqual(self.environment_check(report)['error'], 'ALEMBIC_ENV_MISSING')

    def test_environment_opening_another_engine_fails_semantic_admission(self):
        self.environment.write_text('from sqlalchemy import create_engine\ncreate_engine("sqlite:///:memory:").connect()\n', encoding='utf-8')
        report = self.audit()
        self.assertFalse(report['ok'])
        self.assertEqual(self.environment_check(report)['error'], 'ALEMBIC_MANAGED_CONNECTION_UNSAFE')

    def test_environment_committing_owner_transaction_fails_semantic_admission(self):
        self.environment.write_text(SAFE_ENV + '\nowner_connection.commit()\n', encoding='utf-8')
        report = self.audit()
        self.assertFalse(report['ok'])
        self.assertEqual(self.environment_check(report)['error'], 'ALEMBIC_MANAGED_CONNECTION_UNSAFE')

    def test_cached_foreign_preparer_cannot_supply_a_trusted_receipt(self):
        foreign = self.root / 'Foreign backend'
        (foreign / 'app/services').mkdir(parents=True)
        (foreign / 'app/services/control_center_prepare.py').write_text(
            'def prepare_database(): pass\ndef main(): pass\ndef describe_capabilities(): return {}\n', encoding='utf-8')
        report = self.audit(foreign=foreign)
        self.assertFalse(report['ok'])
        module = next(check for check in report['checks'] if check['module'] == 'app.services.control_center_prepare')
        self.assertEqual(module['status'], 'incompatible')
        self.assertEqual(module['error'], 'BACKEND_MODULE_MISMATCH')
        self.assertEqual(self.environment_check(report)['status'], 'blocked')


if __name__ == '__main__':
    unittest.main()
