"""Ukrainian Qt desktop operations console. Network/process work stays off UI thread."""
from __future__ import annotations

from collections import deque
from copy import deepcopy
import json
import os
from pathlib import Path
import re
import sys

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, Signal, QLockFile, QStandardPaths, QRect, QSize
from PySide6.QtGui import QColor, QDesktopServices, QTextCharFormat
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QLabel, QPushButton,
    QVBoxLayout, QHBoxLayout, QGridLayout, QFrame, QTabWidget, QComboBox,
    QPlainTextEdit, QLineEdit, QCheckBox, QFileDialog, QMessageBox, QProgressBar,
    QScrollArea, QTableWidget, QTableWidgetItem, QHeaderView, QAbstractItemView,
    QLayout, QSizePolicy, QBoxLayout, QSplitter, QDialog, QDialogButtonBox)

from .runtime import ControlRuntime, sanitize
from . import advertising

ROOT = Path(__file__).resolve().parents[2]
UNKNOWN = 'Немає даних'
CHECK_NAMES = {
    'python': 'Python середовище', 'dependencies': 'Залежності Python', 'configuration': 'Налаштування backend',
    'source_compatibility': 'Сумісність коду backend', 'backend_imports': 'Імпорти FastAPI',
    'postgres_service': 'Служба / кластер PostgreSQL', 'database_tcp': 'TCP до бази даних',
    'database_authentication': 'Автентифікація БД', 'database_existence': 'Існування бази даних',
    'port': 'Порт API', 'database_preparation': 'Підготовка БД', 'schema': 'Схема БД',
    'readiness_route': 'Маршрут GET /health/ready', 'readiness': 'Готовність FastAPI',
}
CHECK_STATES = {'ok': 'УСПІШНО', 'error': 'ПОМИЛКА', 'blocked': 'ЗАБЛОКОВАНО',
                'unknown': 'НЕВІДОМО', 'not_applicable': 'НЕ ПОТРІБНО', 'pending': 'НЕ ПЕРЕВІРЕНО'}
SERVICE_STATES = {'READY': 'ГОТОВИЙ', 'RUNNING': 'ПРАЦЮЄ', 'STOPPED': 'ЗУПИНЕНО',
    'STARTING': 'ЗАПУСК', 'CHECKING': 'ПЕРЕВІРКА', 'STOPPING': 'ЗАВЕРШЕННЯ',
    'AWAITING_APPROVAL': 'ПОТРІБНЕ ПОГОДЖЕННЯ', 'ERROR': 'ПОМИЛКА', 'BLOCKED': 'ЗАБЛОКОВАНО',
    'UNKNOWN': 'НЕВІДОМО', 'ONLINE': 'ОНЛАЙН', 'OFFLINE': 'ВИМКНЕНО',
    'EXTERNAL': 'ЗОВНІШНІЙ', 'ATTACHED': 'МОНІТОРИНГ', 'DISABLED': 'АВТОЗАПУСК ВИМКНЕНО'}

STYLE = '''
QWidget { background: #101520; color: #e7ecf6; font-family: 'Segoe UI'; font-size: 13px; }
QMainWindow { background: #101520; }
QLabel { background: transparent; }
QLabel#eyebrow { color: #a6b2c9; font-size: 11px; font-weight: 700; }
QLabel#title { font-size: 23px; font-weight: 700; }
QLabel#ip { font-size: 28px; font-weight: 700; color: #d2c3ff; }
QLabel#status { color: #b7a5ff; font-size: 16px; font-weight: 700; }
QLabel#muted { color: #98a7c1; }
QLabel#value { font-size: 24px; font-weight: 600; }
QFrame#panel { border: 1px solid #2b3549; border-radius: 12px; background: #192131; }
QFrame#hero { border: 1px solid #6556a3; border-radius: 14px; background: #211e38; }
QPushButton { background: #29364e; border: 1px solid #3d4c69; border-radius: 7px; padding: 8px 12px; font-weight: 600; }
QPushButton:hover { background: #354562; border-color: #9684e8; }
QPushButton:disabled { color: #66758e; background: #202838; border-color: #293247; }
QPushButton#primary { background: #9676ed; color: #101020; border-color: #b89bff; }
QPushButton#primary:hover { background: #b69afa; }
QPushButton#primary:disabled { background: #30304a; color: #7e7898; border-color: #3a3550; }
QPushButton#danger { color: #ffb8bf; }
QPushButton#danger:disabled { color: #66758e; }
QTabWidget::pane { border: 0; }
QTabBar::tab { padding: 9px 14px; color: #9cabc2; border-bottom: 2px solid transparent; }
QTabBar::tab:selected { color: #ddceff; border-bottom: 2px solid #ad8bff; }
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit { background: #0d121c; color: #e7ecf6; border: 1px solid #34415a; border-radius: 6px; padding: 8px; selection-background-color: #6553a1; }
QPlainTextEdit, QTextEdit { font-family: 'Cascadia Mono', 'Consolas'; font-size: 12px; }
QComboBox::drop-down { border: 0; width: 26px; }
QProgressBar { background: #222a3d; border: 0; height: 3px; }
QProgressBar::chunk { background: #a38af1; }
QPlainTextEdit#notice { background: transparent; border: 0; padding: 0; font-family: 'Segoe UI'; font-size: 13px; color: #b7c3d8; }
QScrollArea { border: 0; }
QCheckBox { spacing: 8px; }
QToolTip { background: #29364e; color: #ffffff; border: 1px solid #7561b0; }
QTableWidget { background: #101722; gridline-color: #2b3549; border: 1px solid #34415a; }
QHeaderView::section { background: #202b3e; color: #bbc7db; padding: 7px; border: 0; }
'''


class Signals(QObject):
    done = Signal(str, object)
    error = Signal(str, str)


class Work(QRunnable):
    def __init__(self, key, fn):
        super().__init__()
        self.key, self.fn = key, fn
        self.signals = Signals()

    def run(self):
        try:
            self.signals.done.emit(self.key, self.fn())
        except Exception as exc:
            self.signals.error.emit(self.key, sanitize(str(exc), limit=None))


