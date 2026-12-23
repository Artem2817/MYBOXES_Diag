"""Human-facing two-board bench application. No automatic flashing."""
import argparse
from collections import deque
import json
import math
from pathlib import Path
import sys
import tempfile
import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen, QFont, QFontDatabase
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow,
    QPlainTextEdit, QDoubleSpinBox, QPushButton, QMenu, QScrollArea, QSplitter, QTabWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget, QHeaderView, QProgressBar)

from . import VERSION
from .board_view import BoardView
from .heater import HeaterControl
from .can_trace import detail_text
from .catalog import PENDING_MODELS, PROFILES, RUN_PROFILES, TESTER_LABEL
from .diagnosis import error_catalog, explain, handoff_block, recorded_actual, recovery_text
from .labels import MINI12_I2C4_SCL, RCIN_LABEL, can_label, direction_label, i2c_label, locator, service_ports, uart_label
from .readiness import TESTER_VERSION, DUT_VERSION, tester_problem, dut_problem, start_problem
from .session import ADC_STATUS, Cycle, LABELS, Session, adc_state, result_label
from .transport import Transport, ports

STYLE = '''
QMainWindow,QWidget{background:#101923;color:#e5edf4;font:14px "Segoe UI";}
QLabel#brand{font-size:27px;font-weight:700;color:#ffffff}
QLabel#muted{color:#9badbe} QLabel#reading{font-size:22px;font-weight:600;color:#65dfc4}
QFrame#card{background:#1a2835;border:1px solid #2b3c4c;border-radius:9px}
QFrame#card QLabel{background:transparent}
QPushButton{background:#263a4b;border:1px solid #3a5268;border-radius:6px;padding:9px 15px}
QPushButton:hover{background:#35536c} QPushButton:disabled{color:#65798a;background:#1c2934}
QPushButton#primary{background:#16886e;color:white;border:0;font-weight:600}
QPushButton#stop{background:#713d42;border:0}
QPushButton#primary:disabled,QPushButton#stop:disabled{background:#1c2934;color:#65798a;border:1px solid #293d4f}
QComboBox{background:#1c2b39;border:1px solid #3a5268;border-radius:5px;padding:7px}
QTableWidget{background:#15222e;alternate-background-color:#192a38;gridline-color:#293e50;border:0;selection-background-color:#294d66}
QHeaderView::section{background:#223446;border:0;border-right:1px solid #31495d;padding:9px;color:#c5d5e2}
QTabWidget::pane{border:1px solid #2b3c4c} QTabBar::tab{background:#1a2936;padding:11px 20px}
QTabBar::tab:selected{background:#2b455a;color:#65dfc4}
QPlainTextEdit{background:#15222e;border:1px solid #2b3c4c;padding:7px}
QProgressBar{background:#223446;border:0;border-radius:4px;height:8px;color:transparent}
QProgressBar::chunk{background:#35b999;border-radius:4px}
'''


