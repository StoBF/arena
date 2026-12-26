"""Rendered Qt UI regressions; no PostgreSQL, API or dependency installation.

Optional --render writes individual PNG/JSON files, never an archive. Input in
these tests is QtTest widget input, not a physical pointer or Windows OS DPI
change. QT_SCALE_FACTOR must be set before launching each render process.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import hashlib
import os
from pathlib import Path
from types import SimpleNamespace
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtTest import QTest
from PySide6.QtGui import QFontDatabase, QFontInfo
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from server_control import gui


LONG_PATH = ('D:/Arena installation with spaces/Retained game database and backups/'
             '2026-12-13/hero_manager-before-0053_recipe_widget_policy-to-0057_chat_contacts.sql')
LONG_ERROR = ('Не вдалося завершити резервну копію налаштованої бази даних. '
              'Наявні дані збережено. Перевірте доступ до каталогу та вільний простір: '
              + LONG_PATH + '. PostgreSQL повернув відмову доступу. ' * 6)
CURRENT = '0053_recipe_widget_policy'
REQUIRED = '0057_chat_contacts'
REPLACEMENT_FILES = ['scripts/server_control/backend_contract.py', 'Server/app/services/control_center_prepare.py'] + [
    f'Server/retained folder with spaces/component {index}/complete backend replacement {index}.py' for index in range(24)]


def load_test_fonts():
    # Windows' offscreen plugin does not enumerate its registry fonts under
    # the restricted test token. Explicit read-only font loading lets this
    # noninteractive layout test use the very same Segoe UI glyph metrics.
    fonts = []
    for name in ('segoeui.ttf', 'segoeuib.ttf', 'seguisym.ttf', 'consola.ttf'):
        path = Path('C:/Windows/Fonts') / name
        if path.is_file():
            identifier = QFontDatabase.addApplicationFont(str(path))
            if identifier >= 0:
                fonts.extend(QFontDatabase.applicationFontFamilies(identifier))
    return fonts


class UiRuntime:
    def __init__(self, _root):
        self.profile = 'current'
        self.owned = False
        self.directory = Path(__file__).parent
        self.log_path = self.directory / 'unused-ui-fixture.log'
        self.error = None
        self.stop_requests = 0
        self.config = {'backend_root': 'D:/Arena installation with spaces/Server',
                       'python': 'D:/Arena installation with spaces/Server.venv/Scripts/python.exe',
                       'config_file': 'D:/Arena installation with spaces/Server/app.env',
                       'port': 8081, 'profile': 'current'}
        self.state = {'status': 'OFFLINE', 'config': dict(self.config), 'owned': False,
                      'postgres_state': {'status': 'STOPPED'}, 'fastapi_state': {'status': 'STOPPED'}}

    def progress(self):
        return dict(self.state)

    def logs(self, **_kwargs):
        return []

    def request_stop(self):
        self.stop_requests += 1

    def start(self):
        raise AssertionError('The UI test must not start any service')

    stop = restart = preflight = diagnostics = adapters = discover = snapshot = start


@contextmanager
def window_fixture():
    # Keep submit patched through queued singleShot(discover), so this is a
    # rendered interface test with controlled state and no hidden services.
    # A plain function avoids PySide's receiver introspection of MagicMock
    # descriptors on a QObject subclass (PySide 6.10 / Python 3.14).
    with patch.object(gui, 'ControlRuntime', UiRuntime), patch.object(gui.Window, 'submit', lambda *_args: None):
        window = gui.Window(autostart=False)
        window.timer.stop()
        window.config = dict(window.runtime.config)
        window.latest = window.runtime.progress()
        window.render_identity()
        window.adapters_combo.addItem('Ethernet · 192.168.10.25', {'address': '192.168.10.25'})
        window.render_snapshot()
        window.show()
        QApplication.processEvents()
        try:
            yield window
        finally:
            window.busy = False
            if isinstance(window.runtime, UiRuntime):
                window.runtime.owned = False
            window.close()
            window.deleteLater()
            QApplication.processEvents()


def apply_state(window, state):
    busy = state == 'busy'
    failed = state in ('failed', 'configuration_failed')
    window.busy = busy
    window.active_operation = 'start' if busy else None
    preparation = {'status': 'STARTING' if busy else 'ERROR' if failed else 'READY',
                   'stage': 'backup' if busy else 'failed' if failed else 'ready',
                   'current_revision': CURRENT if state != 'ready' else REQUIRED,
                   'required_revision': REQUIRED, 'backup_path': LONG_PATH if state == 'ready' else None,
                   'migrated_revisions': ['qa_revision_1', 'qa_revision_2', 'qa_revision_3', REQUIRED] if state == 'ready' else [],
                   'progress_percent': 35 if busy else 100,
                   'message': LONG_ERROR if failed else 'Створюємо повну резервну копію перед оновленням.'}
    window.latest.update({'status': 'STARTING' if busy else 'ERROR' if failed else 'ONLINE',
                          'preparation_state': preparation,
                          'postgres_state': {'status': 'RUNNING'},
                          'fastapi_state': {'status': 'STOPPED' if busy else 'ERROR' if failed else 'READY'}})
    window.runtime.state = dict(window.latest)
    window.notice.setText(LONG_ERROR if failed else 'Підготовка триває; повторний START не створює другого процесу.' if busy else 'Сервер готовий. Резервну копію й результат оновлення збережено у журналі.')
    window.check_rows = {
        'database_preparation': {'name': 'database_preparation', 'status': 'error' if state == 'failed' else 'pending' if busy else 'ok',
                                 'detail': preparation, 'action': LONG_ERROR if state == 'failed' else 'Поточний START продовжиться автоматично.'},
        'readiness': {'name': 'readiness', 'status': 'pending' if busy else 'error' if state == 'failed' else 'ok',
                      'detail': {'error': LONG_ERROR} if state == 'failed' else {'status': 'ready', 'ready': True, 'code': 'READY'}},
    }
    if state == 'configuration_failed':
        error = ("ImportError: cannot import name 'configuration_file' from 'app.core.config' "
                 '(D:/Arena installation with spaces/Server/app/core/config.py). '
                 'PostgreSQL і API не запускалися. Журнал: ' + LONG_PATH)
        preparation.update(stage='configuration', message=error, current_revision=None, required_revision=None)
        window.notice.setText(error)
        window.check_rows = {
            'dependencies': {'name': 'dependencies', 'status': 'ok', 'detail': {'ok': True, 'checks': [
                {'module': 'greenlet', 'ok': True}, {'module': 'sqlalchemy.ext.asyncio', 'ok': True}]}},
            'configuration': {'name': 'configuration', 'status': 'error', 'detail': error},
            'source_compatibility': {'name': 'source_compatibility', 'status': 'error', 'detail': {
                'ok': False, 'missing': ['app.services.control_center_prepare', 'migrations/env.py'],
                'checks': [{'module': 'app.services.control_center_prepare', 'ok': False, 'error': 'BACKEND_HELPER_MISSING'},
                           {'module': 'migrations/env.py', 'ok': False, 'error': 'ALEMBIC_MANAGED_CONNECTION_MISSING'}],
                'required_files': REPLACEMENT_FILES}},
        }
    window.render_checks()
    window.details.setPlainText(gui.Window.pretty(preparation))
    window.history.append({'time': '12:00:00', 'level': 'ERROR' if state == 'failed' else 'INFO',
                           'message': LONG_ERROR if state == 'failed' else LONG_PATH})
    window.render_logs()
    window.render_snapshot()
    QApplication.processEvents()


def geometry_errors(window):
    errors = []
    host = window.centralWidget()
    # Actions must remain inside the central widget and retain their full text
    # width. Scrollable metric content is allowed to be outside its viewport.
    for button in window.findChildren(QPushButton):
        if not button.isVisibleTo(window):
            continue
        position = button.mapTo(host, QPoint())
        rectangle = QRect(position, button.size())
        # A control in overflowing content is reached with its native scroll
        # area. It need not already be on screen at scroll position zero.
        parent = button.parentWidget()
        scroll = None
        while parent and parent is not window:
            if isinstance(parent, QScrollArea):
                scroll = parent
                break
            parent = parent.parentWidget()
        if scroll is None and not host.rect().contains(rectangle):
            errors.append(f'action outside work area: {button.text()} {rectangle.getRect()}')
        text_width = button.fontMetrics().horizontalAdvance(button.text())
        if button.width() < text_width + 20:
            errors.append(f'action text clipped: {button.text()} width={button.width()} text={text_width}')
    # Only peers in the same native layout may be compared: tab pages and a
    # scroll viewport intentionally overlap their container, not each other.
    for flow in window.findChildren(gui.FlowLayout):
        items = [flow.itemAt(i) for i in range(flow.count())
                 if not flow.itemAt(i).isEmpty() and flow.itemAt(i).widget().isVisibleTo(window)]
        for index, first in enumerate(items):
            for second in items[index + 1:]:
                if first.geometry().intersects(second.geometry()):
                    errors.append('toolbar controls overlap')
    for widget in window.findChildren(QLabel):
        if not widget.wordWrap() or widget.textFormat() != Qt.TextFormat.PlainText:
            continue
        if widget.isVisibleTo(window):
            bounds = widget.fontMetrics().boundingRect(QRect(0, 0, widget.width(), 10000),
                                                       int(Qt.TextFlag.TextWordWrap), widget.text())
            if bounds.height() > widget.height() + 2:
                errors.append(f'wrapped label clipped: {widget.text()} needs={bounds.height()} height={widget.height()}')
    if window.start_button.isVisibleTo(window):
        if window.start_button.geometry().intersects(window.stop_button.geometry()):
            errors.append('START and STOP overlap')
    return errors


class LayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['arena-ui-test'])
        load_test_fonts()
        cls.app.setStyleSheet(gui.STYLE)

    def test_primary_actions_reflow_in_narrow_window_without_losing_text(self):
        with window_fixture() as window:
            window.resize(600, 560)
            QApplication.processEvents()
            self.assertEqual(geometry_errors(window), [])
            self.assertEqual(window._card_columns, 2)
            self.assertGreater(window.stop_button.geometry().top(), window.start_button.geometry().top() - 1)

    def test_long_error_does_not_expand_window_and_remains_copyable(self):
        with window_fixture() as window:
            window.resize(900, 640)
            QApplication.processEvents()
            before = window.size()
            apply_state(window, 'failed')
            self.assertEqual(window.size(), before)
            self.assertEqual(window.notice.toPlainText(), LONG_ERROR)
            self.assertIn(LONG_PATH, window.details.toPlainText())
            self.assertIn(CURRENT, window.revision_label.text())
            self.assertIn(REQUIRED, window.revision_label.text())
            self.assertEqual(geometry_errors(window), [])

    def test_completed_backup_and_migration_are_compact_with_full_detail(self):
        with window_fixture() as window:
            apply_state(window, 'ready')
            self.assertIn('копію збережено', window.stage_label.text())
            self.assertIn('оновлено ревізій: 4', window.stage_label.text())
            self.assertIn(LONG_PATH, window.revision_label.toolTip())
            self.assertIn(REQUIRED, window.revision_label.text())
            apply_state(window, 'busy')
            self.assertNotIn('копію збережено', window.stage_label.text())

    def test_quiescence_and_cleanup_stages_keep_ukrainian_labels(self):
        with window_fixture() as window:
            apply_state(window, 'busy')
            for stage, expected in (('quiescence', 'зупинка запису'), ('cleanup', 'завершення підготовки')):
                with self.subTest(stage=stage):
                    window.latest['preparation_state']['stage'] = stage
                    window.render_preparation()
                    self.assertEqual(window.stage_label.text(), 'Етап: ' + expected)

    def test_dependency_boolean_receipt_renders_verified_modules(self):
        receipt = {'ok': True, 'checks': [{'module': 'greenlet', 'ok': True},
                                         {'module': 'sqlalchemy.ext.asyncio', 'ok': True}]}
        text = gui.Window.check_summary('dependencies', receipt)
        self.assertIn('Імпортовано 2 модулів', text)
        self.assertNotIn('None', text)
        receipt['checks'][1] = {'module': 'sqlalchemy.ext.asyncio', 'ok': False, 'error': 'ImportError'}
        self.assertIn('sqlalchemy.ext.asyncio: ImportError', gui.Window.check_summary('dependencies', receipt))

    def test_source_compatibility_summary_keeps_full_replacement_set_copyable(self):
        with window_fixture() as window:
            apply_state(window, 'configuration_failed')
            full_set = REPLACEMENT_FILES + [
                f'Server/very long retained folder with spaces/component {index}/complete backend replacement {index}.py'
                for index in range(220)]
            window.check_rows['source_compatibility']['detail']['required_files'] = full_set
            window.render_checks()
            window.tabs.setCurrentIndex(3)
            row = list(gui.CHECK_NAMES).index('source_compatibility')
            summary = window.check_table.item(row, 2).text()
            self.assertEqual(summary, 'Не пройдено: 2 перевірки. Повний перелік файлів — у деталях.')
            self.assertNotIn(REPLACEMENT_FILES[-1], summary)
            window.check_table.selectRow(row)
            window.tabs.widget(3).ensureWidgetVisible(window.details)
            QApplication.processEvents()
            window.details.selectAll()
            QTest.keyClick(window.details, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
            copied = QApplication.clipboard().text()
            parsed = json.loads(copied)
            self.assertGreater(len(copied), 12000)
            self.assertEqual(parsed['required_files'], full_set)
            self.assertEqual(parsed['missing'], ['app.services.control_center_prepare', 'migrations/env.py'])
            self.assertIn('BACKEND_HELPER_MISSING', copied)
            self.assertIn('ALEMBIC_MANAGED_CONNECTION_MISSING', copied)
            self.assertEqual(gui.Window.check_summary('source_compatibility', {
                'ok': True, 'checks': [{'module': 'verified_module', 'ok': True}], 'required_files': REPLACEMENT_FILES}),
                'Сумісність підтверджено · 1 перевірка.')

    def test_structured_details_redact_secrets_without_cutting_other_records(self):
        data = {'required_files': REPLACEMENT_FILES * 10, 'database_url': 'postgresql://fixture:private-db-pass@localhost/owned_test',
                'token': 'private-token', 'PGPASSWORD': 'private-env-pass', 'nested': {'authorization': 'Bearer private-header'},
                'error': 'Very long actionable native cause ' * 600 + 'LAST_CAUSE_MARKER'}
        rendered = gui.Window.pretty(data)
        parsed = json.loads(rendered)
        self.assertEqual(parsed['required_files'], data['required_files'])
        self.assertEqual(parsed['error'], data['error'])
        for secret in ('private-db-pass', 'private-token', 'private-env-pass', 'private-header'):
            self.assertNotIn(secret, rendered)

    def test_progress_checks_replace_stale_previous_attempt_rows(self):
        with window_fixture() as window:
            window.check_rows = {'dependencies': {'name': 'dependencies', 'status': 'unknown', 'detail': 'old'},
                                 'postgres_service': {'name': 'postgres_service', 'status': 'error', 'detail': 'stale failure'}}
            window.runtime.state['checks'] = [{'name': 'dependencies', 'status': 'ok', 'detail': {
                'ok': True, 'checks': [{'module': 'greenlet', 'ok': True}]}}]
            window.refresh_progress()
            self.assertEqual(window.check_rows['dependencies']['status'], 'ok')
            self.assertNotIn('postgres_service', window.check_rows)
            self.assertEqual(window.check_table.item(list(gui.CHECK_NAMES).index('dependencies'), 1).text(), 'УСПІШНО')
            window.check_table.selectRow(list(gui.CHECK_NAMES).index('dependencies'))
            selected = window.details.toPlainText()
            window.refresh_progress()
            self.assertTrue(window.check_table.selectedItems())
            self.assertEqual(window.details.toPlainText(), selected)
            window.runtime.state['checks'][0].update(status='error', detail='fresh verification failure')
            window.refresh_progress()
            self.assertEqual(window.check_table.item(list(gui.CHECK_NAMES).index('dependencies'), 1).text(), 'ПОМИЛКА')
            window.runtime.state['checks'] = []
            window.refresh_progress()
            self.assertEqual(window.check_rows, {})

    def test_stale_discovery_success_and_failure_do_not_replace_busy_attempt(self):
        with window_fixture() as window:
            apply_state(window, 'busy')
            window.lifecycle_epoch = 2
            original_notice = window.notice.text()
            for failed in (False, True):
                with self.subTest(failed=failed):
                    window.pending.add('discover')
                    window.workers['discover'] = SimpleNamespace(lifecycle_epoch=1)
                    if failed:
                        window.failed('discover', 'stale configuration ImportError')
                    else:
                        window.finished('discover', {'config': dict(window.config, port=9999)})
                    self.assertTrue(window.busy)
                    self.assertEqual(window.config['port'], 8081)
                    self.assertEqual(window.notice.text(), original_notice)

    def test_configuration_error_has_one_copyable_cause_and_error_heading(self):
        with window_fixture() as window:
            error = 'Помилка читання конфігурації: ImportError configuration_file. Журнал: ' + LONG_PATH
            window.runtime.state.update(status='ERROR', preparation_state={
                'status': 'FAILED', 'stage': 'configuration', 'message': error})
            window.failed('discover', error)
            self.assertEqual(window.notice.text(), error)
            self.assertEqual(window.notice.text().count(error), 1)
            self.assertIn('ПОМИЛКА', window.state_label.text())
            self.assertIn('читання налаштувань backend', window.stage_label.text())
            self.assertIn('ImportError', window.details.toPlainText())

    def test_real_runtime_configuration_failure_keeps_verified_dependency_in_qt(self):
        # Actual selected-interpreter dependency/configuration subprocesses;
        # no application lifespan, PostgreSQL, SQL, API or installer is run.
        from server_control.dependencies import _inspect
        from server_control.runtime import ControlRuntime
        with tempfile.TemporaryDirectory(prefix='arena-ui-checks-') as temporary:
            root = Path(temporary)
            backend = root / 'Server'
            (backend / 'app/core').mkdir(parents=True)
            (backend / 'app/main.py').write_text('# Must not be imported by this failing configuration test.\n', encoding='utf-8')
            (backend / 'app/core/config.py').write_text(
                'raise ImportError("cannot import name configuration_file; postgresql+asyncpg://fixture:ui-private-password@localhost/owned_test")\n',
                encoding='utf-8')
            runtime = ControlRuntime(root)
            runtime.python = Path(sys.executable)
            before = _inspect(runtime.python, backend, runtime._environment(), 35)
            self.assertTrue(before.get('dependencies_ok'), 'Test interpreter imports unavailable; installer must not run')
            result = runtime.start()
            self.assertFalse(result['ok'])
            self.assertIsNone(runtime._process)
            self.assertFalse(runtime._dependency_state.get('repair_attempted'))
            with window_fixture() as window:
                window.runtime = runtime
                window.latest = runtime.progress()
                window.finished('start', result)
                by_name = {row['name']: row for row in runtime.progress()['checks']}
                self.assertEqual(by_name['dependencies']['status'], 'ok')
                for name, state in (('dependencies', 'УСПІШНО'), ('configuration', 'ПОМИЛКА'), ('source_compatibility', 'ПОМИЛКА')):
                    row = list(gui.CHECK_NAMES).index(name)
                    self.assertEqual(window.check_table.item(row, 0).text(), gui.CHECK_NAMES[name])
                    self.assertEqual(window.check_table.item(row, 1).text(), state)
                self.assertIn('ImportError', window.notice.text())
                self.assertNotIn('ui-private-password', window.notice.text() + window.details.toPlainText() + window.console.toPlainText())
                self.assertEqual(window.check_rows, by_name)

    def test_stop_signals_busy_migration_without_second_lifecycle_worker(self):
        with window_fixture() as window:
            apply_state(window, 'busy')
            self.assertTrue(window.stop_button.isEnabled())
            QTest.mouseClick(window.stop_button, Qt.MouseButton.LeftButton)
            self.assertEqual(window.runtime.stop_requests, 1)
            self.assertTrue(window.busy)
            window.render_snapshot()
            self.assertFalse(window.stop_button.isEnabled())
            window.operation('start', window.runtime.start)
            self.assertEqual(window.runtime.stop_requests, 1)
            self.assertFalse(window.start_button.isEnabled())

    def test_start_action_generation_is_captured_before_worker_queue(self):
        with window_fixture() as window:
            seen = []
            captured = lambda: None
            window.runtime.start_action = lambda *, restart=False: seen.append(restart) or captured
            submitted = []
            window.submit = lambda key, fn: submitted.append((key, fn))
            window.operation('start', window.runtime.start)
            self.assertEqual(seen, [False])
            self.assertEqual(submitted, [('start', captured)])
            # A second click while queued cannot acquire another lifecycle.
            window.operation('start', window.runtime.start)
            self.assertEqual(seen, [False])

    def test_diagnostic_row_has_full_selectable_detail(self):
        with window_fixture() as window:
            apply_state(window, 'failed')
            window.tabs.setCurrentIndex(3)
            QApplication.processEvents()
            row = list(gui.CHECK_NAMES).index('database_preparation')
            window.check_table.selectRow(row)
            QApplication.processEvents()
            self.assertIn(LONG_PATH, window.details.toPlainText())
            self.assertIn(LONG_ERROR, window.details.toPlainText())
            self.assertGreater(window.check_table.rowHeight(row), 46)

    def test_start_reachable_after_readonly_discovery_missing_dependency(self):
        with window_fixture() as window:
            window.config = {}
            window.latest = {}
            window.failed('discover', 'Не імпортовано greenlet у вибраному Python.')
            self.assertTrue(window.start_button.isEnabled())
            self.assertIn('greenlet', window.notice.text())
            window.render_snapshot()
            self.assertTrue(window.start_button.isEnabled())

    def test_denied_backend_ownership_does_not_raise_in_qt_callbacks(self):
        class DeniedRuntime(UiRuntime):
            owned_reads = 0

            @property
            def owned(self):
                self.owned_reads += 1
                raise RuntimeError('AccessDenied: registered API ownership')

            @owned.setter
            def owned(self, _value):
                pass

        with window_fixture() as window:
            window.runtime.__class__ = DeniedRuntime
            window.runtime.state['owned'] = True
            window.latest = window.runtime.progress()
            window.failed('start', 'AccessDenied: registered API ownership')
            self.assertFalse(window.profile_combo.isEnabled())
            self.assertIn('AccessDenied', window.notice.text())
            window.finished('start', dict(window.runtime.progress(), ok=False,
                                          error='AccessDenied: registered API ownership'))
            self.assertFalse(window.profile_combo.isEnabled())
            window.close()
            self.assertTrue(window.closing)
            self.assertTrue(window.busy)
            self.assertEqual(window.active_operation, 'stop')
            self.assertEqual(window.runtime.owned_reads, 0)
            window.runtime.state['owned'] = False

    def test_autostart_keeps_same_controller_after_discovery_failure(self):
        with window_fixture() as window:
            window.config = {}
            window.auto_start_pending = True
            window.failed('discover', 'Не імпортовано greenlet у вибраному Python.')
            QApplication.processEvents()
            self.assertFalse(window.auto_start_pending)
            self.assertTrue(window.busy)
            self.assertEqual(window.active_operation, 'start')

    def test_scrolling_reaches_copy_ip_and_diagnostics_full_details(self):
        with window_fixture() as window:
            window.resize(600, 458)
            QApplication.processEvents()
            window.dashboard_scroll.ensureWidgetVisible(window.copy_ip_button)
            QApplication.processEvents()
            QTest.mouseClick(window.copy_ip_button, Qt.MouseButton.LeftButton)
            self.assertEqual(QApplication.clipboard().text(), '192.168.10.25')
            window.tabs.setCurrentIndex(3)
            apply_state(window, 'failed')
            scroll = window.tabs.widget(3)
            scroll.ensureWidgetVisible(window.details)
            QApplication.processEvents()
            self.assertTrue(window.details.isVisibleTo(window))
            self.assertGreater(window.details.height(), 40)

    def test_approval_identity_is_copyable_and_buttons_fit_narrow_workarea(self):
        with window_fixture() as window:
            cluster = {'data_directory': LONG_PATH + '/pgsql/data',
                       'pg_ctl': LONG_PATH + '/pgsql/bin/pg_ctl.exe', 'binary_version': '17.2',
                       'port': 5432, 'system_identifier': '7717383009335750816', 'expected_database': 'hero_manager'}
            dialog = gui.PostgresApprovalDialog(window, cluster, resume_start=True)
            dialog.resize(560, 420)
            dialog.show()
            QApplication.processEvents()
            self.assertIn(cluster['data_directory'], dialog.identity_text.toPlainText())
            self.assertIn('5432', dialog.identity_text.toPlainText())
            self.assertIn('hero_manager', dialog.identity_text.toPlainText())
            self.assertIn('продовжиться автоматично', dialog.policy.text())
            for button in dialog.findChildren(QPushButton):
                self.assertTrue(dialog.rect().contains(QRect(button.mapTo(dialog, QPoint()), button.size())))
            yes = dialog.findChild(QPushButton, 'approve_postgres')
            QTest.mouseClick(yes, Qt.MouseButton.LeftButton)
            self.assertEqual(dialog.result(), gui.QDialog.DialogCode.Accepted)
            dialog.deleteLater()


def render(output, physical_size):
    app = QApplication.instance() or QApplication(['arena-layout-render'])
    loaded_fonts = load_test_fonts()
    app.setStyleSheet(gui.STYLE)
    output.mkdir(parents=True, exist_ok=False)
    scale = float(os.environ.get('QT_SCALE_FACTOR', '1'))
    report = {'scope': 'Real Qt widgets, controlled runtime; no PostgreSQL/API. Qt scale simulation, not an OS DPI change.',
              'platform': app.platformName(), 'qt_scale_factor': scale,
              'requested_work_area_physical': physical_size,
              'actual_screen_logical': app.primaryScreen().availableGeometry().getRect(),
              'actual_screen_device_pixel_ratio': app.primaryScreen().devicePixelRatio(),
              'actual_screen_logical_dpi': app.primaryScreen().logicalDotsPerInch(),
              'actual_screen_physical_dpi': app.primaryScreen().physicalDotsPerInch(),
              'font': QFontInfo(app.font()).family(), 'explicit_test_fonts': loaded_fonts, 'cases': []}
    report['source_sha256'] = hashlib.sha256(Path(gui.__file__).read_bytes()).hexdigest()
    report['test_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    with window_fixture() as window:
        for size_name, width, height in (
                ('workarea', int((physical_size[0] - 32) / scale), int((physical_size[1] - 80) / scale)),
                ('narrow', 600, max(420, int((physical_size[1] - 80) / scale)))):
            window.resize(width, height)
            for state in ('busy', 'failed', 'configuration_failed', 'ready'):
                apply_state(window, state)
                for tab in range(window.tabs.count()):
                    window.tabs.setCurrentIndex(tab)
                    QApplication.processEvents()
                    QTest.qWait(30)
                    errors = geometry_errors(window)
                    filename = f'{size_name}-{state}-tab{tab}.png'
                    captured = window.grab()
                    if not captured.save(str(output / filename)):
                        raise RuntimeError('Could not write Qt rendered PNG')
                    report['cases'].append({'window': size_name, 'state': state, 'tab': tab,
                                            'logical_client': [window.width(), window.height()],
                                            'png_physical': [captured.width(), captured.height()],
                                            'errors': errors, 'screenshot': filename})
            cluster = {'data_directory': LONG_PATH + '/pgsql/data', 'pg_ctl': LONG_PATH + '/pgsql/bin/pg_ctl.exe',
                       'binary_version': '17.2', 'port': 5432, 'system_identifier': '7717383009335750816',
                       'expected_database': 'hero_manager'}
            dialog = gui.PostgresApprovalDialog(window, cluster, resume_start=True)
            dialog.resize(min(740, width), min(520, height))
            dialog.show()
            QApplication.processEvents()
            filename = f'{size_name}-approval.png'
            image = dialog.grab()
            image.save(str(output / filename))
            errors = []
            for button in dialog.findChildren(QPushButton):
                if not dialog.rect().contains(QRect(button.mapTo(dialog, QPoint()), button.size())):
                    errors.append('approval action outside dialog')
            report['cases'].append({'window': size_name, 'state': 'approval', 'tab': 'dialog',
                                    'logical_client': [dialog.width(), dialog.height()],
                                    'png_physical': [image.width(), image.height()], 'errors': errors, 'screenshot': filename})
            dialog.reject()
            dialog.deleteLater()
            QApplication.processEvents()
    report['ok'] = all(not case['errors'] for case in report['cases'])
    (output / 'result.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'ok': report['ok'], 'cases': len(report['cases']), 'output': str(output)}))
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    if '--matrix' in sys.argv:
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument('--matrix', type=Path, required=True)
        parser.add_argument('--platform', choices=('windows', 'offscreen'), default='windows')
        args = parser.parse_args()
        args.matrix.mkdir(parents=True, exist_ok=False)
        results = []
        for size in ('1366x768', '1920x1080'):
            for scale in ('1', '1.25', '1.5'):
                child_env = dict(os.environ, QT_QPA_PLATFORM=args.platform, QT_SCALE_FACTOR=scale)
                folder = args.matrix / f'{size}-scale{scale}'
                outcome = subprocess.run([sys.executable, __file__, '--render', str(folder), '--size', size],
                                         env=child_env, capture_output=True, text=True, timeout=60)
                results.append({'size': size, 'scale': scale, 'exit_code': outcome.returncode,
                                'stdout': outcome.stdout, 'stderr': outcome.stderr, 'result': str(folder / 'result.json')})
                print(outcome.stdout, end='', flush=True)
        ok = all(result['exit_code'] == 0 for result in results)
        (args.matrix / 'matrix-result.json').write_text(json.dumps({'ok': ok, 'cases': results}, ensure_ascii=False, indent=2), encoding='utf-8')
        raise SystemExit(0 if ok else 1)
    if '--render' in sys.argv:
        import argparse
        parser = argparse.ArgumentParser()
        parser.add_argument('--render', type=Path, required=True)
        parser.add_argument('--size', default='1366x768')
        args = parser.parse_args()
        raise SystemExit(render(args.render, [int(value) for value in args.size.split('x')]))
    unittest.main()
