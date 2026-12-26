"""Typed late-import recovery controller regressions, without pip or services.

ControlRuntime consumes controlled --check-imports JSON receipts. The installer,
child-command helper and PostgreSQL entry point are intercepted; these unit
cases prove ordering and admission, not a complete Windows startup or SQL run.
"""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server_control import lifecycle
from server_control.dependencies import DependencyError
from server_control.runtime import ControlRuntime


class LateImportRecoveryTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='arena-late-imports-')
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.runtime = ControlRuntime(self.root)
        self.runtime.backend_root.mkdir()
        self.runtime.python = Path(sys.executable)
        self.configuration = self.runtime.backend_root / 'app.env'
        self.configuration.write_text('# Controlled fixture; no real backend configuration.\n', encoding='utf-8')
        self.runtime.config = {'config_file': str(self.configuration), 'settings_source': {'database': 'fixture'}}
        self.runtime._startup_environment = {'FIXTURE_ENVIRONMENT': 'preserved'}
        self.runtime._start_generation = lifecycle.generation(self.runtime.directory)
        self.events = []
        self.child_environments = []

    @staticmethod
    def result(data=None, *, code=2, stderr=''):
        return subprocess.CompletedProcess(['fixture-check-imports'], code,
            stdout='' if data is None else json.dumps(data), stderr=stderr)

    @classmethod
    def missing(cls, name='late_external_library', *, kind='ModuleNotFoundError', error=None):
        return cls.result({'ok': False, 'code': 'BACKEND_IMPORT_FAILED', 'error_type': kind,
                           'missing_module': name, 'error': error or f'{kind}: controlled import failure'})

    @classmethod
    def success(cls, *, code=0):
        return cls.result({'ok': True, 'backend_root': 'fixture', 'lifespan_started': False}, code=code)

    def fixture(self, results):
        remaining = iter(results)
        stack = ExitStack()
        self.addCleanup(stack.close)
        def check(arguments, **kwargs):
            self.events.append('check-imports')
            self.assertEqual(arguments[0], self.runtime.python)
            self.assertEqual(arguments[-1], '--check-imports')
            self.assertEqual(kwargs['cwd'], self.runtime.backend_root)
            self.assertEqual(kwargs['timeout'], 40)
            self.assertEqual(kwargs['env']['ARENA_CONTROL_BACKEND_ROOT'], str(self.runtime.backend_root))
            self.assertEqual(kwargs['env']['ARENA_CONTROL_MANAGED'], 'true')
            self.assertEqual(kwargs['env']['RUN_ALEMBIC_ON_STARTUP'], 'false')
            self.assertEqual(kwargs['env']['FIXTURE_ENVIRONMENT'], 'preserved')
            self.child_environments.append(dict(kwargs['env']))
            return next(remaining)
        commands = stack.enter_context(patch('server_control.runtime._run', side_effect=check))
        def repair(python, backend, environment, **kwargs):
            self.events.append('verify-or-repair')
            self.assertIs(python, self.runtime.python)
            self.assertEqual(backend, self.runtime.backend_root)
            self.assertIs(environment, self.runtime._startup_environment)
            self.assertIs(kwargs['state'], self.runtime._dependency_state)
            self.assertEqual(kwargs['required_imports'], ('late_external_library',))
            kwargs['state']['repair_attempted'] = True
            environment['LATE_REPAIR_MARKER'] = 'updated-private-environment'
            return {'ok': True, 'dependencies_ok': True, 'python': str(python), 'version': 'fixture',
                    'checks': [{'module': 'late_external_library', 'ok': True}]}
        installer = stack.enter_context(patch('server_control.dependencies.ensure_runtime', side_effect=repair))
        postgres = stack.enter_context(patch('server_control.postgres.start_existing'))
        api = stack.enter_context(patch('server_control.startup.subprocess.Popen'))
        return commands, installer, postgres, api

    def assert_no_services(self, postgres, api):
        postgres.assert_not_called()
        api.assert_not_called()
        self.assertIsNone(self.runtime._process)

    def test_typed_external_missing_uses_same_interpreter_environment_then_rechecks_once(self):
        commands, installer, postgres, api = self.fixture([self.missing(), self.success()])
        self.runtime._check_backend_imports()
        self.assertEqual(self.events, ['check-imports', 'verify-or-repair', 'check-imports'])
        self.assertEqual(commands.call_count, 2)
        self.assertEqual(installer.call_count, 1)
        self.assertNotIn('LATE_REPAIR_MARKER', self.child_environments[0])
        self.assertEqual(self.child_environments[1]['LATE_REPAIR_MARKER'], 'updated-private-environment')
        self.assertEqual(self.runtime._checks['backend_imports']['status'], 'ok')
        self.assertEqual(self.runtime._checks['dependencies']['status'], 'ok')
        self.assert_no_services(postgres, api)

    def test_missing_app_package_is_source_failure_and_never_uses_installer(self):
        commands, installer, postgres, api = self.fixture([self.missing('app')])
        with self.assertRaises(RuntimeError):
            self.runtime._check_backend_imports()
        self.assertEqual(commands.call_count, 1)
        installer.assert_not_called()
        self.assert_no_services(postgres, api)

    def test_missing_app_submodule_is_source_failure_and_never_uses_installer(self):
        commands, installer, postgres, api = self.fixture([self.missing('app.services.incomplete_source')])
        with self.assertRaises(RuntimeError):
            self.runtime._check_backend_imports()
        self.assertEqual(commands.call_count, 1)
        installer.assert_not_called()
        self.assert_no_services(postgres, api)

    def test_import_error_is_not_treated_as_missing_external_package(self):
        commands, installer, postgres, api = self.fixture([self.missing(kind='ImportError',
            error="ImportError: ModuleNotFoundError: No module named 'late_external_library'")])
        with self.assertRaises(RuntimeError) as error:
            self.runtime._check_backend_imports()
        self.assertIn('ImportError', str(error.exception))
        self.assertEqual(commands.call_count, 1)
        installer.assert_not_called()
        self.assert_no_services(postgres, api)

    def test_unstructured_text_cannot_trigger_package_repair(self):
        commands, installer, postgres, api = self.fixture([self.result(stderr="ModuleNotFoundError: No module named 'late_external_library'")])
        with self.assertRaises(RuntimeError):
            self.runtime._check_backend_imports()
        self.assertEqual(commands.call_count, 1)
        installer.assert_not_called()
        self.assert_no_services(postgres, api)

    def test_second_missing_package_after_repair_fails_without_another_cycle(self):
        commands, installer, postgres, api = self.fixture([self.missing(), self.missing('different_external_library')])
        with self.assertRaises(RuntimeError):
            self.runtime._check_backend_imports()
        self.assertEqual(self.events, ['check-imports', 'verify-or-repair', 'check-imports'])
        self.assertEqual(commands.call_count, 2)
        self.assertEqual(installer.call_count, 1)
        self.assertEqual(self.runtime._checks['backend_imports']['status'], 'error')
        self.assertEqual(self.runtime._checks['backend_imports']['detail']['missing_module'], 'different_external_library')
        self.assert_no_services(postgres, api)

    def test_failed_repair_preserves_failure_and_does_not_repeat_import_or_install(self):
        commands, installer, postgres, api = self.fixture([self.missing()])
        installer.side_effect = DependencyError('original installer failure', {'ok': False})
        with self.assertRaises(DependencyError) as error:
            self.runtime._check_backend_imports()
        self.assertIn('original installer failure', str(error.exception))
        self.assertEqual(commands.call_count, 1)
        self.assertEqual(installer.call_count, 1)
        self.assert_no_services(postgres, api)

    def test_successful_first_import_check_never_uses_installer(self):
        commands, installer, postgres, api = self.fixture([self.success()])
        self.runtime._check_backend_imports()
        self.assertEqual(commands.call_count, 1)
        installer.assert_not_called()
        self.assert_no_services(postgres, api)

    def test_nonzero_child_exit_cannot_be_hidden_by_ok_receipt(self):
        commands, installer, postgres, api = self.fixture([self.success(code=7)])
        with self.assertRaises(RuntimeError):
            self.runtime._check_backend_imports()
        self.assertEqual(commands.call_count, 1)
        installer.assert_not_called()
        self.assert_no_services(postgres, api)

    def test_missing_module_without_structured_name_never_guesses_from_message(self):
        commands, installer, postgres, api = self.fixture([self.missing(None, error="No module named 'late_external_library'")])
        with self.assertRaises(RuntimeError):
            self.runtime._check_backend_imports()
        self.assertEqual(commands.call_count, 1)
        installer.assert_not_called()
        self.assert_no_services(postgres, api)

    def test_cancellation_prevents_both_import_and_installer(self):
        commands, installer, postgres, api = self.fixture([])
        self.runtime.request_stop()
        with self.assertRaises(lifecycle.StartupCancelled):
            self.runtime._check_backend_imports()
        commands.assert_not_called()
        installer.assert_not_called()
        self.assert_no_services(postgres, api)


if __name__ == '__main__':
    unittest.main()
