"""Human-facing two-board bench application. No automatic flashing."""
import argparse
from collections import deque
import json
import math
from pathlib import Path
import sys
import time

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPainter, QPen, QFont, QFontDatabase
from PySide6.QtWidgets import (QApplication, QComboBox, QFrame, QHBoxLayout, QLabel, QMainWindow,
    QPlainTextEdit, QPushButton, QSplitter, QTabWidget, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget, QHeaderView, QProgressBar)

from . import VERSION
from .catalog import PROFILES
from .session import Cycle, LABELS, Session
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


class Plot(QWidget):
    def __init__(self):
        super().__init__()
        self.points = deque(maxlen=1200)
        self.setMinimumHeight(170)
        self.caption = 'Температура нагреваемой IMU, °C'

    def add(self, value):
        if isinstance(value, (int, float)) and math.isfinite(value):
            self.points.append((time.monotonic(), float(value)))
            self.update()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('#15222e'))
        painter.setPen(QColor('#a7bbc9'))
        painter.drawText(14, 25, self.caption)
        if len(self.points) < 2:
            painter.drawText(14, 60, 'Ожидание данных проверяемой платы')
            return
        end = self.points[-1][0]
        points = [(t, v) for t, v in self.points if end - t <= 60]
        lo, hi = min(v for _, v in points), max(v for _, v in points)
        lo, hi = lo - max(1, (hi-lo)*.1), hi + max(1, (hi-lo)*.1)
        painter.drawText(12, 47, f'{hi:.1f}')
        painter.drawText(12, self.height()-15, f'{lo:.1f}')
        painter.setPen(QPen(QColor('#65dfc4'), 2))
        last = None
        for t, v in points:
            pt = (55 + (t-(end-60))/60*(self.width()-72),
                  self.height()-26-(v-lo)/(hi-lo)*(self.height()-80))
            if last:
                painter.drawLine(int(last[0]), int(last[1]), int(pt[0]), int(pt[1]))
            last = pt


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
        self.focused_test = None
        self.last_report = None
        self.last_sensor_counts = {}
        self.errors = self.load_errors()
        self.setWindowTitle(f'MYBOX DIAG {VERSION} · стенд V2')
        self.resize(1340, 900)
        self.setMinimumSize(1040, 720)
        self.build_ui()
        self.refresh_ports()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(25)
        if args.smoke_test:
            self.software_smoke()

    def load_errors(self):
        base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
        path = base / 'config/bench/error-catalog.ru.json'
        if not path.exists():
            return {}
        return {int(x['code']): x for x in json.loads(path.read_text(encoding='utf-8'))['codes']}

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
        subtitle = QLabel('СТЕНД НА V2')
        subtitle.setObjectName('muted')
        top.addWidget(subtitle)
        top.addStretch()
        self.port_box = QComboBox()
        self.port_box.setMinimumWidth(235)
        self.port_box.setEditable(True)
        self.port_box.setPlaceholderText('Выберите COM-порт тестера')
        top.addWidget(self.port_box)
        self.refresh_button = QPushButton('Обновить')
        self.refresh_button.clicked.connect(self.refresh_ports)
        top.addWidget(self.refresh_button)
        self.connect_button = QPushButton('Подключить')
        self.connect_button.clicked.connect(self.toggle)
        top.addWidget(self.connect_button)
        layout.addLayout(top)
        self.connection_label = QLabel('Тестер не подключён. Выберите его USB COM-порт.')
        self.connection_label.setWordWrap(True)
        layout.addWidget(self.connection_label)
        tools = QHBoxLayout()
        self.profile_box = QComboBox()
        for key, name in PROFILES.items():
            self.profile_box.addItem(name, key)
        self.profile_box.setCurrentIndex(1)
        self.profile_box.currentIndexChanged.connect(self.profile_changed)
        tools.addWidget(QLabel('Проверяемая плата:'))
        tools.addWidget(self.profile_box)
        tools.addStretch()
        self.start_button = QPushButton('Проверить')
        self.start_button.setObjectName('primary')
        self.start_button.clicked.connect(self.start)
        tools.addWidget(self.start_button)
        self.stop_button = QPushButton('Остановить')
        self.stop_button.setObjectName('stop')
        self.stop_button.clicked.connect(lambda: self.cycle.stop())
        tools.addWidget(self.stop_button)
        self.repeat_button = QPushButton('Повторить выбранное')
        self.repeat_button.clicked.connect(self.repeat)
        tools.addWidget(self.repeat_button)
        report = QPushButton('Сохранить отчёт')
        report.clicked.connect(self.save_report)
        tools.addWidget(report)
        layout.addLayout(tools)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        tests_page = QWidget()
        tests_layout = QVBoxLayout(tests_page)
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
        split.addWidget(self.table)
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        self.detail.setPlainText('Выберите проверку, чтобы увидеть результат, код ошибки и измерения.')
        self.detail.setMinimumWidth(260)
        split.addWidget(self.detail)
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
        self.continue_button.clicked.connect(self.cycle.continue_step)
        buttons.addWidget(self.continue_button)
        self.pass_button = QPushButton('Исправно')
        self.pass_button.clicked.connect(lambda: self.cycle.manual('pass'))
        buttons.addWidget(self.pass_button)
        self.fail_button = QPushButton('Неисправно')
        self.fail_button.clicked.connect(lambda: self.cycle.manual('fail'))
        buttons.addWidget(self.fail_button)
        self.skip_button = QPushButton('Пропустить')
        self.skip_button.clicked.connect(self.cycle.skip)
        buttons.addWidget(self.skip_button)
        buttons.addStretch()
        action.addLayout(buttons)
        tests_layout.addWidget(self.action_panel)
        self.tabs.addTab(tests_page, 'Проверки')
        data_page = QWidget()
        data_layout = QVBoxLayout(data_page)
        adc_row = QHBoxLayout()
        self.adc_labels = {}
        for key, title in [('voltage', 'ADC напряжения'), ('current', 'ADC тока'), ('pressure', 'ADC давления'), ('rssi', 'ADC RSSI')]:
            card = QFrame()
            card.setObjectName('card')
            box = QVBoxLayout(card)
            box.addWidget(QLabel(title))
            value = QLabel('— В')
            value.setObjectName('reading')
            box.addWidget(value)
            box.addWidget(QLabel('Напряжение входа ADC'))
            adc_row.addWidget(card)
            self.adc_labels[key] = value
        data_layout.addLayout(adc_row)
        self.sensor_table = QTableWidget(0, 3)
        self.sensor_table.setHorizontalHeaderLabels(['Узел', 'Измерения', 'Обновление'])
        self.sensor_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.sensor_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.sensor_table.verticalHeader().hide()
        data_layout.addWidget(self.sensor_table, 1)
        self.plot = Plot()
        data_layout.addWidget(self.plot)
        self.tabs.addTab(data_page, 'Датчики и ADC')
        instructions = QPlainTextEdit()
        instructions.setReadOnly(True)
        instructions.setPlainText('ПОДКЛЮЧЕНИЕ\n\nТестер V2 → ПК по USB. Проверяемая плата → отдельный блок питания.\n\n'
            'UART: TX → RX, RX → TX. На J13/J7 также RTS → CTS, CTS → RTS.\nCAN: H → H, L → L, общий GND; согласование по концам.\n'
            'PWM1–13: одноимённые каналы. RCIN: выход тестера → вход платы.\n\n'
            'I²C: J4 и J5 V2 — одна I²C2. J11 — отдельная I²C4. Для проверки разъёмов подключайте пары SCL/SDA по подсказкам.\n\n'
            'ADC: внешний источник подаётся прямо на проверяемую плату. Здесь только показания в вольтах.\n'
            'OSD: камера → J3 проверяемой платы, её J2 → экран.\n\n'
            'Safety-кнопка с LED и зуммер подключаются к проверяемой плате. Эти сигналы с тестером не соединять.\n\n'
            'Плюсовые выходы питания двух плат не объединять. У V1 J1/5 — +5 В, у V2 J1/5 — +12 В: используйте кабель своей ревизии.\n'
            'При проверке тока нагревателя USB проверяемой платы отключён.\n\n'
            'Прошивка подключённых плат автоматически не выполняется. Этот комплект используется только на стенде.')
        self.tabs.addTab(instructions, 'Подключение')
        self.journal = QPlainTextEdit()
        self.journal.setReadOnly(True)
        self.journal.setMaximumBlockCount(2000)
        self.tabs.addTab(self.journal, 'Журнал')
        self.footer = QLabel()
        self.footer.setObjectName('muted')
        layout.addWidget(self.footer)
        self.refresh_results()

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

    def profile_changed(self):
        if self.cycle.busy:
            return
        self.session.dut = None
        self.session.configure(self.profile_box.currentData())
        self.cycle = Cycle(self.session, self.send, self.refresh_results)
        self.plot.points.clear()
        self.last_sensor_counts.clear()
        self.last_discover = 0
        self.refresh_results()

    def send(self, op, **fields):
        try:
            return self.transport.send(op, **fields)
        except (OSError, ValueError, ConnectionError) as error:
            self.log(str(error))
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
        self.last_ping = self.last_discover = 0
        self.connect_button.setText('Отключить')
        self.connection_label.setText('Ожидание ответа V2-тестера…')
        self.send('info')

    def disconnect(self, reason='Тестер отключён'):
        if self.cycle.busy:
            self.cycle.stop(reason)
        if self.transport.port:
            self.send('stop')
        self.transport.close()
        self.session.tester = self.session.dut = None
        self.session.telemetry.clear()
        self.connect_button.setText('Подключить')
        self.connection_label.setText(reason)
        self.refresh_results()

    def on_frame(self, frame):
        body = frame.body
        if frame.kind == 2 and body.get('role') == 'tester':
            if body.get('protocol') != 3 or body.get('profile') != 'v2_tester' or not isinstance(body.get('uid'), str) or not body['uid']:
                self.disconnect('Нужна новая прошивка V2-тестера с протоколом MBX3.')
                return
            self.session.tester = dict(body)
            self.log('Подключён V2-тестер ' + str(body.get('uid', '')))
        if body.get('event') == 'dut_info':
            info = body.get('info', {})
            if not isinstance(info, dict):
                self.log('Некорректная идентификация проверяемой платы')
                return
            old_uid = (self.session.dut or {}).get('uid')
            if old_uid and old_uid != info.get('uid') and self.cycle.busy:
                self.cycle.stop('Проверяемая плата заменена')
            try:
                self.session.set_dut(info)
            except ValueError as error:
                self.session.dut = None
                self.session.telemetry.clear()
                self.log(str(error))
        if (body.get('event') == 'dut_link' and body.get('connected') is False) or (body.get('event') == 'link' and body.get('dut_connected') is False and self.session.dut):
            if self.cycle.busy:
                self.cycle.stop('Потеря связи с проверяемой платой')
            self.session.dut = None
            self.session.telemetry.clear()
        if frame.kind == 4 and body.get('source') == 'dut' and body.get('dut_uid') == (self.session.dut or {}).get('uid'):
            self.session.sensor(body)
        try:
            self.cycle.handle(frame)
        except (ValueError, TypeError) as error:
            self.log('Некорректный результат: ' + str(error))
        if body.get('event') == 'result':
            self.log(f"{body.get('test')}: {body.get('state')}, код {body.get('code', 0)} — {body.get('detail', '')}")
        if body.get('role') == 'tester' or body.get('event') in ('dut_info', 'dut_link', 'result', 'error'):
            self.refresh_results()

    def poll(self):
        now = time.monotonic()
        if self.transport.port:
            try:
                for frame in self.transport.poll():
                    self.on_frame(frame)
            except (OSError, ValueError) as error:
                self.disconnect('Связь прервана: ' + str(error))
                return
            if now - self.last_ping >= .3:
                self.send('ping')
                self.last_ping = now
            if self.session.tester and not self.cycle.busy and now-self.last_discover > 2:
                self.send('discover', profile=self.session.profile)
                self.last_discover = now
            if not self.session.tester and now-self.connected_at > 3:
                self.disconnect('На этом COM-порту не подтверждён V2-тестер MBX3. Выберите порт тестера и его новый HEX.')
                return
            if now-self.transport.last_rx > 3:
                self.disconnect('Нет ответа тестера. Проверьте COM-порт и новый HEX тестера MBX3.')
                return
        self.cycle.tick()
        if now-self.last_ui >= .2:
            self.last_ui = now
            self.refresh_readings()

    def start(self):
        if not self.session.tester or self.cycle.busy:
            return
        self.session.configure(self.session.profile)
        self.run_in_progress = True
        self.cycle.start()

    def repeat(self):
        row = self.table.currentRow()
        if row >= 0 and self.session.tester and not self.cycle.busy:
            self.run_in_progress = True
            self.cycle.start([self.session.tests[row].id])

    def select_test(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.session.tests):
            return
        test = self.session.tests[row]
        result = self.session.results[test.id]
        code = self.errors.get(result.code, {})
        text = f'{test.title}\n\n{LABELS[result.state]}\n{result.detail}'
        if result.code:
            text += f"\n\nКод {result.code}: {code.get('message_ru', 'Неизвестный код устройства')}"
        if result.expected is not None:
            text += '\n\nОжидалось: ' + str(result.expected)
        if result.actual is not None:
            text += '\nПолучено: ' + str(result.actual)
        if result.origin:
            text += '\nИсточник: ' + result.origin
        if result.direction:
            text += '\nНаправление: ' + {'tester_to_dut':'тестер → плата','dut_to_tester':'плата → тестер','bidirectional':'оба направления'}.get(result.direction,result.direction)
        if result.stage:
            stages = {'usb_roundtrip':'обмен ПК с тестером','identity':'идентификация','prepare':'подготовка','uart_receive':'приём UART','peer_result':'ответ платы',
                      'pwm_guard':'установление PWM','pwm_measure':'измерение PWM','can_echo':'ответ CAN','control_handoff':'переключение служебной связи'}
            text += '\nЭтап: ' + stages.get(result.stage,result.stage)
        if result.evidence:
            text += '\n\nИзмерения и счётчики:\n' + json.dumps(result.evidence,ensure_ascii=False,indent=2)
        self.detail.setPlainText(text)

    def refresh_results(self):
        if not hasattr(self, 'table'):
            return
        self.table.setRowCount(len(self.session.tests))
        done = failed = 0
        colors = {'passed': '#65dfc4', 'manual_passed': '#90c9ff', 'failed': '#ff969b',
                  'manual_failed': '#ff969b', 'needs_action': '#f0ca75', 'running': '#f0ca75'}
        for row, test in enumerate(self.session.tests):
            result = self.session.results[test.id]
            for col, value in enumerate([test.title, LABELS[result.state], str(result.code) if result.code else '—', result.detail]):
                item = self.table.item(row, col)
                if item is None:
                    item = QTableWidgetItem()
                    self.table.setItem(row, col, item)
                if item.text() != value:
                    item.setText(value)
                item.setForeground(QColor(colors.get(result.state, '#9badbe')))
            done += result.state not in ('not_tested', 'running', 'needs_action')
            failed += result.state in ('failed', 'manual_failed')
        self.progress.setMaximum(len(self.session.tests))
        self.progress.setValue(done)
        self.start_button.setEnabled(bool(self.session.tester) and not self.cycle.busy)
        self.repeat_button.setEnabled(bool(self.session.tester) and not self.cycle.busy)
        self.stop_button.setEnabled(self.cycle.busy)
        self.profile_box.setEnabled(not self.cycle.busy)
        manual_running = self.cycle.current and self.session.by_id[self.cycle.current].method == 'manual'
        self.action_panel.setVisible(bool(self.cycle.waiting_manual or manual_running))
        if self.cycle.current:
            test = self.session.by_id[self.cycle.current]
            self.action_text.setText(test.prompt or self.session.results[test.id].detail)
            if self.focused_test != test.id:
                self.focused_test = test.id
                row = list(self.session.by_id).index(test.id)
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0))
            self.continue_button.setVisible(self.cycle.waiting_manual and not self.cycle.awaiting_confirmation)
            self.pass_button.setVisible(self.cycle.awaiting_confirmation)
            self.fail_button.setVisible(self.cycle.awaiting_confirmation)
            self.skip_button.setVisible(self.cycle.waiting_manual)
        if self.session.tester:
            dut = self.session.dut
            self.connection_label.setText('Тестер V2: подключён  ·  ' + ('Плата: '+PROFILES[self.session.profile]+' · UID '+str(dut['uid']) if dut else 'Нет связи с проверяемой платой — нужны её новая прошивка и сигнальный кабель.'))
        self.footer.setText(f'Завершено шагов: {done}/{len(self.session.tests)}  ·  Ошибок: {failed}  ·  Ручные и непроверенные шаги отмечены отдельно  ·  {VERSION}')
        if self.run_in_progress and not self.cycle.busy:
            self.run_in_progress = False
            self.save_report()
        self.select_test()

    def refresh_readings(self):
        for key, label in self.adc_labels.items():
            body, fresh = self.session.readings('adc.' + key)
            value = (body or {}).get('adc_voltage_v')
            label.setText(f'{value:.4f} В' if fresh and type(value) in (int, float) and math.isfinite(value) else '— В')
        names = ['imu0', 'imu1', 'baro0', 'baro1', 'heater'] if self.session.profile == 'v2_vib' else ['imu0', 'baro0'] if self.session.profile == 'v1' else ['imu0', 'baro0', 'heater']
        self.sensor_table.setRowCount(len(names))
        for row, name in enumerate(names):
            body, fresh = self.session.readings(name)
            if not body:
                text = 'Ожидание данных'
            elif name.startswith('imu'):
                text = f"Ускорение {body.get('accel_m_s2', '—')} м/с²  ·  Угловая скорость {body.get('gyro_deg_s', '—')} °/с  ·  {body.get('temperature_c', '—')} °C"
            elif name.startswith('baro'):
                text = f"Давление {body.get('pressure_pa', '—')} Па  ·  {body.get('temperature_c', '—')} °C"
            else:
                text = f"Цель {body.get('target_c', '—')} °C  ·  Температура {body.get('temperature_c', '—')} °C  ·  Мощность {body.get('output_percent', '—')} %"
                counter = body.get('sample_count')
                if fresh and counter is not None and self.last_sensor_counts.get(name) != counter:
                    self.plot.add(body.get('temperature_c'))
                    self.last_sensor_counts[name] = counter
            for col, value in enumerate([name, text, 'Поступают' if fresh else 'Нет свежих данных']):
                self.sensor_table.setItem(row, col, QTableWidgetItem(value))

    def save_report(self):
        try:
            self.last_report = self.session.save(self.args.output)
            self.log('Отчёт сохранён: ' + str(self.last_report))
            self.footer.setText('Отчёт: ' + str(self.last_report))
        except (OSError, ValueError) as error:
            self.log('Не удалось сохранить отчёт: ' + str(error))

    def software_smoke(self):
        self.session.scope = 'software_fixture_no_hardware'
        self.connection_label.setText('ПРОГРАММНАЯ ПРОВЕРКА ИНТЕРФЕЙСА — ОБОРУДОВАНИЕ НЕ ПОДКЛЮЧЕНО')
        self.setWindowTitle(self.windowTitle() + ' · ПРОГРАММНАЯ ПРОВЕРКА')
        QTimer.singleShot(700, self.smoke_finish)

    def smoke_finish(self):
        dest = Path(self.args.output)
        dest.mkdir(parents=True, exist_ok=True)
        self.grab().save(str(dest / 'bench-window.png'))
        self.session.save(dest)
        QApplication.instance().quit()

    def closeEvent(self, event):
        self.timer.stop()
        if self.cycle.busy:
            self.cycle.stop('Программа закрыта оператором')
        if self.transport.port:
            self.send('stop')
        self.transport.close()
        event.accept()


def main(argv=None):
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', default=str(Path.home() / 'Documents/MyboxReports'))
    parser.add_argument('--smoke-test', action='store_true', help='UI screenshot and report with no claimed hardware results')
    args = parser.parse_args(argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    setup_font(app)
    app.setStyleSheet(STYLE)
    window = Window(args)
    window.show()
    return app.exec()