class FlowLayout(QLayout):
    """Native height-for-width layout: controls keep their font and wrap by row."""
    def __init__(self, parent=None, *, spacing=8):
        super().__init__(parent)
        self.items = []
        self.setContentsMargins(0, 0, 0, 0)
        self.setSpacing(spacing)

    def addItem(self, item):
        self.items.append(item)

    def count(self):
        return len(self.items)

    def itemAt(self, index):
        return self.items[index] if 0 <= index < len(self.items) else None

    def takeAt(self, index):
        return self.items.pop(index) if 0 <= index < len(self.items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._arrange(QRect(0, 0, width, 0), test_only=True)

    def setGeometry(self, rectangle):
        super().setGeometry(rectangle)
        self._arrange(rectangle)

    def sizeHint(self):
        return self.minimumSize()

    def minimumSize(self):
        result = QSize()
        for item in self.items:
            if not item.isEmpty():
                result = result.expandedTo(item.minimumSize())
        margins = self.contentsMargins()
        return result + QSize(margins.left() + margins.right(), margins.top() + margins.bottom())

    def _arrange(self, rectangle, test_only=False):
        margins = self.contentsMargins()
        area = rectangle.adjusted(margins.left(), margins.top(), -margins.right(), -margins.bottom())
        x, y, row_height = area.x(), area.y(), 0
        for item in self.items:
            if item.isEmpty():
                continue
            hint = item.sizeHint()
            width = min(hint.width(), area.width())
            if row_height and x + width > area.right() + 1:
                x, y, row_height = area.x(), y + row_height + self.spacing(), 0
            if not test_only:
                item.setGeometry(QRect(x, y, width, hint.height()))
            x += width + self.spacing()
            row_height = max(row_height, hint.height())
        return y + row_height - rectangle.y() + margins.bottom()


class Notice(QPlainTextEdit):
    """Bounded, copyable status text; a long failure cannot resize the window."""
    def __init__(self, text=''):
        super().__init__()
        self.setObjectName('notice')
        self.setReadOnly(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setText(text)

    def setText(self, text):
        text = sanitize(text, limit=None)
        if self.toPlainText() != text:
            self.setPlainText(text)
        self.setToolTip(text)

    def text(self):
        return self.toPlainText()

    def showEvent(self, event):
        super().showEvent(event)
        self.setFixedHeight(self.fontMetrics().lineSpacing() * 2 + 8)


class PostgresApprovalDialog(QDialog):
    """Explicit identity approval whose full paths fit a small work area."""
    def __init__(self, parent, cluster, *, resume_start=False):
        super().__init__(parent)
        self.setWindowTitle('Погодження наявного PostgreSQL')
        self.setMinimumSize(500, 340)
        available = self.screen().availableGeometry()
        self.resize(min(740, max(500, available.width() - 48)),
                    min(520, max(340, available.height() - 64)))
        box = QVBoxLayout(self)
        box.addWidget(wrapped_label('Погодити цей кластер PostgreSQL?', 'title'))
        box.addWidget(wrapped_label('Перевірте каталог, виконуваний файл і порт. Погодження діятиме лише для цієї точної установки.'))
        self.identity_text = QPlainTextEdit()
        self.identity_text.setReadOnly(True)
        self.identity_text.setPlainText(
            f'Каталог: {cluster.get("data_directory")}\n'
            f'pg_ctl: {cluster.get("pg_ctl") or str(Path(cluster.get("home", "")) / "bin/pg_ctl.exe")}\n'
            f'Версія: {cluster.get("binary_version") or cluster.get("major_version")}  ·  порт: {cluster.get("port")}\n'
            f'Системний ID: {cluster.get("system_identifier")}\n'
            f'Запитана БД: {cluster.get("expected_database")}')
        self.identity_text.setMinimumHeight(90)
        box.addWidget(self.identity_text, 1)
        self.policy = wrapped_label(
            'START перевірить БД. Перед потрібним оновленням він збереже повну резервну копію й застосує міграції. '
            'Наявні дані не замінюються. '
            + ('Цей START продовжиться автоматично після погодження.' if resume_start
               else 'Запуск виконується кнопкою «Запустити сервер».'))
        box.addWidget(self.policy)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Yes | QDialogButtonBox.StandardButton.No)
        yes = buttons.button(QDialogButtonBox.StandardButton.Yes)
        yes.setText('Погодити')
        yes.setObjectName('approve_postgres')
        no = buttons.button(QDialogButtonBox.StandardButton.No)
        no.setText('Скасувати')
        no.setObjectName('deny_postgres')
        no.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        # Yes/No have YesRole/NoRole rather than AcceptRole/RejectRole.
        buttons.clicked.connect(lambda button: self.accept() if button is yes else self.reject())
        box.addWidget(buttons)


def label(text='', name=None):
    widget = QLabel(text)
    if name:
        widget.setObjectName(name)
    widget.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


def wrapped_label(text='', name=None):
    widget = label(text, name)
    widget.setWordWrap(True)
    widget.setMinimumWidth(0)
    widget.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
    return widget


def scroll_content(content):
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setWidget(content)
    scroll.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
    scroll.setMinimumSize(0, 0)
    return scroll


class Window(QMainWindow):
    def __init__(self, *, autostart=False):
        super().__init__()
        self.runtime = ControlRuntime(ROOT)
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(3)
        self.pending = set()
        self.workers = {}
        self.latest = {}
        self.last_report = {}
        self.check_rows = {}
        self.history = deque(maxlen=2500)
        self.last_log_id = 0
        self.config = {}
        self.busy = False
        self.closing = False
        self.close_after_workers = False
        self.approval_dialog_open = False
        self.auto_start_pending = autostart
        self.lifecycle_epoch = 0
        self.active_operation = None
        self.stop_pending = False
        self._card_columns = 0
        self.setWindowTitle('ARENA SERVER CONTROL CENTER')
        # Logical pixels already account for Windows/Qt scaling.  Never force
        # a 920 px tall or maximized window on a laptop's smaller work area.
        available = QApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(560, 420)
        self.resize(min(1180, max(560, available.width() - 32)),
                    min(840, max(420, available.height() - 48)))
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(16, 12, 16, 10)
        layout.setSpacing(8)
        self.header = QBoxLayout(QBoxLayout.Direction.LeftToRight)
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title_box.addWidget(label('ARENA  /  OPERATIONS', 'eyebrow'))
        self.title_label = wrapped_label('SERVER CONTROL CENTER', 'title')
        title_box.addWidget(self.title_label)
        self.header.addLayout(title_box, 1)
        self.state_label = wrapped_label('●  ЗАПУСК', 'status')
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.header.addWidget(self.state_label, 1)
        layout.addLayout(self.header)
        self.profile_combo = QComboBox()
        self.profile_combo.addItem('Основний сервер', 'current')
        if (ROOT / 'artifacts/playable-client-sponsorship/demo-runtime/cluster.json').is_file():
            self.profile_combo.addItem('Існуючий ізольований playable-demo · тільки для тестування', 'existing-demo')
        self.profile_combo.currentIndexChanged.connect(self.change_profile)
        self.profile_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.profile_combo)
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.setElideMode(Qt.TextElideMode.ElideNone)
        self.tabs.addTab(self.dashboard(), 'Огляд сервера')
        self.tabs.addTab(self.advertising_tab(), 'Реклама')
        self.tabs.addTab(self.logs_tab(), 'Журнал подій')
        self.tabs.addTab(self.diagnostic_tab(), 'Діагностика')
        layout.addWidget(self.tabs, 1)
        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(4)
        self.progress.hide()
        layout.addWidget(self.progress)
        self.stage_label = wrapped_label('Етап: читання налаштувань', 'muted')
        layout.addWidget(self.stage_label)
        self.revision_label = wrapped_label('Схема БД: ще не перевірено', 'muted')
        layout.addWidget(self.revision_label)
        self.notice = Notice('Читаємо налаштування поточного репозиторію…')
        layout.addWidget(self.notice)
        self.setCentralWidget(host)
        self._reflow()
        self.render_snapshot()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(2000)
        QTimer.singleShot(0, lambda: self.submit('discover', self.runtime.discover))

    def button(self, text, callback, name=None):
        result = QPushButton(text)
        result.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        if name:
            result.setObjectName(name)
        result.clicked.connect(callback)
        return result

    def ui_owned(self):
        """Use the no-I/O lifecycle snapshot for widget gating only.

        Backend ownership checks remain authoritative and may reject an action
        with AccessDenied. Inspecting processes again in a Qt completion/close
        callback could otherwise raise there and hide that actionable failure.
        """
        try:
            state = self.runtime.progress()
            if isinstance(state, dict) and isinstance(state.get('owned'), bool):
                return state['owned']
        except Exception:
            pass
        # An unknown cached owner disables profile changes. A requested close
        # still goes through the normal STOP worker, which validates ownership.
        return bool(self.latest.get('owned', True))

    def dashboard(self):
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 8, 0, 0)
        controls = FlowLayout()
        self.start_button = self.button('Запустити сервер', lambda: self.operation('start', self.runtime.start), 'primary')
        self.stop_button = self.button('Зупинити', self.stop_requested, 'danger')
        self.restart_button = self.button('Перезапустити', lambda: self.operation('restart', self.runtime.restart))
        self.connection_button = self.button('Перевірити з’єднання', self.check_connection)
        self.advertising_button = self.button('Реклама', lambda: self.tabs.setCurrentIndex(1))
        for button in (self.start_button, self.stop_button, self.restart_button,
                       self.connection_button, self.advertising_button):
            controls.addWidget(button)
        outer.addLayout(controls)
        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(0, 4, 8, 0)
        body.setSpacing(10)
        hero = QFrame()
        hero.setObjectName('hero')
        self.hero_grid = QGridLayout(hero)
        self.hero_grid.setContentsMargins(16, 14, 16, 14)
        self.lan_title = wrapped_label('SERVER IP  ·  ЛОКАЛЬНА МЕРЕЖА', 'eyebrow')
        self.ip = wrapped_label(UNKNOWN, 'ip')
        self.http = wrapped_label('HTTP ADDRESS: ' + UNKNOWN)
        self.port = wrapped_label('SERVER PORT: —', 'status')
        self.adapters_combo = QComboBox()
        self.adapters_combo.setMinimumWidth(0)
        self.adapters_combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        self.adapters_combo.currentIndexChanged.connect(self.address_changed)
        self.copy_ip_button = self.button('Копіювати IP', self.copy_ip)
        body.addWidget(hero)
        self.card_grid = QGridLayout()
        self.card_grid.setSpacing(8)
        self.card_widgets = []
        self.cards = {}
        definitions = [('online_players', 'Гравці онлайн'), ('websocket_connections', 'WebSocket-з’єднання'),
            ('matchmaking_players', 'Пошук бою'), ('planning_rooms', 'Кімнати планування'),
            ('running_battles', 'Активні бої'), ('active_workers', 'Бойові workers'),
            ('uptime_seconds', 'Час роботи'), ('postgres', 'PostgreSQL'),
            ('process_cpu_percent', 'CPU процесу'), ('process_ram_mb', 'RAM процесу'),
            ('cpu_percent', 'CPU системи'), ('ram_percent', 'RAM системи')]
        for index, (key, title) in enumerate(definitions):
            card = QFrame()
            card.setObjectName('panel')
            box = QVBoxLayout(card)
            box.setContentsMargins(12, 10, 12, 10)
            box.addWidget(wrapped_label(title, 'muted'))
            value = wrapped_label(UNKNOWN, 'value')
            value.setStyleSheet('font-size: 20px;')
            if key == 'postgres':
                value.setWordWrap(True)
                value.setStyleSheet('font-size: 16px;')
            box.addWidget(value)
            self.cards[key] = value
            self.card_widgets.append(card)
        body.addLayout(self.card_grid)
        self.identity = wrapped_label('Репозиторій: ' + str(ROOT), 'muted')
        body.addWidget(self.identity)
        self.execution_note = wrapped_label('Присутність = унікальні авторизовані гравці з відкритими WebSocket. Недоступні метрики не замінюються нулем.', 'muted')
        body.addWidget(self.execution_note)
        body.addStretch()
        self.dashboard_scroll = scroll_content(content)
        outer.addWidget(self.dashboard_scroll, 1)
        return page

    def advertising_tab(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.addWidget(wrapped_label('Реклама на аренах', 'title'))
        self.ad_status = wrapped_label('Доступність ще не перевірено.', 'status')
        box.addWidget(self.ad_status)
        self.ad_address = wrapped_label('', 'muted')
        box.addWidget(self.ad_address)
        self.ad_details = QPlainTextEdit()
        self.ad_details.setReadOnly(True)
        box.addWidget(self.ad_details, 1)
        actions = FlowLayout()
        self.ad_open = self.button('Відкрити рекламу в браузері', self.open_advertising, 'primary')
        self.ad_open.setEnabled(False)
        actions.addWidget(self.ad_open)
        actions.addWidget(self.button('Перевірити доступність', self.refresh_advertising))
        box.addLayout(actions)
        note = wrapped_label('Увійдіть у вебконсолі обліковим записом адміністратора. Формати й ліміти, попередній перегляд, арена, фізичний щит, розклад і відкликання доступні в ній. Пароль не зберігається у Control Center.', 'muted')
        box.addWidget(note)
        return scroll_content(page)

    def refresh_advertising(self):
        self.submit('advertising', lambda: advertising.inspect(self.runtime))

    def open_advertising(self):
        url = advertising.admin_url(self.config)
        if url and not QDesktopServices.openUrl(QUrl(url)):
            self.notice.setText('Браузер не відкрився. Скопіюйте адресу з вкладки «Реклама».')

    def render_advertising(self, data):
        self.ad_address.setText(data.get('url') or advertising.admin_url(self.config))
        available = data.get('available', False)
        self.ad_open.setEnabled(bool(available and self.ad_address.text()))
        self.ad_status.setText('Реклама доступна · завантаження готове' if data.get('upload_available') else
                               'Керування доступне · завантаження заблоковане' if available else 'Реклама недоступна')
        lines = []
        for cause in data.get('causes', []):
            lines.append(str(cause.get('message', '')) + '\nДія: ' + str(cause.get('action', '')))
        if data.get('formats'):
            lines.append('Формати: ' + ', '.join(data['formats']) +
                         f"\nРозмір: до {data.get('max_upload_bytes', 0) // 1024} КіБ; " +
                         f"до {data.get('max_width')} × {data.get('max_height')} px; пропорції {data.get('aspect_ratio')}.")
        rotation = data.get('rotation', {})
        if rotation:
            lines.append(f"Зміна зображення кожні {rotation.get('interval_ms', 0) // 1000} с часу бою. "
                         'Пауза зупиняє зміну; перемотування обирає зображення для відповідного часу. ' 
                         'На одному щиті всі глядачі бачать однакове зображення.')
        self.ad_details.setPlainText('\n\n'.join(lines) or 'Запустіть API та оновіть перевірку реклами.')

    def logs_tab(self):
        page = QWidget()
        box = QVBoxLayout(page)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Пошук у журналі…')
        self.search.textChanged.connect(self.render_logs)
        # A separate search row keeps typing reachable when actions wrap.
        box.addWidget(self.search)
        tools = FlowLayout()
        self.pause = QCheckBox('Пауза')
        self.pause.toggled.connect(lambda paused: None if paused else self.render_logs())
        tools.addWidget(self.pause)
        self.autoscroll = QCheckBox('Автопрокрутка')
        self.autoscroll.setChecked(True)
        tools.addWidget(self.autoscroll)
        tools.addWidget(self.button('Копіювати', lambda: QApplication.clipboard().setText(self.console.toPlainText())))
        tools.addWidget(self.button('Очистити екран', self.clear_logs))
        tools.addWidget(self.button('Експорт', self.export_logs))
        box.addLayout(tools)
        self.console = QPlainTextEdit()
        self.console.setReadOnly(True)
        self.console.setMinimumHeight(90)
        self.console.setMaximumBlockCount(2500)
        box.addWidget(self.console, 1)
        box.addWidget(self.button('Відкрити папку журналів', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.runtime.log_path).parent)))))
        return scroll_content(page)

    def diagnostic_tab(self):
        page = QWidget()
        box = QVBoxLayout(page)
        box.addWidget(wrapped_label('Стан сервера та мережі', 'title'))
        buttons = FlowLayout()
        buttons.addWidget(self.button('Перевірити передумови', lambda: self.operation('preflight', self.runtime.preflight)))
        buttons.addWidget(self.button('Мережева діагностика', self.check_connection))
        buttons.addWidget(self.button('Оновити LAN', lambda: self.submit('adapters', self.runtime.adapters)))
        box.addLayout(buttons)
        self.check_table = QTableWidget(0, 3)
        self.check_table.setHorizontalHeaderLabels(['Компонент', 'Стан', 'Результат / наступна дія'])
        self.check_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.check_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.check_table.verticalHeader().hide()
        self.check_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        self.check_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        self.check_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.check_table.horizontalHeader().sectionResized.connect(self.resize_check_rows)
        self.check_table.itemSelectionChanged.connect(self.show_check_details)
        self.check_table.setWordWrap(True)
        self.check_table.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.diagnostic_splitter = QSplitter(Qt.Orientation.Vertical)
        self.diagnostic_splitter.addWidget(self.check_table)
        self.check_table.setMinimumHeight(90)
        self.details = QPlainTextEdit()
        self.details.setReadOnly(True)
        self.details.setMinimumHeight(60)
        self.details.setPlaceholderText('Оберіть перевірку, щоб прочитати й скопіювати повний результат.')
        self.diagnostic_splitter.addWidget(self.details)
        self.diagnostic_splitter.setStretchFactor(0, 3)
        self.diagnostic_splitter.setStretchFactor(1, 2)
        self.diagnostic_splitter.setChildrenCollapsible(False)
        box.addWidget(self.diagnostic_splitter, 1)
        actions = FlowLayout()
        self.postgres_approval_button = self.button('Погодити PostgreSQL…', self.inspect_postgres_for_approval)
        self.postgres_approval_button.setToolTip('Спочатку покаже точний каталог, версію, порт і системний ID. Не створює базу та не запускає кластер.')
        actions.addWidget(self.postgres_approval_button)
        actions.addWidget(self.button('Експортувати діагностику', self.export_diagnostics))
        box.addLayout(actions)
        box.addWidget(wrapped_label('Firewall перевіряється лише для діагностики. START готує БД із резервною копією перед потрібним оновленням.', 'muted'))
        self.render_checks()
        return scroll_content(page)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, 'dashboard_scroll'):
            self._reflow()

    def _reflow(self):
        width = self.centralWidget().width() if self.centralWidget() else self.width()
        narrow = width < 820
        self.header.setDirection(QBoxLayout.Direction.TopToBottom if narrow else QBoxLayout.Direction.LeftToRight)
        self.state_label.setAlignment((Qt.AlignmentFlag.AlignLeft if narrow else Qt.AlignmentFlag.AlignRight)
                                      | Qt.AlignmentFlag.AlignVCenter)
        for index in reversed(range(self.hero_grid.count())):
            self.hero_grid.takeAt(index)
        left = (self.lan_title, self.ip, self.http)
        right = (self.port, self.adapters_combo, self.copy_ip_button)
        for row, widget in enumerate(left):
            self.hero_grid.addWidget(widget, row, 0)
        for row, widget in enumerate(right):
            self.hero_grid.addWidget(widget, row + (3 if narrow else 0), 0 if narrow else 1)
        self.hero_grid.setColumnStretch(0, 1)
        self.hero_grid.setColumnStretch(1, 0 if narrow else 1)
        columns = 2 if narrow else 4
        if self._card_columns != columns:
            while self.card_grid.count():
                self.card_grid.takeAt(0)
            for index, widget in enumerate(self.card_widgets):
                self.card_grid.addWidget(widget, index // columns, index % columns)
            for column in range(4):
                self.card_grid.setColumnStretch(column, 1 if column < columns else 0)
            self._card_columns = columns
        if hasattr(self, 'check_table'):
            self.check_table.setColumnWidth(0, 150 if narrow else 210)
            self.check_table.setColumnWidth(1, 118 if narrow else 160)
            self.resize_check_rows()

    def resize_check_rows(self, *_):
        if hasattr(self, 'check_table'):
            self.check_table.resizeRowsToContents()

    def show_check_details(self):
        selected = self.check_table.selectedItems()
        if selected:
            row = selected[0].row()
            item = self.check_table.item(row, 2)
            if item:
                self.details.setPlainText(item.toolTip())

    def stop_requested(self):
        if self.busy and self.active_operation in ('start', 'restart'):
            # Merely signal cancellation.  Never queue stop behind a migration
            # lock or run PostgreSQL/API work on the Qt event thread.
            self.runtime.request_stop()
            self.stop_pending = True
            self.stop_button.setEnabled(False)
            self.notice.setText('Зупинку запитано. Чекаємо безпечної межі поточної операції; API не запускатиметься.')
            return
        if not self.busy:
            self.operation('stop', self.runtime.stop)

    def submit(self, key, fn):
        if self.close_after_workers or key in self.pending:
            return
        worker = Work(key, fn)
        worker.lifecycle_epoch = self.lifecycle_epoch
        worker.signals.done.connect(self.finished)
        worker.signals.error.connect(self.failed)
        self.pending.add(key)
        self.workers[key] = worker
        self.pool.start(worker)

    def operation(self, key, fn):
        if self.busy or self.close_after_workers:
            return
        if key in ('start', 'restart') and callable(getattr(self.runtime, 'start_action', None)):
            # Capture the lifecycle generation before queuing the worker, so
            # STOP between this click and worker entry cannot be lost.
            fn = self.runtime.start_action(restart=key == 'restart')
        self.lifecycle_epoch += 1
        if key in ('start', 'restart'):
            self.auto_start_pending = False
        self.busy = True
        self.active_operation = key
        self.stop_pending = False
        self.progress.show()
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(key in ('start', 'restart'))
        self.restart_button.setEnabled(False)
        self.profile_combo.setEnabled(False)
        if key in ('start', 'restart'):
            self.state_label.setText('●  ЗАПУСК')
        self.notice.setText({'start': 'Готуємо PostgreSQL і БД, за потреби — резервну копію та міграції. Далі запускаємо API…',
            'stop': 'Очікуємо коректне завершення власного сервера…',
            'restart': 'Коректно зупиняємо та запускаємо власний сервер…',
            'preflight': 'Виконуємо перевірки лише для читання…',
            'postgres_inspect': 'Перевіряємо конкретний наявний кластер без запуску…',
            'postgres_approve': 'Зберігаємо погодження конкретного кластера. База не змінюється…',
            'postgres_approve_start': 'Зберігаємо погодження. Далі PostgreSQL, підготовка БД і FastAPI…'}.get(key, 'Виконуємо перевірку…'))
        self.submit(key, fn)

    def finished(self, key, data):
        self.pending.discard(key)
        worker = self.workers.pop(key, None)
        if self.close_after_workers:
            if not self.pending:
                QTimer.singleShot(0, self.close)
            return
        if key == 'discover':
            if getattr(worker, 'lifecycle_epoch', self.lifecycle_epoch) != self.lifecycle_epoch:
                # Initial read-only discovery may finish after an operator has
                # queued START. Its old settings/notice are not that attempt.
                return
            self.config = data.get('config', data)
            self.port.setText('SERVER PORT: ' + str(self.config.get('port', UNKNOWN)))
            self.render_identity()
            self.submit('adapters', self.runtime.adapters)
            self.refresh_advertising()
            self.notice.setText('Налаштування прочитано. Автоматично готуємо БД і запускаємо сервер…' if self.auto_start_pending
                                else 'Готово. Натисніть «Запустити сервер».')
            if self.auto_start_pending:
                QTimer.singleShot(0, self.begin_auto_start)
        elif key == 'adapters':
            previous = self.adapters_combo.currentData()
            previous_ip = previous.get('address') if previous else None
            self.adapters_combo.blockSignals(True)
            self.adapters_combo.clear()
            selected = 0
            for i, adapter in enumerate(data):
                recommended = '  · рекомендовано' if adapter.get('recommended') else ''
                disabled = '  · відключено' if not adapter.get('is_up', True) else ''
                self.adapters_combo.addItem(f'{adapter["name"]}  ·  {adapter["address"]}{recommended}{disabled}', adapter)
                if adapter['address'] == previous_ip or not previous_ip and adapter.get('recommended'):
                    selected = i
            self.adapters_combo.setCurrentIndex(selected)
            self.adapters_combo.blockSignals(False)
            self.address_changed()
        elif key == 'snapshot':
            # A snapshot requested before START must not overwrite its phase or
            # the exact configuration shown in the approval dialog.
            if (not self.busy and getattr(worker, 'lifecycle_epoch', self.lifecycle_epoch) == self.lifecycle_epoch
                    and data.get('config', {}).get('profile', 'current') == self.runtime.profile):
                self.latest = data
                self.accept_checks(data)
                self.render_snapshot()
        elif key in ('start', 'restart') and data.get('status') == 'AWAITING_POSTGRES_APPROVAL':
            self.accept_diagnostics(data)
            report = data.get('preflight') or {}
            if report.get('config'):
                self.config = dict(report['config'])
                self.latest['config'] = deepcopy(self.config)
            self.details.setPlainText(self.pretty(data))
            self.busy = False
            self.progress.hide()
            self.refresh_progress()
            self.confirm_postgres_approval(data.get('postgres_diagnostics') or {}, resume_start=True)
            return
        elif key == 'advertising':
            if getattr(worker, 'lifecycle_epoch', self.lifecycle_epoch) == self.lifecycle_epoch:
                self.render_advertising(data)
        elif key == 'postgres_inspect':
            self.last_report = {'postgres_diagnostics': data, 'config': dict(self.config)}
            self.details.setPlainText(self.pretty(data))
            self.busy = False
            self.progress.hide()
            self.profile_combo.setEnabled(not self.ui_owned())
            self.render_snapshot()
            self.confirm_postgres_approval(data)
        elif key == 'postgres_approve':
            self.details.setPlainText(self.pretty(data))
            self.notice.setText('Погодження збережено для конкретного кластера. Тепер можна натиснути «Запустити сервер».')
        elif key == 'postgres_approve_start':
            self.details.setPlainText(self.pretty(data))
            if not data.get('approved'):
                self.failed(key, 'Погодження кластера не збережено. FastAPI не запускався.')
                return
            self.busy = False
            self.operation('start', self.runtime.start)
            return
        else:
            self.details.setPlainText(self.pretty(data))
            self.accept_diagnostics(data)
            if key in ('preflight', 'diagnostics'):
                self.tabs.setCurrentIndex(3)
            cancelled = (data.get('status') == 'CANCELLED' or
                         (data.get('preparation_state') or {}).get('status') == 'CANCELLED')
            self.notice.setText('Запуск зупинено на безпечній межі. API не запускався.' if cancelled else
                                'Операцію завершено. Деталі — на вкладці «Діагностика».' if data.get('ok', True) else
                                'Перевірка виявила проблему. Відкрийте вкладку «Діагностика».')
            if not cancelled and not data.get('ok', True) and data.get('error'):
                # The bounded notice scrolls; retain the complete, selectable
                # cause and the complete diagnostic JSON instead of truncation.
                self.notice.setText(sanitize(data['error'], limit=None))
            if not cancelled and not data.get('ok', True):
                self.tabs.setCurrentIndex(3)
        if key in ('start', 'stop', 'restart', 'preflight', 'diagnostics', 'postgres_approve'):
            self.busy = False
            self.active_operation = None
            self.progress.hide()
            self.refresh_progress()
            self.profile_combo.setEnabled(not self.ui_owned())
            if key in ('start', 'stop', 'restart'):
                self.refresh_advertising()
            if self.closing and key == 'stop':
                if data.get('ok', True):
                    self.close()
                else:
                    self.closing = False
        if key != 'snapshot':
            self.tick()

    def failed(self, key, error):
        self.pending.discard(key)
        worker = self.workers.pop(key, None)
        if self.close_after_workers:
            if not self.pending:
                QTimer.singleShot(0, self.close)
            return
        if key == 'discover' and getattr(worker, 'lifecycle_epoch', self.lifecycle_epoch) != self.lifecycle_epoch:
            return
        if key != 'snapshot':
            # The worker already supplies the complete actionable cause. Do
            # not prepend a second error label to a backend diagnostic.
            self.notice.setText(sanitize(error, limit=None))
            self.details.setPlainText(sanitize(error, limit=None))
        if key in ('start', 'stop', 'restart', 'preflight', 'diagnostics', 'postgres_inspect', 'postgres_approve', 'postgres_approve_start'):
            self.busy = False
            self.active_operation = None
            self.closing = False
            self.progress.hide()
            self.tabs.setCurrentIndex(3)
            self.render_snapshot()
            self.profile_combo.setEnabled(not self.ui_owned())
        if key == 'discover':
            report = getattr(self.runtime, '_last_preflight', None)
            if report:
                self.accept_diagnostics({'preflight': report, 'snapshot': self.runtime.progress(),
                                         'error': self.runtime.error})
                self.details.setPlainText(self.pretty(self.last_report))
            self.refresh_progress()
            # Missing backend imports can be repaired by the single START
            # controller; a read-only discovery failure must not hide it.
            self.start_button.setEnabled(True)
            self.tabs.setCurrentIndex(3)
            self.tick()
            if self.auto_start_pending:
                # The lifecycle controller owns dependency repair even when
                # its first read-only settings import could not yet succeed.
                QTimer.singleShot(0, self.begin_auto_start)

    def begin_auto_start(self):
        if not self.auto_start_pending or self.close_after_workers or self.closing:
            return
        # Consume before submitting: discovery refreshes and timer ticks cannot
        # start a second pipeline or retry a failed start without operator input.
        self.auto_start_pending = False
        if self.busy or self.runtime.profile != 'current':
            return
        self.operation('start', self.runtime.start)

    @staticmethod
    def pretty(data):
        # A log line is bounded by sanitize(), but a structured file inventory
        # must retain every entry. Redact values/secret keys before serializing
        # instead of truncating the complete JSON at the log line limit.
        def safe(value):
            if isinstance(value, dict):
                return {key: '[REDACTED]' if re.search(
                    r'(?i)(password|passwd|secret|token|api[_-]?key|authorization|cookie|private[_ -]?input|execution[_ -]?input|worker[_ -]?input)', str(key))
                    else safe(item) for key, item in value.items()}
            if isinstance(value, (tuple, list)):
                return [safe(item) for item in value]
            return sanitize(value, limit=None) if isinstance(value, str) else value
        return json.dumps(safe(data), ensure_ascii=False, indent=2, default=lambda value: sanitize(str(value), limit=None))

    def accept_diagnostics(self, data):
        self.last_report = data
        report = data.get('preflight') or data
        if not report.get('checks') and isinstance(data.get('snapshot'), dict):
            report = data['snapshot']
        self.accept_checks(report)

    def accept_checks(self, data):
        if not isinstance(data, dict) or 'checks' not in data:
            return
        rows = data.get('checks')
        if not isinstance(rows, list):
            return
        # A supplied list is the current attempt's complete public evidence.
        # Retaining unmentioned rows would preserve stale errors/unknowns.
        observed = {row['name']: deepcopy(row) for row in rows if isinstance(row, dict) and row.get('name')}
        if observed != self.check_rows:
            self.check_rows = observed
            self.render_checks()

    @staticmethod
    def check_summary(name, detail):
        if not isinstance(detail, dict):
            return str(detail)
        if name == 'backend_imports' and detail.get('ok'):
            return (f"{detail.get('entrypoint', 'FastAPI')} · FastAPI {detail.get('fastapi', UNKNOWN)}"
                    f" · Starlette {detail.get('starlette', UNKNOWN)}")
        if name == 'python':
            return f'Python {detail.get("version", UNKNOWN)} · {detail.get("executable", UNKNOWN)}'
        if name == 'dependencies':
            checks = detail.get('checks', [])
            def passed(check):
                return check.get('status') == 'ok' or check.get('status') is None and check.get('ok') is True
            failures = [check for check in checks if not passed(check)]
            if failures:
                return '; '.join(f'{check.get("module")}: {check.get("status") or check.get("error") or ("помилка" if check.get("ok") is False else "не перевірено")}' for check in failures)
            return f'Імпортовано {len(checks)} модулів у вибраному Python.' if checks else str(detail.get('status', UNKNOWN))
        if name == 'source_compatibility':
            checks = detail.get('checks') if isinstance(detail.get('checks'), list) else []
            failures = [check for check in checks if isinstance(check, dict)
                        and not (check.get('ok') is True or check.get('status') == 'ok')]
            missing = detail.get('missing') if isinstance(detail.get('missing'), list) else []
            def counted(value):
                ending = 'перевірка' if value % 10 == 1 and value % 100 != 11 else 'перевірки' if value % 10 in (2, 3, 4) and value % 100 not in (12, 13, 14) else 'перевірок'
                return f'{value} {ending}'
            if detail.get('ok') is True and not missing and not failures:
                return f'Сумісність підтверджено · {counted(len(checks))}.'
            count = len(failures) or len(missing) or 1
            return f'Не пройдено: {counted(count)}. Повний перелік файлів — у деталях.'
        if name == 'postgres_service':
            cluster = detail.get('configured_cluster') or {}
            status = {'missing': 'Кластер не знайдено', 'stopped': 'Зупинено',
                      'running': 'Працює', 'external': 'Зовнішній сервер'}.get(detail.get('status'), UNKNOWN)
            return f'{status} · {cluster.get("data_directory", UNKNOWN)} · порт {cluster.get("port", UNKNOWN)}'
        if name == 'database_tcp':
            attempts = '; '.join(f'{item.get("address")}: {"доступно" if item.get("ok") else item.get("error", "недоступно")}'
                                 for item in detail.get('addresses', []))
            return f'{detail.get("host", UNKNOWN)}:{detail.get("port", UNKNOWN)} · {attempts}'
        if name == 'readiness':
            if detail.get('status_code') is not None:
                return ControlRuntime.readiness_failure(detail)
            return str(detail.get('error') or detail.get('status') or 'Очікуємо готовність API.')
        return json.dumps(detail, ensure_ascii=False, default=str)

    def render_checks(self):
        if not hasattr(self, 'check_table'):
            return
        ordered = list(CHECK_NAMES) + [key for key in self.check_rows if key not in CHECK_NAMES]
        self.check_table.setRowCount(len(ordered))
        for index, name in enumerate(ordered):
            row = self.check_rows.get(name, {})
            state = row.get('status') or ('ok' if row.get('ok') is True else 'error' if row.get('ok') is False else 'pending')
            raw_detail = row.get('detail', 'Стан з’явиться після запуску або оновлення підключення.')
            detail = self.check_summary(name, raw_detail)
            tooltip = sanitize(raw_detail, limit=None) if isinstance(raw_detail, str) else self.pretty(raw_detail)
            if row.get('action'):
                detail += '\n' + str(row['action'])
                tooltip += '\n' + sanitize(row['action'], limit=None)
            color = QColor('#7fe0ba' if state == 'ok' else '#ffadb7' if state == 'error' else '#e5c183' if state == 'blocked' else '#aab7cd')
            for column, value in enumerate((CHECK_NAMES.get(name, name), CHECK_STATES.get(state, state), sanitize(detail))):
                item = QTableWidgetItem(value)
                item.setToolTip(tooltip if column == 2 else value)
                if column == 1:
                    item.setForeground(color)
                self.check_table.setItem(index, column, item)
        self.resize_check_rows()

    def inspect_postgres_for_approval(self):
        if self.busy or not self.config:
            return
        if self.runtime.profile != 'current':
            self.notice.setText('Погодження кластера доступне лише для основного сервера. Тестовий профіль не підміняє основну БД.')
            return
        from .postgres import diagnose
        config = dict(self.config)
        self.operation('postgres_inspect', lambda: diagnose(ROOT, config))

    def confirm_postgres_approval(self, diagnostics, *, resume_start=False):
        if self.approval_dialog_open:
            return
        cluster = diagnostics.get('configured_cluster') or {}
        if not cluster.get('eligible'):
            self.notice.setText('Кластер не погоджено: ' + str(cluster.get('reason') or diagnostics.get('action') or 'Немає підтвердженого наявного кластера.'))
            self.tabs.setCurrentIndex(3)
            self.profile_combo.setEnabled(not self.ui_owned())
            self.render_snapshot()
            return
        config = deepcopy(self.config)
        identity = deepcopy(cluster.get('approval_identity'))
        self.approval_dialog_open = True
        self.busy = True
        self.profile_combo.setEnabled(False)
        self.render_snapshot()
        try:
            dialog = PostgresApprovalDialog(self, cluster, resume_start=resume_start)
            try:
                approved = dialog.exec() == QDialog.DialogCode.Accepted
            finally:
                dialog.deleteLater()
        finally:
            self.approval_dialog_open = False
            self.busy = False
        if not approved:
            if resume_start:
                self.runtime.cancel_start()
            self.progress.hide()
            self.profile_combo.setEnabled(not self.ui_owned())
            self.refresh_progress()
            self.notice.setText('Запуск скасовано. PostgreSQL і FastAPI не запускалися.')
            return
        from .postgres import approve_existing
        key = 'postgres_approve_start' if resume_start else 'postgres_approve'
        self.operation(key, lambda: approve_existing(ROOT, config, self.runtime.directory, expected_identity=identity))

    def export_diagnostics(self):
        if not self.last_report:
            self.notice.setText('Спочатку виконайте перевірку передумов.')
            return
        filename, _ = QFileDialog.getSaveFileName(self, 'Зберегти діагностику без секретів',
            str(ROOT / 'artifacts/server-control-center/startup-diagnostics.json'), 'JSON (*.json)')
        if filename:
            Path(filename).write_text(self.pretty(self.last_report), encoding='utf-8')
            self.notice.setText('Діагностику без секретів збережено: ' + filename)

    def tick(self):
        if self.close_after_workers:
            return
        if self.busy:
            self.refresh_progress()
        elif self.config:
            self.submit('snapshot', self.runtime.snapshot)
        entries = self.runtime.logs(after_id=self.last_log_id)
        if entries:
            self.last_log_id = entries[-1]['id']
            self.history.extend(entries)
            if not self.pause.isChecked():
                self.render_logs()

    def refresh_progress(self):
        current = self.runtime.progress()
        self.latest.update(current)
        self.accept_checks(current)
        self.render_snapshot()

    def address_changed(self):
        adapter = self.adapters_combo.currentData()
        address = adapter.get('address') if adapter else None
        self.ip.setText(address or UNKNOWN)
        endpoint = f'http://{address}:{self.config.get("port")}' if address and self.config.get('port') else ''
        self.http.setText('HTTP ADDRESS: ' + (endpoint or UNKNOWN))
        self.ad_address.setText(advertising.admin_url(self.config))

    def change_profile(self):
        if self.busy or self.ui_owned():
            return
        if self.pending:
            QTimer.singleShot(250, self.change_profile)
            return
        profile = self.profile_combo.currentData()
        self.lifecycle_epoch += 1
        self.config = {}
        self.latest = {}
        self.runtime.set_profile(profile)
        self.submit('discover', self.runtime.discover)

    def render_snapshot(self):
        if self.latest.get('config'):
            self.config = dict(self.latest['config'])
            self.port.setText('SERVER PORT: ' + str(self.config.get('port', UNKNOWN)))
            self.address_changed()
        if self.config:
            self.render_identity()
        state = self.latest.get('status', 'OFFLINE')
        api = self.latest.get('fastapi_state') or {'status': state}
        api_status = api.get('status', 'UNKNOWN')
        preparation = self.latest.get('preparation_state') or {}
        preparation_status = str(preparation.get('status') or '').upper() if isinstance(preparation, dict) else ''
        if self.busy and self.active_operation in ('start', 'restart'):
            heading = 'Сервер · ' + ('ОЧІКУЄМО ЗУПИНКИ' if self.stop_pending else 'ПІДГОТОВКА')
        elif preparation_status in ('ERROR', 'FAILED', 'BLOCKED'):
            heading = 'Сервер · ПОМИЛКА ПІДГОТОВКИ'
        elif state == 'ERROR':
            heading = 'Сервер · ПОМИЛКА'
        else:
            heading = 'FastAPI · ' + SERVICE_STATES.get(api_status, api_status)
        self.state_label.setText(heading)
        self.state_label.setToolTip(sanitize(api.get('reason') or api.get('detail') or ''))
        self.state_label.setStyleSheet('color: ' + ('#7fe0ba' if api_status in ('READY', 'ONLINE') and not self.busy
                                      else '#ffb4b9' if state == 'ERROR' or api_status == 'ERROR' or preparation_status in ('ERROR', 'FAILED', 'BLOCKED') else '#b7a5ff'))
        owned = self.latest.get('owned', False)
        self.start_button.setEnabled(not self.busy and not owned and state != 'ONLINE')
        stopping_start = self.busy and self.active_operation in ('start', 'restart')
        stop_requested = self.stop_pending or self.latest.get('stop_requested', False)
        self.stop_button.setEnabled((stopping_start and not stop_requested) or (not self.busy and owned))
        self.restart_button.setEnabled(not self.busy and owned)
        self.render_preparation()
        metrics = self.latest.get('metrics') or {}
        system = self.latest.get('system') or {}
        for key, target in self.cards.items():
            value = metrics.get(key, system.get(key))
            if key == 'postgres':
                phase = self.latest.get('postgres_state')
                pg = self.latest.get('postgres')
                if phase:
                    value = SERVICE_STATES.get(phase.get('status'), phase.get('status', UNKNOWN))
                    target.setToolTip(sanitize(phase.get('reason') or phase.get('detail') or ''))
                elif isinstance(pg, dict):
                    value = 'ДОСТУПНИЙ' if pg.get('ok') is True else 'НЕДОСТУПНИЙ' if pg.get('ok') is False else None
                elif isinstance(pg, bool):
                    value = 'ДОСТУПНИЙ' if pg else 'НЕДОСТУПНИЙ'
            elif value is not None and key.endswith('percent'):
                value = f'{float(value):.1f} %'
            elif value is not None and key.endswith('_mb'):
                value = f'{float(value):.1f} MB'
            elif value is not None and key == 'uptime_seconds':
                seconds = int(value)
                value = f'{seconds//3600:02d}:{seconds//60%60:02d}:{seconds%60:02d}'
            target.setText(UNKNOWN if value is None else str(value))
        def count(key):
            return UNKNOWN if metrics.get(key) is None else str(metrics[key])
        self.execution_note.setText('Унікальні гравці з WebSocket ≠ зареєстровані акаунти: ' + count('registered_accounts') + '\n'
            + 'Задачі: у черзі ' + count('queued_jobs') + '  ·  виконуються ' + count('running_jobs')
            + '  ·  завершені ' + count('completed_jobs') + '  ·  технічні скасування ' + count('technical_cancellations'))

    def render_identity(self):
        filename = self.config.get('config_file')
        if self.runtime.profile == 'current':
            current = self.profile_combo.findData('current')
            caption = 'Основний сервер' + (' · ' + str(filename) if filename else '')
            if self.profile_combo.itemText(current) != caption:
                self.profile_combo.setItemText(current, caption)
            self.profile_combo.setToolTip(str(filename or 'Конфігурацію визначає вибраний backend.'))
        lines = [f'Backend: {self.config.get("backend_root", UNKNOWN)}',
                 f'Python: {self.config.get("python", UNKNOWN)}']
        if filename:
            lines.append('Налаштування: ' + str(filename))
        if self.latest.get('pid'):
            lines.append(f'PID {self.latest["pid"]} · ' + ('Власний процес' if self.latest.get('owned') else 'Лише читання · чужим процесом не керуємо'))
        text = '\n'.join(lines)
        if self.identity.text() != text:
            self.identity.setText(text)

    def render_preparation(self):
        preparation = self.latest.get('preparation_state') or {}
        if not isinstance(preparation, dict):
            preparation = {}
        stages = {
            'dependencies': 'перевірка середовища', 'dependency_repair': 'відновлення залежностей',
            'configuration': 'читання налаштувань backend', 'backend_imports': 'імпорт FastAPI',
            'postgres': 'PostgreSQL', 'postgres_recovery': 'відновлення PostgreSQL',
            'database': 'підключення до БД', 'sql': 'автентифікація БД',
            'migration_lock': 'очікування блокування БД', 'schema': 'перевірка схеми',
            'quiescence': 'зупинка запису', 'cleanup': 'завершення підготовки',
            'reconciliation': 'звірка попередніх боїв і ставок',
            'backup': 'резервна копія БД', 'migration': 'оновлення схеми',
            'migrations': 'оновлення схеми', 'verification': 'перевірка оновлення',
            'schema_verify': 'перевірка оновлення', 'prepared': 'БД підготовлена',
            'database_plan': 'перевірка плану оновлення',
            'api': 'запуск API', 'readiness': 'очікування готовності API',
            'ready': 'готово', 'cancelled': 'зупинено до запуску API',
            'failed': 'помилка підготовки', 'idle': 'очікування START',
        }
        stage = str(preparation.get('stage') or self.latest.get('stage') or
                    ('readiness' if self.busy else 'ready' if self.latest.get('status') == 'ONLINE' else 'idle'))
        preparation_status = str(preparation.get('status') or '').upper()
        api_status = (self.latest.get('fastapi_state') or {}).get('status')
        if self.latest.get('status') == 'ONLINE':
            stage = 'ready'
        elif preparation_status == 'CANCELLED':
            stage = 'cancelled'
        elif api_status == 'STARTING' and preparation_status == 'COMPLETE':
            stage = 'readiness'
        stage_name = stages.get(stage.casefold(), stage)
        if preparation_status in ('ERROR', 'FAILED', 'BLOCKED') and 'помилка' not in stage_name.casefold():
            stage_name += ' · ПОМИЛКА'
        results = []
        backup = preparation.get('backup_path') or self.latest.get('backup_path')
        if backup:
            results.append('копію збережено')
        migrated = preparation.get('migrated_revisions') or []
        if migrated:
            results.append(f'оновлено ревізій: {len(migrated)}')
        summary = preparation.get('reconciliation') or {}
        if migrated and any(summary.values()):
            results.append(f"без спорядження: скасовано боїв {summary.get('cancelled',0)}, "
                           f"рейдів {summary.get('raids',0)} · ставок: повернено {summary.get('refunds',0)}, "
                           f"розраховано {summary.get('settled',0)}")
        self.stage_label.setText('Етап: ' + stage_name + (' · ' + ' · '.join(results) if results else ''))
        message = sanitize(preparation.get('message') or '', limit=None)
        self.stage_label.setToolTip(message)
        current = preparation.get('current_revision') or preparation.get('revision_after') or self.latest.get('current_revision')
        required = preparation.get('required_revision') or self.latest.get('required_revision')
        revision = 'Схема БД: ' + (str(current) if current else 'ще не перевірено')
        if required:
            revision += '  →  ' + str(required)
        self.revision_label.setText(revision)
        details = revision + ('\nРезервна копія: ' + str(backup) if backup else '')
        if message:
            details += '\n' + message
        self.revision_label.setToolTip(sanitize(details, limit=None))
        # Full paths/revisions remain selectable in diagnostics. Do not replace
        # an operator's selected row or scroll position on every polling tick.
        signature = (revision, str(backup or ''), message, stage, preparation.get('code'),
                     preparation.get('revision'), preparation.get('progress_percent'), tuple(migrated))
        if signature != getattr(self, '_preparation_signature', None):
            self._preparation_signature = signature
            if preparation and self.busy:
                self.details.setPlainText(sanitize(details, limit=None) + '\n\n' + self.pretty(preparation))
        percent = preparation.get('progress_percent')
        if self.busy:
            if isinstance(percent, (int, float)):
                self.progress.setRange(0, 100)
                self.progress.setValue(max(0, min(100, int(percent))))
            else:
                self.progress.setRange(0, 0)
            self.progress.show()
        else:
            self.progress.hide()

    def check_connection(self):
        self.operation('diagnostics', self.runtime.diagnostics)

    def copy_ip(self):
        adapter = self.adapters_combo.currentData()
        if adapter:
            QApplication.clipboard().setText(adapter['address'])
            self.notice.setText('LAN IP скопійовано.')

    def render_logs(self):
        if self.pause.isChecked():
            return
        scroll = self.console.verticalScrollBar().value()
        self.console.clear()
        needle = self.search.text().casefold()
        cursor = self.console.textCursor()
        for entry in self.history:
            message = f'{entry.get("time", "")}  {entry.get("level", "INFO")}  {sanitize(entry.get("message", ""))}'
            if needle and needle not in message.casefold():
                continue
            fmt = QTextCharFormat()
            level = entry.get('level', 'INFO')
            fmt.setForeground(QColor('#ff9ca8' if level in ('ERROR', 'CRITICAL') else '#ecc584' if level in ('WARNING', 'WARN') else '#c0cce0'))
            cursor.insertText(message + '\n', fmt)
        self.console.verticalScrollBar().setValue(self.console.verticalScrollBar().maximum() if self.autoscroll.isChecked() else scroll)

    def clear_logs(self):
        self.history.clear()
        self.console.clear()

    def export_logs(self):
        filename, _ = QFileDialog.getSaveFileName(self, 'Експорт очищеного журналу', str(ROOT / 'artifacts/server-control-center/export.log'), 'Log (*.log)')
        if filename:
            Path(filename).write_text('\n'.join(sanitize(f'{e.get("time")} {e.get("level")} {e.get("message")}') for e in self.history), encoding='utf-8')
            self.notice.setText('Очищений журнал збережено: ' + filename)

    def closeEvent(self, event):
        if self.busy:
            event.ignore()
            self.notice.setText('Зачекайте завершення поточної операції.')
            return
        if self.ui_owned() and not self.closing:
            event.ignore()
            self.closing = True
            self.operation('stop', self.runtime.stop)
            return
        self.timer.stop()
        if self.pending:
            # Read-only workers can still be emitting their Qt result. Keep
            # their signal owners alive until all queued work has finished.
            self.close_after_workers = True
            self.notice.setText('Завершуємо фонові перевірки перед закриттям…')
            event.ignore()
            return
        event.accept()


def main():
    import argparse
    parser = argparse.ArgumentParser(description='Arena: один запуск PostgreSQL → підготовка БД → FastAPI')
    parser.add_argument('--diagnostics-only', action='store_true', help='Відкрити GUI без автоматичного START')
    args = parser.parse_args()
    app = QApplication(sys.argv)
    app.setApplicationName('Arena Server Control Center')
    app.setOrganizationName('Arena')
    import hashlib
    root_key = hashlib.sha256(str(ROOT).casefold().encode()).hexdigest()[:16]
    location = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.TempLocation)
    try:
        if not location or not Path(location).is_absolute():
            raise OSError('Системний каталог TEMP не заданий абсолютним шляхом.')
        lock_dir = Path(location)
        lock_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        QMessageBox.critical(None, 'Arena — помилка TEMP',
            'Не вдалося підготувати тимчасовий каталог для блокування консолі.\n'
            + sanitize(exc) + '\nПеревірте TEMP/TMP, наявність диска та права запису користувача, потім повторіть запуск.')
        return 12
    lock = QLockFile(str(lock_dir / f'arena-control-{root_key}.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        if lock.error() == QLockFile.LockError.LockFailedError:
            QMessageBox.information(None, 'Arena', 'Центр керування для цієї установки вже відкритий. Перейдіть до його вікна.')
            return 0
        reason = ('Немає права запису в TEMP.' if lock.error() == QLockFile.LockError.PermissionError
                  else 'Не вдалося створити файл блокування у TEMP.')
        QMessageBox.critical(None, 'Arena — помилка блокування',
            reason + '\n' + str(lock_dir) + '\nПеревірте TEMP/TMP та права запису користувача, потім повторіть запуск.')
        return 12
    app.setStyleSheet(STYLE)
    window = Window(autostart=not args.diagnostics_only)
    window.show()
    result = app.exec()
    lock.unlock()
    return result


if __name__ == '__main__':
    sys.exit(main())
