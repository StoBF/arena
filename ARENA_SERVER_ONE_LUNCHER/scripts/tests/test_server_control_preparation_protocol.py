"""Controller JSON protocol + displayed revision regressions.

No SQL, PostgreSQL, API or installer is executed. A completed child process
fixture emits the same JSON lines as the installed preparation module; the real
controller consumes them, and the real Qt preparation renderer displays state.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
import sys
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit, QProgressBar

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server_control import gui, lifecycle
from server_control.runtime import ControlRuntime


BEFORE = '0053_recipe_widget_policy'
AFTER = '0057_chat_contacts'


class CompletedPreparation:
    def __init__(self, events):
        self.returncode = 0
        self.stdin = io.StringIO()
        self.stdout = io.StringIO('\n'.join(json.dumps(event) for event in events) + '\n')

    def poll(self):
        return self.returncode

    def wait(self):
        return self.returncode


class PreparationProtocolTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['arena-preparation-protocol'])

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.runtime = ControlRuntime(self.root)
        self.runtime.python = Path(sys.executable)
        self.runtime.backend_root.mkdir()
        config = self.runtime.backend_root / 'app.env'
        config.write_text('PORT=8081\n', encoding='utf-8')
        digest = hashlib.sha256(config.read_bytes()).hexdigest()
        self.runtime.config = {'config_file': str(config), 'config_sha256': digest,
                               'database': {'kind': 'postgresql', 'name': 'hero_manager',
                                            'host': 'localhost', 'port': 5432}}
        self.runtime._configuration_digest = digest
        self.runtime._start_generation = lifecycle.generation(self.runtime.directory)
        self.backup = str(self.root / 'backups with spaces' / 'before-0053.sql')

    def rendered(self):
        view = SimpleNamespace(latest=self.runtime.progress(), busy=False,
                               stage_label=QLabel(), revision_label=QLabel(),
                               details=QPlainTextEdit(), progress=QProgressBar(),
                               pretty=gui.Window.pretty)
        gui.Window.render_preparation(view)
        self.addCleanup(view.stage_label.deleteLater)
        self.addCleanup(view.revision_label.deleteLater)
        self.addCleanup(view.details.deleteLater)
        self.addCleanup(view.progress.deleteLater)
        return view

    def test_completed_upgrade_retains_after_revision_in_controller_and_ui(self):
        events = [
            {'event': 'progress', 'stage': 'schema', 'current_revision': BEFORE, 'required_revision': AFTER},
            {'event': 'progress', 'stage': 'schema_verify', 'current_revision': AFTER, 'required_revision': AFTER},
            # The actual child result does not contain current_revision. It
            # must not overwrite the fresh verified marker with revision_before.
            {'event': 'result', 'ok': True, 'complete': True, 'stage': 'prepared',
             'code': 'DATABASE_PREPARED', 'message': 'Database prepared',
             'revision_before': BEFORE, 'revision_after': AFTER, 'required_revision': AFTER,
             'migrated_revisions': ['qa_0054', 'qa_0055', 'qa_0056', AFTER],
             'backup_path': self.backup, 'needs_upgrade': False},
        ]
        child = CompletedPreparation(events)
        with patch('server_control.startup.subprocess.Popen', return_value=child) as spawn:
            result = self.runtime._prepare_database()
        self.assertEqual(spawn.call_count, 1)
        self.assertEqual(result['revision_before'], BEFORE)
        self.assertEqual(result['revision_after'], AFTER)
        self.assertEqual(self.runtime.preparation_state['current_revision'], AFTER)
        self.assertEqual(self.runtime.preparation_state['backup_path'], self.backup)
        view = self.rendered()
        self.assertIn(AFTER, view.revision_label.text())
        self.assertNotIn(BEFORE, view.revision_label.text())
        self.assertIn('оновлено ревізій: 4', view.stage_label.text())

    def test_failed_upgrade_displays_actual_rolled_back_revision_and_keeps_backup(self):
        events = [
            {'event': 'progress', 'stage': 'migration', 'current_revision': BEFORE,
             'required_revision': AFTER, 'backup_path': self.backup},
            {'event': 'result', 'ok': False, 'complete': True, 'stage': 'migration',
             'code': 'MIGRATION_FAILED', 'message': 'original native failure SQLSTATE 42703',
             'revision_before': BEFORE, 'revision_after': BEFORE, 'required_revision': AFTER,
             'failed_revision': 'qa_0055', 'backup_path': self.backup},
        ]
        with patch('server_control.startup.subprocess.Popen', return_value=CompletedPreparation(events)):
            with self.assertRaises(RuntimeError) as failure:
                self.runtime._prepare_database()
        self.assertIn('original native failure SQLSTATE 42703', str(failure.exception))
        self.assertIn('qa_0055', str(failure.exception))
        self.assertEqual(self.runtime.preparation_state['current_revision'], BEFORE)
        self.assertEqual(self.runtime.preparation_state['backup_path'], self.backup)
        view = self.rendered()
        self.assertIn(BEFORE, view.revision_label.text())
        self.assertIn('ПОМИЛКА', view.stage_label.text())
        self.assertIn(self.backup, view.revision_label.toolTip())

    def test_child_exit_during_initial_send_clears_preparation_owner(self):
        class ClosedInput:
            closed = False

            def write(self, _request):
                raise BrokenPipeError('original initial-send failure')

            def flush(self):
                raise AssertionError('write already failed')

            def close(self):
                self.closed = True

        child = CompletedPreparation([])
        child.stdin = ClosedInput()
        with patch('server_control.startup.subprocess.Popen', return_value=child):
            with self.assertRaises(BrokenPipeError) as failure:
                self.runtime._prepare_database()
        self.assertIn('original initial-send failure', str(failure.exception))
        self.assertIsNone(self.runtime._prepare_process)
        self.assertTrue(child.stdin.closed)

    def test_pipe_close_failure_preserves_original_error_and_clears_owner(self):
        class BrokenInput:
            def write(self, _request):
                raise BrokenPipeError('original request write failure')

            def close(self):
                raise BrokenPipeError('secondary pipe close failure')

        child = CompletedPreparation([])
        child.stdin = BrokenInput()
        with patch('server_control.startup.subprocess.Popen', return_value=child):
            with self.assertRaises(BrokenPipeError) as failure:
                self.runtime._prepare_database()
        self.assertIn('original request write failure', str(failure.exception))
        self.assertNotIn('secondary pipe close failure', str(failure.exception))
        self.assertIsNone(self.runtime._prepare_process)


if __name__ == '__main__':
    unittest.main()