def setup_font(application):
    # Offscreen Qt on Windows does not enumerate installed fonts automatically.
    candidates = [Path('C:/Windows/Fonts/segoeui.ttf'),
                  Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')]
    for candidate in candidates:
        if candidate.exists():
            ident = QFontDatabase.addApplicationFont(str(candidate))
            families = QFontDatabase.applicationFontFamilies(ident)
            if families:
                application.setFont(QFont(families[0], 10))
                return


PLOT_GROUPS = {
    'temperature': ('Температура, °C', ('IMU0', 'Барометр 0', 'IMU1', 'Барометр 1')),
    'duty': ('Команда PA15, % скважности', ('Команда ключа',)),
    'pressure': ('Давление барометра, Па', ('Барометр 0', 'Барометр 1')),
    'accel': ('Ускорение IMU, м/с²', ('X', 'Y', 'Z')),
    'gyro': ('Угловая скорость IMU, °/с', ('X', 'Y', 'Z')),
}


def finite_between(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


class Plot(QWidget):
    def __init__(self):
        super().__init__()
        self.points = {}
        self.setMinimumHeight(170)
        self.group = 'temperature'
        self.window_s = 60

    def add(self, group, label, value):
        samples = self.points.setdefault((group, label), deque(maxlen=2000))
        if value is not None or not samples or samples[-1][1] is not None:
            samples.append((time.monotonic(), value))

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#15222e'))
        painter.setPen(QColor('#a7bbc9'))
        caption, labels = PLOT_GROUPS[self.group]
        painter.drawText(14, 21, caption)
        end = time.monotonic()
        traces = {label: [(t, v) for t, v in self.points.get((self.group, label), ()) if end - t <= self.window_s]
                  for label in labels}
        values = [v for trace in traces.values() for _, v in trace if v is not None]
        if not values:
            painter.drawText(14, 60, 'Нет свежих данных')
            return
        lo, hi = min(values), max(values)
        margin = max(0.1, (hi-lo)*.1)
        lo, hi = (0, 100) if self.group == 'duty' else (lo-margin, hi+margin)
        painter.drawText(12, 62, f'{hi:.1f}')
        painter.drawText(12, self.height()-29, f'{lo:.1f}')
        painter.drawText(76, self.height()-9, f'−{self.window_s} с')
        painter.drawText(self.width()-62, self.height()-9, 'Сейчас')
        legend_x = 14
        for label, color in zip(traces, ('#65dfc4', '#ffb86b', '#a8bbff', '#ed95d9')):
            painter.setPen(QPen(QColor(color), 2))
            painter.drawText(legend_x, 42, label)
            legend_x += painter.fontMetrics().horizontalAdvance(label) + 22
            last = None
            for t, value in traces[label]:
                if value is None:
                    last = None
                    continue
                x = int(76 + (t-end+self.window_s)/self.window_s*(self.width()-93))
                y = int(self.height()-28-(value-lo)/(hi-lo)*(self.height()-88))
                if last and t-last[0] <= 1:
                    painter.drawLine(last[1], last[2], x, y)
                else:
                    painter.drawPoint(x, y)
                last = (t, x, y)


class Window(QMainWindow):
    def __init__(self, args):
        super().__init__()
        self.args = args
        self.transport = Transport()
        self.session = Session()
        self.cycle = Cycle(self.session, self.send, self.refresh_results)
        self.last_ping = self.last_discover = 0
        self.connected_at = 0
        self.last_ui = 0
        self.run_in_progress = False
        self.heater = HeaterControl(lambda:self.session, lambda *a,**k:self.send(*a,**k),
                                    lambda:self.cycle.stop(), lambda:self.cycle.busy or self.cycle.restore_pending or bool(self.cycle.stop_problem))
        self.pending_setup = None
        self.focused_test = None
        self.last_report = None
        self.last_sensor_counts = {}
        self.link_error = ''
        self.dut_notice = ''
        self.tester_uptime = None
        self.last_identity = None
        self.errors = self.load_errors()
        self.setWindowTitle(f'MYBOX DIAG {VERSION} · {TESTER_LABEL}')
        self.resize(1240, 850)
        self.setMinimumSize(1000, 680)
        self.build_ui()
        self.refresh_ports()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(25)

    def load_errors(self):
        return error_catalog()

    def build_ui(self):
        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(22, 18, 22, 18)
        layout.setSpacing(13)
        top = QHBoxLayout()
        brand = QLabel('MYBOX DIAG')
        brand.setObjectName('brand')
        top.addWidget(brand)
        subtitle = QLabel(TESTER_LABEL)
        subtitle.setObjectName('muted')
        top.addWidget(subtitle)
        top.addStretch()
        self.connection_group = QFrame()
        self.connection_group.setObjectName('card')
        connection_tools = QHBoxLayout(self.connection_group)
        connection_tools.setContentsMargins(10, 6, 10, 6)
        connection_tools.addWidget(QLabel('Подключение'))
        self.port_box = QComboBox()
        self.port_box.setMinimumWidth(235)
        self.port_box.setEditable(True)
        self.port_box.lineEdit().setPlaceholderText('COM-порт тестера')
        self.port_box.setPlaceholderText('Выберите COM-порт тестера')
        connection_tools.addWidget(self.port_box)
        self.refresh_button = QPushButton('Обновить')
        self.refresh_button.clicked.connect(self.refresh_ports)
        connection_tools.addWidget(self.refresh_button)
        self.connect_button = QPushButton('Подключить')
        self.connect_button.clicked.connect(self.toggle)
        connection_tools.addWidget(self.connect_button)
        top.addWidget(self.connection_group)
        layout.addLayout(top)
        self.connection_label = QLabel('Тестер не подключён. Выберите его USB COM-порт.')
        self.connection_label.setWordWrap(True)
        layout.addWidget(self.connection_label)
        self.run_controls = QFrame()
        self.run_controls.setObjectName('card')
        tools = QHBoxLayout(self.run_controls)
        tools.setContentsMargins(12, 8, 12, 8)
        self.profile_box = QComboBox()
        for key in RUN_PROFILES:
            self.profile_box.addItem(PROFILES[key], key)
        for name in PENDING_MODELS:
            self.profile_box.addItem(name)
            item = self.profile_box.model().item(self.profile_box.count() - 1)
            item.setEnabled(False)
            item.setToolTip('Ожидается отдельный подтверждённый профиль.')
        self.profile_box.currentIndexChanged.connect(self.profile_changed)
        self.mode_box = QComboBox()
        self.mode_box.addItem('Полный прогон', 'full')
        self.mode_box.addItem('Выбранная проверка', 'selected')
        self.mode_box.currentIndexChanged.connect(self.mode_changed)
        tools.addWidget(QLabel('Объём:'))
        tools.addWidget(self.mode_box)
        self.start_button = QPushButton('Начать проверку')
        self.start_button.setObjectName('primary')
        self.start_button.clicked.connect(self.start)
        tools.addWidget(self.start_button)
        self.stop_button = QPushButton('Стоп')
        self.stop_button.setObjectName('stop')
        self.stop_button.clicked.connect(self.stop_all)
        tools.addWidget(self.stop_button)
        tools.addStretch()
        self.repeat_button = QPushButton('Повторить выбранную проверку')
        self.repeat_button.clicked.connect(self.repeat)
        self.reset_button = QPushButton('Сбросить результаты')
        self.reset_button.clicked.connect(self.reset_results)
        layout.addWidget(self.run_controls)
        ready_row = QHBoxLayout()
        self.readiness_label = QLabel()
        self.readiness_label.setWordWrap(True)
        ready_row.addWidget(self.readiness_label, 1)
        self.setup_button = QPushButton('Что подключено')
        self.setup_button.setToolTip('Изменить условия следующих запусков; текущий прогон продолжится с прежними условиями.')
        self.setup_button.clicked.connect(self.edit_setup)
        layout.addLayout(ready_row)
        self.run_label = QLabel('Подключите тестер на Mini 1.2 по USB и подайте питание проверяемой плате.')
        self.run_label.setWordWrap(True)
        layout.addWidget(self.run_label)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        tests_page = QWidget()
        tests_layout = QVBoxLayout(tests_page)
        section_row = QHBoxLayout()
        self.optional_button = QPushButton('Необязательные проверки')
        self.optional_button.setCheckable(True)
        self.optional_button.setToolTip('Открыть проверки для отдельного запуска')
        self.optional_button.clicked.connect(self.toggle_optional_checks)
        self.optional_button.toggled.connect(self.update_optional_label)
        section_row.addWidget(self.optional_button)
        section_row.addStretch()
        section_row.addWidget(self.reset_button)
        tests_layout.addLayout(section_row)
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel('Показать:'))
        self.result_filter = QComboBox()
        for title, key in [('Все проверки', 'all'), ('Ошибки и нет условий', 'problems'), ('Нужны действия', 'actions')]:
            self.result_filter.addItem(title, key)
        self.result_filter.currentIndexChanged.connect(self.apply_filter)
        filter_row.addWidget(self.result_filter)
        filter_row.addStretch()
        self.reports_button = QPushButton('Отчёты')
        self.reports_menu = QMenu(self.reports_button)
        self.save_report_action = self.reports_menu.addAction('Сохранить текущий отчёт', self.save_report)
        self.save_report_action.setShortcut('Ctrl+S')
        self.open_report_button = self.reports_menu.addAction('Открыть последний отчёт', self.open_report)
        self.open_report_button.setEnabled(False)
        self.archive_action = self.reports_menu.addAction('Открыть из архива…', self.open_archive)
        self.reports_button.setMenu(self.reports_menu)
        self.reports_button.setToolTip('Сохранить текущий отчёт, открыть последний или выбрать отчёт из архива.')
        filter_row.addWidget(self.reports_button)
        tests_layout.addLayout(filter_row)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(['Проверка', 'Статус', 'Код', 'Результат'])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setWordWrap(False)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 190)
        self.table.setColumnWidth(2, 65)
        self.table.itemSelectionChanged.connect(self.select_test)
        self.table.itemSelectionChanged.connect(self.update_readiness)
        split.addWidget(self.table)
        self.detail = QPlainTextEdit()
        self.detail_result_key = None
        self.detail.setReadOnly(True)
        self.detail.setPlainText('Выберите проверку, чтобы увидеть результат, код ошибки и измерения.')
        self.detail.setMinimumWidth(260)
        detail_page = QWidget()
        detail_layout = QVBoxLayout(detail_page)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.addWidget(self.detail, 1)
        self.fdcan_details = QCheckBox('Аппаратная трасса FDCAN')
        self.fdcan_details.setVisible(False)
        self.fdcan_details.clicked.connect(self.select_test)
        detail_layout.addWidget(self.fdcan_details)
        detail_layout.addWidget(self.repeat_button)
        self.board_button = QPushButton('Показать на схеме')
        self.board_button.setEnabled(False)
        self.board_button.setToolTip('Сначала выберите проверку с известным местом на схеме.')
        self.board_button.clicked.connect(self.open_check_on_board)
        detail_layout.addWidget(self.board_button)
        split.addWidget(detail_page)
        split.setSizes([880, 360])
        tests_layout.addWidget(split, 1)
        self.action_panel = QFrame()
        self.action_panel.setObjectName('card')
        action = QVBoxLayout(self.action_panel)
        self.action_text = QLabel()
        self.action_text.setWordWrap(True)
        self.action_text.setTextFormat(Qt.TextFormat.PlainText)
        action.addWidget(self.action_text)
        buttons = QHBoxLayout()
        self.continue_button = QPushButton('Продолжить')
        self.continue_button.clicked.connect(lambda: self.cycle.continue_step())
        size_policy = self.continue_button.sizePolicy()
        size_policy.setRetainSizeWhenHidden(True)
        self.continue_button.setSizePolicy(size_policy)
        buttons.addWidget(self.continue_button)
        self.restore_button = QPushButton('Подключил обратно — продолжить')
        restore_policy = self.restore_button.sizePolicy()
        restore_policy.setRetainSizeWhenHidden(True)
        self.restore_button.setSizePolicy(restore_policy)
        self.restore_button.clicked.connect(self.restore_current_cable)
        buttons.addWidget(self.restore_button)
        self.pass_button = QPushButton('Исправно')
        self.pass_button.clicked.connect(lambda: self.cycle.manual('pass'))
        buttons.addWidget(self.pass_button)
        self.fail_button = QPushButton('Неисправно')
        self.fail_button.clicked.connect(lambda: self.cycle.manual('fail'))
        buttons.addWidget(self.fail_button)
        self.skip_button = QPushButton('Пропустить')
        self.skip_button.clicked.connect(lambda: self.cycle.skip())
        buttons.addWidget(self.skip_button)
        buttons.addStretch()
        action.addLayout(buttons)
        # Operator instructions must remain visible on every tab, including live sensors.
        layout.addWidget(self.action_panel)
        self.tabs.addTab(tests_page, 'Проверки')
        self.board_view = BoardView()
        self.board_view.setObjectName('boardView')
        self.board_view.test_selected.connect(self.select_board_test)
        self.board_view.run_requested.connect(self.run_board_test)
        self.tabs.addTab(self.board_view, 'Схема')
        data_page = QWidget()
        data_layout = QVBoxLayout(data_page)
        adc_row = QHBoxLayout()
        self.adc_labels = {}
        self.adc_raw_labels = {}
        for key, title in [('voltage', 'ADC напряжения'), ('current', 'ADC тока'), ('pressure', 'ADC давления'), ('rssi', 'ADC RSSI')]:
            card = QFrame()
            card.setObjectName('card')
            card.setMinimumHeight(88)
            box = QVBoxLayout(card)
            box.addWidget(QLabel(title))
            value = QLabel('— В')
            value.setObjectName('reading')
            box.addWidget(value)
            raw = QLabel('Вход ADC: —')
            raw.setObjectName('muted')
            box.addWidget(raw)
            adc_row.addWidget(card)
            self.adc_labels[key] = value
            self.adc_raw_labels[key] = raw
        data_layout.addLayout(adc_row)
        heater_row = QHBoxLayout()
        heater_row.addWidget(QLabel('Цель подогрева, °C'))
        self.heat_target = QDoubleSpinBox()
        self.heat_target.setRange(40,60); self.heat_target.setDecimals(1); self.heat_target.setSingleStep(.5)
        self.heat_target.setValue(40)
        heater_row.addWidget(self.heat_target)
        self.heat_apply = QPushButton('Включить / Применить цель')
        self.heat_apply.clicked.connect(self.apply_heater)
        heater_row.addWidget(self.heat_apply)
        self.heat_off = QPushButton('Выключить подогрев')
        self.heat_off.clicked.connect(lambda: self.heater.off())
        heater_row.addWidget(self.heat_off)
        data_layout.addLayout(heater_row)
        self.heat_status = QLabel(self.heater.message)
        self.heat_status.setWordWrap(True)
        data_layout.addWidget(self.heat_status)
        self.sensor_table = QTableWidget(0, 3)
        self.sensor_table.setHorizontalHeaderLabels(['Узел', 'Измерения', 'Обновление'])
        self.sensor_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.sensor_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sensor_table.verticalHeader().hide()
        data_layout.addWidget(self.sensor_table, 1)
        self.plot = Plot()
        self.duty_plot = Plot()
        self.duty_plot.group = 'duty'
        plot_options = QHBoxLayout()
        chart = QComboBox()
        for key in ('temperature', 'pressure', 'accel', 'gyro'):
            chart.addItem(PLOT_GROUPS[key][0], key)
        chart.currentIndexChanged.connect(lambda _: self.set_chart(chart.currentData(), self.plot.window_s))
        plot_options.addWidget(chart)
        span = QComboBox()
        for seconds in (15, 60, 180):
            span.addItem(f'{seconds} с', seconds)
        span.setCurrentIndex(1)
        span.currentIndexChanged.connect(lambda _: self.set_chart(self.plot.group, span.currentData()))
        plot_options.addWidget(span)
        plot_options.addStretch()
        data_layout.addLayout(plot_options)
        charts = QHBoxLayout()
        charts.addWidget(self.plot, 1)
        charts.addWidget(self.duty_plot, 1)
        data_layout.addLayout(charts)
        data_page.setMinimumHeight(570)
        sensor_scroll = QScrollArea()
        sensor_scroll.setWidgetResizable(True)
        sensor_scroll.setWidget(data_page)
        self.tabs.addTab(sensor_scroll, 'Датчики и ADC')
        self.instructions = QPlainTextEdit()
        self.instructions.setReadOnly(True)
        self.preparation_page = QWidget()
        preparation = QVBoxLayout(self.preparation_page)
        preparation_tools = QHBoxLayout()
        preparation_tools.addWidget(QLabel('Проверяемая плата:'))
        preparation_tools.addWidget(self.profile_box)
        preparation_tools.addWidget(self.setup_button)
        preparation_tools.addStretch()
        preparation.addLayout(preparation_tools)
        preparation.addWidget(self.instructions, 1)
        self.tabs.addTab(self.preparation_page, 'Подготовка')
        self.tabs.setCurrentWidget(self.preparation_page)
        self.journal = QPlainTextEdit()
        self.journal.setReadOnly(True)
        self.journal.setMaximumBlockCount(2000)
        self.tabs.addTab(self.journal, 'Журнал')
        self.footer = QLabel()
        self.footer.setWordWrap(True)
        self.footer.setObjectName('muted')
        layout.addWidget(self.footer)
        QWidget.setTabOrder(self.port_box, self.refresh_button)
        QWidget.setTabOrder(self.refresh_button, self.connect_button)
        QWidget.setTabOrder(self.connect_button, self.mode_box)
        QWidget.setTabOrder(self.mode_box, self.start_button)
        QWidget.setTabOrder(self.start_button, self.stop_button)
        QWidget.setTabOrder(self.stop_button, self.tabs)
        self.refresh_results()

    def selected_id(self):
        row = self.table.currentRow()
        return self.session.tests[row].id if 0 <= row < len(self.session.tests) and not self.table.isRowHidden(row) else None

    def set_chart(self, group, window_s):
        self.plot.group = group
        for chart in (self.plot, self.duty_plot):
            chart.window_s = window_s
            chart.update()

    def clear_charts(self):
        self.plot.points.clear()
        self.duty_plot.points.clear()

    def update_board(self):
        self.board_view.update_state(self.session, self.cycle.cable['other'] if self.cycle.cable and self.cycle.cable['phase'] != 'test' else self.cycle.current or '', self.selected_id() or '')
        if self.cycle.cable and self.cycle.cable['phase'] != 'test':
            self.board_view.active_label.setText(self.cycle.cable_prompt)
        self.board_view.update_launch(self.launch_problem, self.cycle.busy)

    def run_board_test(self, test_id):
        if not self.cycle.busy and not self.launch_problem(test_id):
            self.begin_selected(test_id)

    def restore_current_cable(self):
        token = self.restore_button.property('cable_token')
        valid = self.cycle.restore_pending and token == self.cycle.cable['token']
        self.cycle.restore_cable(token)
        if valid and not self.cycle.busy:
            self.save_report()

    def open_check_on_board(self, checked=False):
        # QPushButton.clicked(bool) is not a table row index.
        selected = self.selected_id()
        if selected:
            self.update_board()
            if self.board_view.show_test_location(selected):
                self.tabs.setCurrentWidget(self.board_view)

    def select_board_test(self, test_id):
        if test_id in self.session.by_id:
            self.optional_button.setChecked(self.session.by_id[test_id].optional)
            self.apply_filter()
            row = list(self.session.by_id).index(test_id)
            self.table.setRowHidden(row, False)
            self.table.selectRow(row)
            self.table.scrollToItem(self.table.item(row, 0))

    def update_optional_label(self, visible):
        self.optional_button.setText('К основным проверкам' if visible else 'Необязательные проверки')
        self.optional_button.setToolTip('Вернуться к основному списку' if visible else 'Открыть проверки для отдельного запуска')

    def toggle_optional_checks(self, visible):
        self.table.setCurrentCell(-1, -1)
        self.result_filter.setCurrentIndex(0)
        if visible:
            self.mode_box.setCurrentIndex(self.mode_box.findData('selected'))
        self.refresh_results()

    def mode_changed(self):
        if hasattr(self, 'tabs') and self.mode_box.currentData() == 'selected':
            self.tabs.setCurrentIndex(0)
        self.update_readiness()

    def apply_heater(self):
        if not self.heat_target.hasAcceptableInput():
            self.heater.message = 'Введите числовую цель 40–60 °C.'
        else:
            self.heater.apply(self.heat_target.value())
        self.refresh_readings()
        self.update_readiness()

    def stop_all(self):
        if self.heater.busy:
            self.heater.off()
        else:
            self.cycle.stop()

    def reset_problem(self):
        if self.cycle.restore_pending:
            return 'Сначала верните снятый кабель и подтвердите возврат.'
        if self.cycle.busy or self.heater.busy:
            return 'Сначала остановите проверку или нагрев и дождитесь подтверждения STOP.'
        if self.cycle.stop_id or self.cycle.stop_problem:
            return 'Сначала дождитесь подтверждения STOP и готовности плат.'
        return ''

    def reset_results(self):
        problem = self.reset_problem()
        if problem:
            self.footer.setText(problem)
            return
        previous = self.session.session_id
        if not self.save_report():
            return  # Keep all results if the previous report could not be saved.
        setup = dict(self.pending_setup if self.pending_setup is not None else self.session.setup)
        self.session.configure(self.session.profile, keep_dut=True)
        self.session.source_version = VERSION
        self.session.setup = setup
        self.session.log('results_reset', previous_session_id=previous)
        self.pending_setup = None
        self.run_in_progress = False
        self.focused_test = None
        self.optional_button.setChecked(False)
        self.result_filter.setCurrentIndex(self.result_filter.findData('all'))
        self.mode_box.setCurrentIndex(self.mode_box.findData('full'))
        self.clear_charts()
        self.last_sensor_counts.clear()
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.journal.clear()
        self.log('Результаты сброшены. Предыдущий отчёт сохранён: ' + str(self.last_report))
        self.refresh_results()
        self.refresh_readings()
        self.clear_charts()
        self.last_sensor_counts.clear()
        self.detail_result_key = None
        self.fdcan_details.setChecked(False)
        self.fdcan_details.hide()
        self.detail.setPlainText('Выберите проверку, чтобы увидеть результат, код ошибки и измерения.')

    def launch_problem(self, test_id=None):
        if self.cycle.restore_pending:
            return 'Верните временно снятый кабель и нажмите «Подключил обратно — продолжить».'
        if self.heater.busy:
            return 'Выполняется ручной нагрев; сначала нажмите «Выключить подогрев» и дождитесь STOP.'
        if self.cycle.stop_problem:
            return self.cycle.stop_problem
        if test_id in self.session.by_id and not self.session.by_id[test_id].applicable:
            return self.session.by_id[test_id].prompt
        if test_id and (test_id not in self.session.by_id or self.session.by_id[test_id].method == 'unavailable'):
            return 'Этот режим пока недоступен. Выберите другую проверку.'
        return start_problem(self.session, test_id)

    def update_readiness(self):
        if not hasattr(self, 'readiness_label') or not hasattr(self, 'table'):
            return
        self.heat_off.setEnabled(bool(self.session.tester) or self.heater.busy)
        reset_problem = self.reset_problem()
        self.reset_button.setEnabled(not reset_problem)
        self.reset_button.setToolTip(reset_problem or 'Сохранить текущий отчёт и очистить результаты и графики, сохранив подключение и подготовку.')
        selected = self.selected_id()
        individual = self.mode_box.currentData() == 'selected'
        problem = self.launch_problem(selected if individual else None)
        busy_reason = ('Выполняется проверка: ' + self.session.by_id[self.cycle.current].title + '. Дождитесь завершения или нажмите «Стоп».') if self.cycle.busy and not self.cycle.restore_pending else ''
        if self.cycle.cable and self.cycle.cable['phase'] == 'disconnect':
            busy_reason = 'Ожидается отключение второго кабеля. Нажмите «Отключил — проверить» или «Стоп».'
        problem = busy_reason or problem
        if individual and not selected and not problem:
            problem = 'Выберите строку на вкладке «Проверки».'
        text = (
            'Не готово: ' + (self.dut_notice if not self.session.dut and self.session.tester and self.dut_notice else problem)
            if problem else 'Готово: ' + (self.session.by_id[selected].title if individual else PROFILES[self.session.profile] + ', полный прогон') + '. Можно запускать.')
        self.readiness_label.setText(text)
        self.start_button.setEnabled(not self.cycle.busy and not problem)
        self.start_button.setToolTip(problem or 'Запустить выбранный объём проверки')
        retry_problem = busy_reason or self.launch_problem(selected) or ('' if selected else 'Выберите строку проверки.')
        self.repeat_button.setEnabled(not self.cycle.busy and not retry_problem)
        self.repeat_button.setToolTip(retry_problem or explain(self.session.by_id[selected], self.session.results[selected], self.session.profile)['retry'])
        self.mode_box.setEnabled(not self.cycle.busy)

    def refresh_ports(self):
        current = self.port_box.currentData() or self.port_box.currentText().split(' · ')[0]
        self.port_box.clear()
        automatic = -1
        for device, description in ports():
            self.port_box.addItem(f'{device} · {description}', device)
            if 'MYBOX-TESTER' in description.upper():
                automatic = self.port_box.count()-1
        index = self.port_box.findData(current)
        self.port_box.setCurrentIndex(index if index >= 0 else automatic)
        if current and index < 0:
            self.port_box.setCurrentIndex(-1)
            self.port_box.setEditText(current.strip())

    def profile_changed(self):
        profile = self.profile_box.currentData()
        if self.cycle.busy or self.cycle.restore_pending or self.heater.busy or profile not in RUN_PROFILES:
            return
        self.pending_setup = None
        self.session.dut = None
        self.session.configure(profile)
        self.setWindowTitle(f'MYBOX DIAG {VERSION} · {TESTER_LABEL} · {PROFILES[profile]}')
        self.cycle = Cycle(self.session, self.send, self.refresh_results)
        self.clear_charts()
        self.last_sensor_counts.clear()
        self.last_discover = 0
        self.dut_notice = ''
        self.last_identity = None
        self.refresh_results()

    def send(self, op, **fields):
        try:
            return self.transport.send(op, **fields)
        except (OSError, ValueError, ConnectionError) as error:
            self.log(str(error))
            if self.transport.port:
                self.link_error = str(error)
            return -1

    def log(self, text):
        self.journal.appendPlainText(time.strftime('%H:%M:%S') + '  ' + str(text))

    def toggle(self):
        if self.transport.port:
            self.disconnect()
            return
        device = self.port_box.currentData() or self.port_box.currentText().split(' · ')[0].strip()
        if not device:
            self.connection_label.setText('Нет COM-порта. Подключите USB тестера и нажмите «Обновить».')
            return
        try:
            self.transport.open(device)
        except (OSError, ValueError) as error:
            self.connection_label.setText('Не удалось открыть порт: ' + str(error))
            return
        self.connected_at = time.monotonic()
        self.link_error = self.dut_notice = ''
        self.tester_uptime = None
        self.last_ping = self.last_discover = 0
        self.connect_button.setText('Отключить')
        self.connection_label.setText('Ожидание ответа тестера на Mini 1.2…')
        self.send('info')

    def disconnect(self, reason='Тестер отключён', *, code=0):
        if self.cycle.busy:
            self.cycle.stop(reason, code=code, stage='pc_usb' if code in (1010,1011) else '')
        if self.transport.port:
            self.send('stop')
        self.transport.close()
        self.heater.disconnected()
        self.session.tester = self.session.dut = None
        self.session.telemetry.clear()
        self.clear_charts()
        self.plot.update()
        self.last_sensor_counts.clear()
        self.link_error = ''
        self.tester_uptime = None
        self.connect_button.setText('Подключить')
        self.connection_label.setText(reason)
        self.refresh_results()
        self.refresh_readings()

    def on_frame(self, frame):
        body = frame.body
        if self.session.tester and self.tester_uptime is not None and ((frame.uptime_ms-self.tester_uptime) & 0xffffffff) > 0x80000000:
            self.disconnect('Тестер перезапустился. Подключитесь заново и повторите проверку.', code=1011)
            return
        self.tester_uptime = frame.uptime_ms
        if frame.kind == 2 and body.get('role') == 'tester':
            if body.get('protocol') != 3 or body.get('profile') != 'v2_tester' or not isinstance(body.get('uid'), str) or not body['uid']:
                self.disconnect('Тестеру на Mini 1.2 нужна диагностическая прошивка MBX3.', code=1007)
                return
            if self.session.tester and body['uid'] != self.session.tester['uid']:
                self.disconnect('Подключён другой тестер. Подключитесь заново.', code=1011)
                return
            self.session.tester = dict(body)
            if tester_problem(body) and self.cycle.busy:
                self.cycle.stop(tester_problem(body), code=1007, stage='identity')
            self.log('Подключён тестер на Mini 1.2 ' + str(body.get('uid', '')))
        if body.get('event') == 'dut_info':
            info = body.get('info', {})
            if not isinstance(info, dict):
                self.log('Некорректная идентификация проверяемой платы')
                return
            if body.get('control_uart') in (1, 5):
                info = {**info, 'control_uart': body['control_uart']}
            old_uid = (self.session.dut or {}).get('uid')
            if old_uid and old_uid != info.get('uid'):
                self.clear_charts()
                self.last_sensor_counts.clear()
            if old_uid and old_uid != info.get('uid') and self.cycle.busy:
                self.cycle.stop('Проверяемая плата заменена', code=1008, stage='identity')
            try:
                self.session.set_dut(info)
                self.dut_notice = ''
                problem = dut_problem(info, self.session.profile)
                if problem and self.cycle.busy:
                    self.cycle.stop(problem, code=1007, stage='identity')
            except ValueError as error:
                if self.cycle.busy:
                    self.cycle.stop(str(error), code=1001, stage='identity')
                self.session.dut = None
                self.session.telemetry.clear()
                self.dut_notice = dut_problem(info, self.session.profile) or str(error)
                self.log(self.dut_notice)
        if (body.get('event') == 'dut_link' and body.get('connected') is False) or (body.get('event') == 'link' and body.get('dut_connected') is False and self.session.dut):
            code = body.get('code') if type(body.get('code')) is int and body['code'] in (1004,1005,1008) else 1005
            reason = self.errors.get(code, {}).get('message_ru', 'Потеря связи с проверяемой платой')
            if self.cycle.busy:
                self.cycle.stop(reason, code=code, stage='control_link')
            self.session.dut = None
            self.session.telemetry.clear()
            self.dut_notice = f'Код {code}: {reason}. Проверьте питание, общий GND и TX↔RX ({service_ports(self.session.profile)}).'
            self.clear_charts()
            self.last_sensor_counts.clear()
        if frame.kind == 4 and body.get('source') == 'dut' and body.get('dut_uid') == (self.session.dut or {}).get('uid'):
            self.session.sensor(body)
        self.heater.handle(frame)
        try:
            self.cycle.handle(frame)
        except (ValueError, TypeError) as error:
            self.log('Некорректный результат: ' + str(error))
        if body.get('event') == 'result':
            self.log(f"{body.get('test')}: {body.get('state')}, код {body.get('code', 0)} — {body.get('detail', '')}")
        if body.get('event') in ('dut_link', 'control_handoff', 'dut_ready'):
            self.session.log(body['event'], **{key: value for key, value in body.items() if key != 'event'})
        if body.get('role') == 'tester' or body.get('event') in ('dut_info', 'dut_link', 'heater_ready', 'result', 'error'):
            self.refresh_results()

    def poll(self):
        now = time.monotonic()
        if self.transport.port:
            if self.link_error:
                self.disconnect('Ошибка передачи: ' + self.link_error, code=1010)
                return
            try:
                for frame in self.transport.poll():
                    self.on_frame(frame)
                    if not self.transport.port:
                        return
            except (OSError, ValueError) as error:
                self.disconnect('Связь прервана: ' + str(error), code=1010)
                return
            if now - self.last_ping >= .3:
                self.send('ping')
                self.last_ping = now
            if self.session.tester and not self.cycle.busy and now-self.last_discover > 2:
                self.send('discover', profile=self.session.profile)
                self.last_discover = now
            if not self.session.tester and now-self.connected_at > 3:
                self.disconnect('На этом COM-порту нет ответа от тестера на Mini 1.2. Сверьте порт и прошивку MBX3.')
                return
            if now-self.transport.last_rx > 3:
                self.disconnect('Нет ответа тестера. Проверьте COM-порт и новый HEX тестера MBX3.', code=1010)
                return
        self.cycle.tick()
        self.heater.tick()
        if now-self.last_ui >= .2:
            self.last_ui = now
            self.refresh_results()
            self.refresh_readings()

    def start(self):
        if self.cycle.busy:
            return
        selected = self.selected_id() if self.mode_box.currentData() == 'selected' else None
        if (self.mode_box.currentData() == 'selected' and not selected) or self.launch_problem(selected):
            self.update_readiness()
            return
        if selected:
            self.begin_selected(selected)
            return
        setup = self.ask_setup()
        if setup is None or self.launch_problem():
            return
        self.session.configure(self.session.profile, keep_dut=True)
        self.session.setup = setup
        self.pending_setup = None
        self.session.log('operator_setup', **setup)
        self.clear_charts()
        self.last_sensor_counts.clear()
        self.focused_test = None
        self.optional_button.setChecked(False)
        self.result_filter.setCurrentIndex(0)
        self.run_in_progress = True
        self.cycle.start()

    def edit_setup(self):
        setup = self.ask_setup(start_run=False)
        if setup is None:
            return
        before = self.pending_setup if self.pending_setup is not None else self.session.setup
        if setup == before:
            return
        self.session.log('setup_changed', before=dict(before), after=dict(setup),
                         applies_to='next_run', active_setup=dict(self.session.setup), busy=self.cycle.busy)
        if self.cycle.busy:
            self.pending_setup = dict(setup)
        else:
            self.session.setup = dict(setup)
            self.pending_setup = None
        self.log('Условия подключения сохранены для следующих запусков. Текущие результаты не изменены.')
        self.update_readiness()

    def ask_setup(self, *, start_run=True):
        dialog = QDialog(self)
        dialog.setWindowTitle('Что подключено к стенду')
        layout = QVBoxLayout(dialog)
        prompt = QLabel('Отметьте то, что подключено сейчас.' if start_run else
                        'Сохранить выбор для следующих запусков. Текущий прогон продолжится с прежними условиями; '
                        'уже записанные результаты не изменятся.' if self.cycle.busy else
                        'Сохранить выбор для следующих запусков. Проверки не запускаются, прежние результаты сохраняются.')
        prompt.setWordWrap(True)
        layout.addWidget(prompt)
        entries = [('sd', 'microSD вставлена в проверяемую плату'),
                   ('pwm', 'Гребёнки PWM соединены косой'),
                   ('rcin', 'Кабель RCIN подключён')]
        boxes = {}
        current = self.pending_setup if self.pending_setup is not None else self.session.setup
        for key, title in entries:
            box = QCheckBox(title)
            box.setObjectName('setup_' + key)
            box.setChecked(current.get(key) is True)
            boxes[key] = box
            layout.addWidget(box)
        actions = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        actions.button(QDialogButtonBox.StandardButton.Ok).setText('Начать прогон' if start_run else 'Сохранить')
        actions.button(QDialogButtonBox.StandardButton.Cancel).setText('Отмена')
        actions.accepted.connect(dialog.accept)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        return {key: box.isChecked() for key, box in boxes.items()} if dialog.exec() == QDialog.DialogCode.Accepted else None

    def repeat(self):
        selected = self.selected_id()
        if selected and not self.cycle.busy and not self.launch_problem(selected):
            self.begin_selected(selected)

    def begin_selected(self, selected):
        if self.pending_setup is not None:
            self.session.setup = self.pending_setup
            self.pending_setup = None
            self.session.log('operator_setup', **self.session.setup)
        self.run_in_progress = True
        self.focused_test = None
        self.cycle.start([selected])

    def select_test(self):
        row = self.table.currentRow()
        if hasattr(self, 'board_view'):
            self.update_board()
        selected = self.selected_id()
        located = bool(selected and self.board_view.has_test_location(selected))
        self.board_button.setEnabled(located)
        self.board_button.setToolTip('Показать место выбранной проверки.' if located else
                                    'Место этой проверки на схеме не подтверждено.' if selected else
                                    'Сначала выберите проверку с известным местом на схеме.')
        if row < 0 or row >= len(self.session.tests):
            return
        test = self.session.tests[row]
        result = self.session.results[test.id]
        key = (self.session.session_id, test.id)
        observations = result.evidence.get('fdcan')
        if key != self.detail_result_key:
            self.fdcan_details.setChecked(False)
        self.fdcan_details.setVisible(bool(isinstance(observations,dict) and any(observations.values())))
        text = f'{result_label(result)}\n\n' + recovery_text(test, result, self.session.profile)
        if result.code:
            text += f'\n\nКод {result.code}'
        if result.expected is not None:
            text += '\n\nОжидалось: ' + str(result.expected)
        actual = recorded_actual(test, result)
        if actual:
            text += '\nПолучено: ' + actual
        if result.origin:
            text += '\nИсточник: ' + {'tester':'тестер','dut':'проверяемая плата','pc':'программа ПК',
                                       'operator':'оператор','catalog':'перечень проверок',
                                       'operator_required':'ожидание оператора'}.get(result.origin,result.origin)
        if result.direction:
            text += '\nНаправление: ' + direction_label(result.direction)
        if result.stage:
            stages = {'usb_roundtrip':'обмен ПК с тестером','identity':'идентификация','prepare':'подготовка','uart_receive':'приём UART','peer_result':'ответ платы',
                      'pwm_guard':'установление PWM','pwm_measure':'измерение PWM','can_echo':'ответ CAN','control_handoff':'переключение служебной связи',
                      'control_link':'служебная связь с платой','pc_usb':'USB-связь ПК с тестером'}
            text += '\nЭтап: ' + stages.get(result.stage,result.stage)
        if result.evidence:
            detail_fields = {name:value for name,value in result.evidence.items() if name != 'fdcan'}
            text += '\n\nИзмерения и счётчики:\n' + json.dumps(detail_fields,ensure_ascii=False,indent=2)
        if self.fdcan_details.isChecked() and observations:
            text += '\n\n' + detail_text(observations)
        text += '\n\nДля повторного запуска выбранного шага используйте кнопку под этой карточкой.'
        scroll = self.detail.verticalScrollBar()
        position = scroll.value() if key == self.detail_result_key else scroll.minimum()
        self.detail_result_key = key
        if self.detail.toPlainText() != text:
            self.detail.setPlainText(text)
            if position:
                # The scrollbar counts visual lines, which Qt lays out lazily.
                document = self.detail.document()
                layout = document.documentLayout()
                block = document.begin()
                while block.isValid():
                    layout.blockBoundingRect(block)
                    block = block.next()
        if scroll.value() != position:
            scroll.setValue(position)

    def refresh_results(self):
        if not hasattr(self, 'table'):
            return
        self.table.setRowCount(len(self.session.tests))
        show_optional = self.optional_button.isChecked()
        colors = {'passed': '#65dfc4', 'manual_passed': '#65dfc4', 'failed': '#ff969b',
                  'manual_failed': '#ff969b', 'needs_action': '#f0ca75', 'running': '#f0ca75',
                  'blocked': '#f0ca75', 'cancelled': '#f0ca75', 'skipped': '#f0ca75'}
        for row, test in enumerate(self.session.tests):
            result = self.session.results[test.id]
            info = explain(test, result, self.session.profile)
            detail = handoff_block(test, result, self.session.profile) or (info['summary'] if test.id.startswith('i2c.') and result.state in ('passed','failed') else result.detail)
            for col, value in enumerate([test.title, result_label(result), str(result.code) if result.code else '—', detail]):
                item = self.table.item(row, col)
                if item is None:
                    item = QTableWidgetItem()
                    self.table.setItem(row, col, item)
                if item.text() != value:
                    item.setText(value)
                item.setToolTip(value)
                neutral = result.evidence.get('not_measured') or result.state == 'skipped' and any(result.evidence.get(key) for key in
                                                            ('not_connected', 'operator_skipped', 'shared_i2c2', 'i2c4_scl_unconfirmed', 'optional_not_run'))
                item.setForeground(QColor('#9badbe' if neutral else colors.get(result.state, '#9badbe')))
        counts = self.session.totals(optional=show_optional)
        done = counts['done']
        failed = counts['failed'] + counts['manual_failed']
        total = sum(test.applicable and test.method != 'unavailable' and test.optional == show_optional for test in self.session.tests)
        self.progress.setMaximum(total)
        self.progress.setValue(done)
        self.port_box.setEnabled(not bool(self.transport.port) and not bool(self.session.tester))
        self.refresh_button.setEnabled(not bool(self.transport.port) and not bool(self.session.tester))
        row = self.table.currentRow()
        self.stop_button.setEnabled(self.heater.busy or self.cycle.busy or bool(self.session.tester and self.cycle.stop_problem and not self.cycle.stop_id))
        self.profile_box.setEnabled(not self.cycle.busy and not self.cycle.restore_pending and not self.heater.busy)
        manual_running = self.cycle.current and self.session.by_id[self.cycle.current].method == 'manual'
        self.action_panel.setVisible(bool(self.cycle.cable or self.cycle.waiting_manual or manual_running))
        if self.cycle.current:
            test = self.session.by_id[self.cycle.current]
            self.action_text.setText(test.prompt or self.session.results[test.id].detail)
            if self.cycle.confirmation_id:
                self.action_text.setText('Ожидание ответа тестера на подтверждение…')
            elif self.cycle.awaiting_confirmation:
                self.action_text.setText(test.prompt + f'\nОсталось {max(0, math.ceil(self.cycle.deadline-self.session.clock()))} с для подтверждения.')
            if self.focused_test != test.id:
                self.focused_test = test.id
                row = list(self.session.by_id).index(test.id)
                self.table.setRowHidden(row, False)
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0))
            self.continue_button.setVisible(self.cycle.waiting_manual and not self.cycle.awaiting_confirmation)
            self.pass_button.setVisible(self.cycle.awaiting_confirmation)
            self.fail_button.setVisible(self.cycle.awaiting_confirmation)
            self.skip_button.setVisible(self.cycle.waiting_manual)
        self.restore_button.setVisible(self.cycle.restore_pending)
        self.restore_button.setEnabled(self.cycle.restore_pending)
        self.restore_button.setProperty('cable_token', self.cycle.cable['token'] if self.cycle.cable else '')
        if self.cycle.cable:
            waiting_cable = self.cycle.cable['phase'] != 'test'
            self.action_text.setText(self.cycle.cable_prompt if waiting_cable else 'Проверяем ' + self.session.by_id[self.cycle.current].title)
            self.continue_button.setText('Отключил — проверить')
            self.continue_button.setVisible(self.cycle.cable['phase'] == 'disconnect')
            self.continue_button.setEnabled(self.cycle.cable['phase'] == 'disconnect')
            self.pass_button.hide(); self.fail_button.hide()
            self.skip_button.setVisible(self.cycle.cable['phase'] == 'disconnect')
        else:
            self.continue_button.setText('Продолжить')
            self.continue_button.setEnabled(True)
        if self.session.tester:
            dut = self.session.dut
            self.connection_label.setText(TESTER_LABEL + ' · HEX '+str(self.session.tester.get('version', '—'))+'  ·  ' + ('Плата: '+PROFILES[self.session.profile]+' · HEX '+str(dut.get('version','—'))+' · UID '+str(dut['uid']) if dut else self.dut_notice or dut_problem(None, self.session.profile)))
        self.footer.setText(f'Завершено: {done}/{total} · Проверено: {counts["passed"]} · Оператор: {counts["manual_passed"]} · Ошибок: {failed} · Нет условий: {counts["blocked"]} · Пропущено: {counts["skipped"]} · Недоступно: {counts["unavailable"]} · {VERSION}')
        if self.cycle.restore_pending:
            self.run_label.setText('Результат проверки сохранён. Верните кабель и подтвердите возврат, чтобы продолжить.')
        elif self.cycle.current:
            self.run_label.setText(('Нужно действие: ' if self.cycle.waiting_manual else 'Проверяется: ') + self.session.by_id[self.cycle.current].title)
        elif done:
            self.run_label.setText('Проверка завершена. ' + ('Есть ошибки или невыполненные шаги — выберите строку для подробностей.' if failed or counts['blocked'] or counts['skipped'] or counts['cancelled'] else 'Результаты сохранены; недоступные режимы указаны отдельно.'))
        else:
            self.run_label.setText('Проверьте готовность и нажмите «Начать проверку».' if self.session.dut else 'Подключите тестер по USB, подайте питание полётника и проверьте служебные кабели.')
        self.update_instructions()
        self.update_readiness()
        self.apply_filter()
        if self.run_in_progress and not self.cycle.busy:
            self.run_in_progress = False
            self.save_report()
        self.select_test()

    def refresh_readings(self):
        self.heat_status.setText(self.heater.message + ' Мощность ниже — команда duty, не измеренный ток.')
        problem = self.heater.problem()
        self.heat_apply.setEnabled(not problem)
        self.heat_apply.setToolTip(problem or 'Явно запросить цель; без автоматического включения.')
        self.heat_off.setEnabled(bool(self.session.tester) or self.heater.busy)
        for key, label in self.adc_labels.items():
            body, fresh = self.session.readings('adc.' + key)
            value = (body or {}).get('adc_voltage_v')
            raw = (body or {}).get('adc_raw_count')
            state = adc_state(body, fresh)
            if state != 'fresh':
                main, detail = '— В', ADC_STATUS[state]
                if finite_between(value, 0, 3.3):
                    detail += f' · последнее {value:.4f} В'
                elif state == 'invalid':
                    detail += f' · вход ADC {value!s} В'
            elif key == 'voltage' and self.session.profile == 'v2':
                main, detail = f'{value*21:.2f} В', f'Вход ADC: {value:.4f} В · делитель 21:1'
            else:
                names = {'current': 'Нет калибровки тока', 'pressure': 'Нет профиля датчика',
                         'rssi': 'Нет калибровки RSSI', 'voltage': 'Нет подтверждённого делителя'}
                main, detail = names[key], f'Вход ADC: {value:.4f} В'
            if finite_between(raw, 0, 65535):
                detail += f' · код {raw:.1f}'
            label.setText(main)
            self.adc_raw_labels[key].setText(detail)
        names = ['imu0', 'imu1', 'baro0', 'baro1', 'heater'] if self.session.profile == 'v2_vib' else ['imu0', 'baro0'] if self.session.profile == 'v1' else ['imu0', 'baro0', 'heater']
        self.sensor_table.setRowCount(len(names))
        for row, name in enumerate(names):
            body, fresh = self.session.readings(name)
            status = 'Нет данных' if not body else 'Поступают' if fresh else 'Данные не обновляются'
            if not body:
                text = 'Ожидание данных'
            elif name.startswith('imu'):
                text = f"Ускорение {body.get('accel_m_s2', '—')} м/с²  ·  Угловая скорость {body.get('gyro_deg_s', '—')} °/с  ·  {body.get('temperature_c', '—')} °C"
            elif name.startswith('baro'):
                text = f"Давление {body.get('pressure_pa', '—')} Па  ·  {body.get('temperature_c', '—')} °C"
            else:
                command = body.get('output_percent') if self.session.command_fresh('heater') else None
                heat_status = {True: 'Режим активен', False: 'Команда отключена'}.get(body.get('heater_active'), 'Состояние не передано')
                if command is None:
                    heat_status = 'Нет свежей команды'
                text = f"{heat_status} · Команда {command if command is not None else '—'} % · Цель {body.get('target_c', '—')} °C"
                if body.get('fault'):
                    text += f" · Защита {body['fault']}"
            title = {'imu0':'IMU0', 'imu1':'IMU1 · вибромодуль', 'baro0':'Барометр 0', 'baro1':'Барометр 1', 'heater':'Подогрев'}.get(name,name)
            if not self.record_chart(name, body or {}, fresh):
                status = 'Некорректное значение'
            if body and type(body.get('io_errors')) is int and body['io_errors']:
                status += f" · ошибок ввода: {body['io_errors']}"
            for col, value in enumerate([title, text, status]):
                item = self.sensor_table.item(row,col)
                if item is None:
                    item = QTableWidgetItem(); self.sensor_table.setItem(row,col,item)
                item.setText(value)
                item.setToolTip(value)
                item.setForeground(QColor('#e5edf4' if fresh else '#9badbe'))
        self.plot.update()
        self.duty_plot.update()

    def record_chart(self, name, body, fresh):
        readings = []
        if name == 'heater':
            fresh = self.session.command_fresh(name)
            stamp = body.get('command_ms', body.get('sample_count'))
            limit = 100 if body.get('control_mode') == 'target' and body.get('duty_limit_percent') == 100 else 65
            readings.append(('duty', 'Команда ключа', body.get('output_percent'), 0, limit))
        else:
            stamp = body.get('sample_count')
            label = f'IMU{name[-1]}' if name.startswith('imu') else f'Барометр {name[-1]}'
            readings.append(('temperature', label, body.get('temperature_c'), -40, 85))
            if name.startswith('baro'):
                readings.append(('pressure', label, body.get('pressure_pa'), 10000, 130000))
            elif name == 'imu0':
                for group, field, limit in (('accel', 'accel_m_s2', 156.91), ('gyro', 'gyro_deg_s', 2000)):
                    axes = body.get(field)
                    axes = axes if isinstance(axes, list) and len(axes) == 3 else [None]*3
                    readings.extend((group, axis, value, -limit, limit) for axis, value in zip('XYZ', axes))
        key = (stamp, fresh)
        if self.last_sensor_counts.get(name) != key:
            self.last_sensor_counts[name] = key
            for group, label, value, low, high in readings:
                plot = self.duty_plot if group == 'duty' else self.plot
                plot.add(group, label, value if fresh and finite_between(value, low, high) else None)
        return not fresh or all(finite_between(value, low, high) for _, _, value, low, high in readings)

    def save_report(self):
        try:
            self.last_report = self.session.save(self.args.output)
            self.log('Отчёт сохранён: ' + str(self.last_report))
            self.footer.setText('Отчёт: ' + str(self.last_report))
            self.open_report_button.setEnabled(True)
            self.open_report_button.setToolTip(str(self.last_report))
            return True
        except (OSError, ValueError) as error:
            self.log('Не удалось сохранить отчёт: ' + str(error))
            return False

    def open_report(self):
        if self.last_report:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str((self.last_report/'report.html').resolve())))

    def open_archive(self):
        name, _ = QFileDialog.getOpenFileName(self, 'Сохранённый отчёт', str(self.args.output), 'Отчёты (*.json *.html)')
        if not name:
            return
        selected = Path(name)
        archive = selected if selected.suffix.lower() == '.json' else selected.with_suffix('.json')
        try:
            if not archive.is_file() and selected.suffix.lower() == '.html':
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(selected.resolve())))
                return
            session = Session.from_report(json.loads(archive.read_text(encoding='utf-8-sig')))
            preview = Path(tempfile.mkdtemp(prefix='MyboxDiag-archive-'))/'report.html'
            preview.write_text(session.html_report(), encoding='utf-8')
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(preview)))
        except (OSError, ValueError, TypeError) as error:
            self.footer.setText(f'Отчёт не открыт: {error}')

    def apply_filter(self):
        if not hasattr(self, 'table'):
            return
        key = self.result_filter.currentData()
        show_optional = self.optional_button.isChecked()
        for row, test in enumerate(self.session.tests):
            state = self.session.results[test.id].state
            matches = key == 'all' or (key == 'problems' and state in ('failed','manual_failed','blocked','cancelled')) or (key == 'actions' and state in ('needs_action','running'))
            visible = test.applicable and test.optional == show_optional and (matches or self.cycle.current == test.id)
            self.table.setRowHidden(row, not visible)
        self.update_readiness()

    def update_instructions(self):
        profile = self.session.profile
        setup_key = (profile, json.dumps(self.session.tester, sort_keys=True), json.dumps(self.session.dut, sort_keys=True), self.dut_notice)
        if getattr(self, '_instruction_profile', None) == setup_key: return
        self._instruction_profile = setup_key
        lines = ['ПОДГОТОВКА · '+PROFILES[profile]+' и тестер на Mini 1.2', '',
                 '1. ПЛАТА: выберите её ревизию здесь, на вкладке «Подготовка».',
                 '2. ПОДКЛЮЧЕНИЕ: соедините кабели по таблице ниже, подайте питание, выберите COM тестера и нажмите «Подключить».',
                 f'3. СОВМЕСТИМОСТЬ: тестер {TESTER_VERSION}, DUT {DUT_VERSION}, MBX3 и поддержка синхронизации попыток на обеих платах.',
                 'Тестер: ' + (tester_problem(self.session.tester) or 'совместим, UID ' + self.session.tester['uid']),
                 'Плата: ' + (self.dut_notice or dut_problem(self.session.dut, profile) or 'совместима, UID ' + self.session.dut['uid']),
                 '4. ЗАПУСК: дождитесь «Готово», выберите полный прогон или отдельную строку на вкладке «Проверки».',
                 'Необязательные проверки доступны в одноимённом разделе для отдельного запуска.',
                 'Кнопка запуска не активирует выходы, пока не подтверждены необходимые устройства и версии.', '',
                 'ПОДКЛЮЧЕНИЕ · '+PROFILES[profile]+' к тестеру на Mini 1.2', '',
                 'Тестер → ПК по USB. Полётник питается от внешнего источника. GND общий. Плюсовые выходы двух плат не соединять.',
                 '', 'UART: соедините TX контакта 2 с RX контакта 3 на другой плате и наоборот.',
                 'Телеметрия 1 и 2: дополнительно перекрестите RTS и CTS, 5↔4 и 4↔5.',
                 'Контакт 1 (+5_PERIPH) межплатных жгутов свободен.']
        for port, ground in (('j13', 6), ('j7', 6), ('j4', 10), ('j11', 6), ('j14', 4)):
            name, place = uart_label(port, profile), locator(port, profile)
            lines.append(f'{name} ({place + ", " if place else ""}GND {ground}).')
        if profile in ('v2', 'v2_vib'):
            lines.append('Подписи Telem/Ser соответствуют проверенной PCB Mini rev1.2. Если маркировка вашего экземпляра отличается, сверьтесь с его схемой.')
        lines += ['', f'CAN1 и {can_label(2, profile)}: 2↔2 (H), 3↔3 (L), 4↔4 (GND). Согласование по концам.',
                  '', 'Гребёнка PWM: полётник → тестер по одинаковым номерам каналов.']
        for n in range(1, 14):
            lines.append(f'PWM{n}: полётник J10/{16-n if profile=="v1" else 15-n} → тестер J10/{15-n}')
        lines += [f'{RCIN_LABEL}: тестер → полётник, контакт 1 сигнального ряда на обеих платах.',
                  'Соедините земли гребёнок. Питающие ряды между платами не соединяйте.']
        if profile == 'v1':
            lines.append('PWM14: выход полётника Mini 1.1 → осциллограф (J10/2), 50 Гц, 1500 мкс.')
        lines += ['', ('I²C для Mini 1.2 ↔ Mini 1.2: программа по очереди проверяет GPS1 и отдельное гнездо I²C2. '
                       'Следуйте остановкам для отключения и возврата одного кабеля. Все остальные кабели остаются подключёнными.'
                       if profile == 'v2' else 'I²C: подключайте одну пару за раз в порядке строк ниже.'),
                  f'{i2c_label("j5")}: SCL 2↔2, SDA 3↔3.',
                  (f'{i2c_label("j4")}: SCL 4↔4, SDA 5↔5. UART и GND можно оставить.' if profile in ('v2','v2_vib')
                   else f'{i2c_label("j4")} и {i2c_label("j11")}: SCL 4↔4, SDA 5↔5. UART и GND можно оставить.'),
                  'Все внешние I²C Mini 1.1 — одна I²C2.' if profile=='v1' else 'Отдельное гнездо и GPS1 — I²C2, GPS2 — I²C4.',
                  '', 'ADC: внешний источник → только полётник. POWER: контакт 3 напряжение, 4 ток. ADC: контакт 2 давление, 3 RSSI. Показаны вольты входа MCU после делителя.',
                  'Камера CVBS → CAM/2, VTX/2 → монитор. Сигнальная земля — контакт 3.',
                  'GPS1: safety — контакты 6 (сигнал), 7 (LED), 8 (3V3), 10 (GND). Зуммер — контакт 9. К тестеру эти аксессуары не подключать.',
                  'POWER: контакт 6 +5 В, 1–2 GND. Контакт 5 на Mini 1.1 +5 В, на Mini 1.2 и Mini 1.2 Vib отдельная линия +12 В.',
                  '', 'ЗАПУСК: выбрать ревизию и COM тестера → «Подключить» → дождаться «Готово» → «Начать проверку». На ручных шагах сначала «Продолжить», затем наблюдение и подтверждение.',
                  'Режимы SBUS и DShot в этом выпуске недоступны. Автоматической прошивки плат нет.']
        if profile in ('v2', 'v2_vib'):
            lines += ['', MINI12_I2C4_SCL, 'Проверка последовательного порта GPS2 доступна независимо от I²C4.',
                      'В Mini 1.3 владелец подтвердил исправление подтяжки. Для запуска Mini 1.3 нужен отдельный профиль.']
        self.instructions.setPlainText('\n'.join(lines))

    def closeEvent(self, event):
        self.timer.stop()
        if self.cycle.busy:
            self.cycle.stop('Программа закрыта оператором')
        if self.transport.port:
            self.send('stop')
        self.transport.close()
        self.heater.disconnected()
        event.accept()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default=str(Path.home() / 'Documents/MyboxReports'))
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    setup_font(app)
    app.setStyleSheet(STYLE)
    window = Window(args)
    window.show()
    return app.exec()
