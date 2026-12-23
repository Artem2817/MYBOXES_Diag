"""Run state and audit trail, independent of Qt and the serial port."""
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import time
import uuid

from . import VERSION
from .can_trace import detail_text, expand_evidence
from .catalog import PROFILES, TESTER_LABEL, tests_for
from .diagnosis import explain, recovery_text
from .labels import direction_label

TERMINAL = {'passed', 'failed', 'blocked', 'not_tested', 'skipped', 'manual_passed', 'manual_failed', 'unavailable', 'cancelled'}
LABELS = {'not_tested': 'Не проверено', 'running': 'Проверяется', 'passed': 'Проверено',
          'failed': 'Ошибка', 'blocked': 'Нет условий', 'needs_action': 'Нужно действие',
          'manual_passed': 'Подтверждено оператором', 'manual_failed': 'Отклонено оператором',
          'unavailable': 'Недоступно', 'cancelled': 'Остановлено', 'skipped': 'Пропущено'}
ADC_CHANNELS = {'voltage': 'Напряжение', 'current': 'Ток', 'pressure': 'Давление', 'rssi': 'RSSI'}
ADC_STATUS = {'fresh': 'Свежие данные', 'stale': 'Устарело', 'missing': 'Нет данных',
              'unavailable': 'Канал недоступен', 'invalid': 'Вне диапазона'}
ADC_MAX_AGE = 2


def adc_state(body, fresh):
    if not body:
        return 'missing'
    if not fresh:
        return 'stale'
    value = body.get('adc_voltage_v')
    if value is None:
        return 'unavailable'
    return 'fresh' if type(value) in (float, int) and 0 <= value <= 3.3 else 'invalid'


def result_label(result):
    if result.evidence.get('optional_not_run'):
        return 'Не запускалась'
    if result.evidence.get('not_connected'):
        return 'Пропущено — не подключено'
    if result.evidence.get('i2c4_scl_unconfirmed'):
        return 'Не выполнялся — подтяжка SCL R20'
    return LABELS[result.state]


@dataclass
class Result:
    state: str = 'not_tested'
    code: int = 0
    detail: str = ''
    expected: object = None
    actual: object = None
    origin: str = ''
    duration_ms: int = 0
    stage: str = ''
    direction: str = ''
    evidence: dict = field(default_factory=dict)


class Session:
    def __init__(self, profile='v2', clock=time.monotonic):
        self.clock = clock
        self.events = []
        self.tester = None
        self.dut = None
        self.telemetry = {}
        self.scope = 'physical_bench'
        self.source_version = VERSION
        self.configure(profile)

    @classmethod
    def from_report(cls, report):
        if not isinstance(report, dict) or report.get('profile') not in PROFILES or not isinstance(report.get('results'), dict):
            raise ValueError('Неизвестный профиль или формат сохранённого отчёта.')
        session = cls(report['profile'])
        session.session_id = str(report.get('session_id', session.session_id))
        session.source_version = str(report.get('version', '—'))
        session.scope = str(report.get('scope', 'архивный отчёт'))
        for key in ('tester', 'dut'):
            if isinstance(report.get(key), dict):
                setattr(session, key, report[key])
        names = {item.name for item in fields(Result)}
        for key, row in report['results'].items():
            if key not in session.by_id or not isinstance(row, dict):
                continue
            result = Result(**{name: value for name, value in row.items() if name in names})
            if isinstance(result.state, str) and result.state in LABELS and isinstance(result.evidence, dict):
                session.results[key] = result
        if isinstance(report.get('events'), list):
            session.events = [event for event in report['events'] if isinstance(event, dict)]
        if isinstance(report.get('setup'), dict):
            session.setup = dict(report['setup'])  # Historical fields remain evidence, never new-run switches.
        raw = report.get('telemetry')
        session.archived_telemetry = {name: body for name, body in raw.items() if isinstance(body, dict)} if isinstance(raw, dict) else {}
        saved = report.get('adc_telemetry')
        if isinstance(saved, dict):
            session.archived_adc_status = saved
        return session

    def configure(self, profile, *, keep_dut=False):
        if not keep_dut:
            self.dut = None
        self.profile = profile
        self.tests = tests_for(profile)
        self.by_id = {t.id: t for t in self.tests}
        self.results = {t.id: Result() for t in self.tests}
        for test in self.tests:
            if not test.applicable:
                self.results[test.id] = Result(state='unavailable', detail=test.prompt, origin='catalog', evidence={'inapplicable': True})
            elif test.method == 'unavailable':
                self.results[test.id] = Result(state='unavailable', code=9002, detail=test.prompt, origin='catalog')
        self.session_id = uuid.uuid4().hex
        self.created = datetime.now(timezone.utc).isoformat()
        self.events = []
        self.telemetry = {}
        self.archived_telemetry = None
        self.archived_adc_status = {}
        self.setup = {}

    def log(self, event, **fields):
        self.events.append({'at': datetime.now(timezone.utc).isoformat(), 'event': event, **fields})

    def set_dut(self, info):
        if not isinstance(info, dict) or info.get('role') != 'dut' or not isinstance(info.get('uid'), str) or not 1 <= len(info['uid']) <= 48:
            raise ValueError('Неверная идентификация проверяемой платы')
        if info.get('profile') != self.profile:
            raise ValueError('Прошивка платы не соответствует выбранной ревизии')
        old_uid = (self.dut or {}).get('uid')
        if old_uid and old_uid != info['uid']:
            self.configure(self.profile)
        self.dut = dict(info)
        self.log('dut_identity', uid=info['uid'], profile=info['profile'])

    def set_result(self, test_id, state, code=0, detail='', expected=None, actual=None, origin='tester', duration_ms=0, stage='', direction='', evidence=None):
        if not isinstance(state, str) or test_id not in self.results or state not in TERMINAL | {'running', 'needs_action'}:
            raise ValueError('Неизвестный тест или статус')
        if type(code) is not int or not 0 <= code <= 9999 or type(duration_ms) is not int or duration_ms < 0:
            raise ValueError('Неверный код ошибки или длительность')
        if not isinstance(origin, str):
            raise ValueError('Неверный источник результата')
        if state in ('passed', 'manual_passed') and code != 0:
            raise ValueError('Успешный результат с кодом ошибки запрещён')
        if state == 'passed' and (not self.tester or (self.by_id[test_id].needs_dut and not self.dut)):
            raise ValueError('PASS без идентификации устройства запрещён')
        if state.startswith('manual_') and self.by_id[test_id].method != 'manual':
            raise ValueError('Автоматический тест нельзя подтвердить оператором')
        if state == 'passed' and self.by_id[test_id].method == 'manual':
            raise ValueError('Ручной шаг не получает автоматический PASS')
        if state.startswith('manual_') and (origin != 'operator' or self.results[test_id].state != 'needs_action'):
            raise ValueError('Наблюдение оператора допустимо только для ожидающего ручного шага')
        if evidence is not None and not isinstance(evidence, dict):
            raise ValueError('Измерения должны быть объектом')
        self.results[test_id] = Result(state, int(code), str(detail), expected, actual, origin, int(duration_ms), str(stage), str(direction), expand_evidence(evidence or {},self.profile))
        self.log('result', test=test_id, **asdict(self.results[test_id]))

    def sensor(self, body):
        if not self.dut or not isinstance(body, dict) or not isinstance(body.get('sensor'), str):
            return
        if not 1 <= len(body['sensor']) <= 64 or (body['sensor'] not in self.telemetry and len(self.telemetry) >= 64):
            return
        counter = body.get('sample_count')
        if type(counter) is not int or not 0 <= counter <= 0xffffffff or type(body.get('fresh')) is not bool:
            return
        previous = self.telemetry.get(body['sensor'])
        now = self.clock()
        watermark = previous.get('counter') if previous else None
        changed = watermark is None or (counter is not None and 0 < ((counter-watermark) & 0xffffffff) < 0x80000000)
        if changed:
            watermark = counter
        self.telemetry[body['sensor']] = {'body': dict(body), 'received': now,
                                         'counter': watermark,
                                         'changed': now if changed else previous['changed']}

    def readings(self, sensor, max_age=2):
        item = self.telemetry.get(sensor)
        if not item:
            return None, False
        body = item['body']
        fresh = self.clock() - item['received'] < max_age and body.get('fresh') is True
        if 'sample_count' in body:
            fresh = fresh and body['sample_count'] == item['counter'] and self.clock() - item['changed'] < max_age
        return body, fresh

    def command_fresh(self, sensor, max_age=1):
        item = self.telemetry.get(sensor)
        if not item or self.clock() - item['received'] >= max_age:
            return False
        if type(item['body'].get('command_ms')) is int:
            return True
        return self.readings(sensor, max_age)[1]

    def adc_telemetry(self):
        archived = self.archived_telemetry is not None
        samples = self.archived_telemetry if archived else {key: item['body'] for key, item in self.telemetry.items()}
        reference = None
        for sample in samples.values():
            for key in ('sample_ms', 'command_ms'):
                stamp = sample.get(key)
                if type(stamp) is int and 0 < stamp <= 0xffffffff:
                    if reference is None or 0 < ((stamp-reference) & 0xffffffff) < 0x80000000:
                        reference = stamp
        channels = {}
        for key in ADC_CHANNELS:
            name = 'adc.' + key
            body = samples.get(name, {})
            stamp = body.get('sample_ms')
            lag = ((reference-stamp) & 0xffffffff) if reference is not None and type(stamp) is int and stamp > 0 else None
            if archived:
                fresh = body.get('fresh') is True and (lag is None or lag < ADC_MAX_AGE*1000)
                saved = self.archived_adc_status.get(key, {})
                status = saved.get('state') if isinstance(saved, dict) else None
                state = status if isinstance(status, str) and status in ADC_STATUS else adc_state(body, fresh)
            else:
                state = adc_state(body, self.readings(name, ADC_MAX_AGE)[1])
            channels[key] = {'state': state, 'sample_ms': stamp, 'sample_count': body.get('sample_count'),
                             'relative_lag_ms': lag, 'adc_voltage_v': body.get('adc_voltage_v'),
                             'adc_raw_count': body.get('adc_raw_count'), 'control_uart': body.get('control_uart'),
                             'telemetry_tx_missed': body.get('telemetry_tx_missed')}
        return channels

    def totals(self, *, optional=None):
        counts = {state: 0 for state in LABELS}
        not_run = 0
        for test in self.tests:
            if not test.applicable:
                continue
            if optional is not None and optional != test.optional:
                continue
            result = self.results[test.id]
            if result.evidence.get('optional_not_run'):
                not_run += 1
                continue
            counts[result.state] += 1
        counts['done'] = sum(v for k, v in counts.items() if k not in ('not_tested', 'running', 'needs_action', 'unavailable'))
        counts['optional_not_run'] = not_run
        return counts

    def report(self):
        return {'schema': 1, 'version': self.source_version, 'scope': self.scope, 'session_id': self.session_id,
                'created': self.created, 'profile': self.profile, 'tester': self.tester, 'dut': self.dut,
                'setup': self.setup,
                'applicability': {t.id: {'applicable': False, 'reason': t.prompt} for t in self.tests if not t.applicable},
                'results': {k: asdict(v) for k, v in self.results.items()}, 'summary': self.totals(),
                'diagnostics': {test.id: explain(test, self.results[test.id], self.profile) for test in self.tests
                                if self.results[test.id].state in ('failed', 'manual_failed', 'blocked', 'cancelled')},
                'telemetry': self.archived_telemetry if self.archived_telemetry is not None else
                {k: v['body'] for k, v in self.telemetry.items()},
                'adc_telemetry': self.adc_telemetry(), 'events': self.events,
                'adc_scope': 'profile_conversion_when_confirmed_no_automatic_verdict'}

    def save(self, parent):
        dest = Path(parent) / self.session_id
        dest.mkdir(parents=True, exist_ok=True)
        report = self.report()
        (dest / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        (dest / 'report.html').write_text(self.html_report(), encoding='utf-8')
        return dest

    def html_report(self):
        def display(value):
            return escape(str(value)) if value is not None and value != '' else '—'

        rows = {True: [], False: []}
        historical_rows = []
        for test in self.tests:
            r = self.results[test.id]
            info = explain(test, r, self.profile)
            items = [('Узел', info['node']), ('Источник', info['source']), ('Этап', info['stage']),
                     ('Направление', info['direction']), ('Ожидалось', info['expected']), ('Измерено', info['actual']),
                     ('Вывод', info['conclusion']), ('Другие возможные причины', info['alternatives']),
                     ('Как различить', info['distinguish']), ('Оператору', '\n'.join(info['checks'])),
                     ('Исходные поля', json.dumps({key:value for key,value in r.evidence.items() if key != 'fdcan'}, ensure_ascii=False, indent=2))]
            detail = detail_text(r.evidence.get('fdcan'))
            fdcan = ('<details><summary>Аппаратная трасса FDCAN</summary><pre>' + escape(detail) + '</pre></details>') if detail else ''
            fields = ''.join(f'<dt>{display(name)}</dt><dd>{display(value)}</dd>' for name, value in items if value)
            target = rows[test.optional] if test.applicable else historical_rows
            target.append(f'<tr><th scope="row">{display(test.title)}</th><td>{display(result_label(r))}'
                        f'</td><td>{display(r.code or "—")}</td><td>{display(info["summary"] or r.detail)}'
                        f'<details><summary>Подробности</summary><p>{display(r.detail)}</p><dl>{fields}</dl>{fdcan}</details></td></tr>')
        title = 'MYBOX DIAG · ' + PROFILES[self.profile] + ' · ' + str((self.dut or {}).get('uid', 'Плата не идентифицирована'))
        html = '<!doctype html><html lang="ru"><meta charset="utf-8"><title>' + escape(title) + '</title>'
        html += ('<style>body{font:15px system-ui;margin:32px auto;padding:0 20px;max-width:1180px;color:#17202b}'
                 'table{border-collapse:collapse;width:100%}td,th{border:1px solid #cbd5df;padding:9px;text-align:left;vertical-align:top}'
                 'thead th{background:#e9eef4}summary{cursor:pointer;color:#285b72}dt{font-weight:600}'
                 'dd{margin:0 0 .45rem;white-space:pre-wrap}pre{white-space:pre-wrap}</style>')
        html += (f'<h1>{display(title)}</h1><p>Область: {display(self.scope)}. Версия исходного прогона: '
                 f'{display(self.source_version)}. Версия отчёта: {display(VERSION)}.</p>')
        for label, identity in ((TESTER_LABEL, self.tester), ('Проверяемая плата · ' + PROFILES[self.profile], self.dut)):
            if identity:
                html += f'<p>{label} · {display(identity.get("version"))} · сборка {display(identity.get("build_id"))}</p>'
        counts = self.totals()
        html += '<p>Проверено: %s; подтверждено оператором: %s; ошибок: %s; нет условий: %s; пропущено: %s; недоступно: %s.</p>' % (counts['passed'], counts['manual_passed'], counts['failed']+counts['manual_failed'], counts['blocked'], counts['skipped'], counts['unavailable'])
        html += f'<p>Сеанс: {display(self.session_id)}. Необязательных шагов без запуска: {counts["optional_not_run"]}.</p>'
        table = '<table><thead><tr><th>Проверка</th><th>Статус</th><th>Код</th><th>Результат</th></tr></thead><tbody>'
        timeline = [event for event in self.events if event.get('event') in
                    ('i2c_cable', 'heater_command', 'heater_ready', 'heater_target_ack', 'heater_result', 'operator_setup', 'setup_changed', 'dut_identity', 'dut_link', 'control_handoff', 'stop', 'stop_ack', 'dut_ready', 'stop_unconfirmed')]
        outstanding = {}
        for event in self.events:
            if event.get('event') == 'i2c_cable':
                if event.get('action') == 'return_required':
                    outstanding[event['token']] = event
                elif event.get('action') == 'returned_confirmed':
                    outstanding.pop(event['token'], None)
        for event in outstanding.values():
            cable = self.by_id.get(event.get('cable'))
            html += '<p><b>Проверьте возврат кабеля: ' + display(cable.title if cable else event.get('cable')) + '.</b> Подтверждение возврата оператором ещё не записано.</p>'
        html += table + ''.join(rows[False]) + '</tbody></table>'
        html += '<details><summary>Необязательные проверки</summary>' + table + ''.join(rows[True]) + '</tbody></table></details>'
        if historical_rows:
            html += ('<details><summary>Не применяется к этой ревизии — история, без учёта в итоге</summary>'
                     '<p>GPS2 I²C4 исключён для Mini 1.2 и Mini 1.2 Vib из-за отсутствующей подтяжки SCL R20. '
                     'Архивные результаты ниже сохранены как записаны; они не оценивают исправность экземпляра '
                     'и не влияют на цвет GPS2. UART проверяется отдельно.</p>' + table + ''.join(historical_rows) + '</tbody></table></details>')
        if timeline:
            html += '<details><summary>Подготовка, связь и остановка</summary><pre>' + display(json.dumps(timeline, ensure_ascii=False, indent=2)) + '</pre></details>'
        snapshots = [event for event in self.events if event.get('event') == 'can_snapshot']
        if snapshots:
            html += '<details><summary>CAN: снимки до очистки (source 1 — драйвер, 2 — тихий DUT, 3 — отказ без чтения PSR/ECR)</summary><pre>' + display(json.dumps(snapshots, ensure_ascii=False, indent=2)) + '</pre></details>'
        html += ('<h2>Телеметрия АЦП</h2><table><thead><tr><th>Канал</th><th>Состояние</th>'
                 '<th>Вход ADC, В</th><th>Сырой код</th><th>Выборка DUT, мс</th>'
                 '<th>Отставание, мс</th><th>Служебный UART</th><th>Пропуски передачи DUT</th></tr></thead><tbody>')
        for key, adc in self.adc_telemetry().items():
            values = (ADC_CHANNELS[key], ADC_STATUS[adc['state']], adc['adc_voltage_v'], adc['adc_raw_count'],
                      adc['sample_ms'], adc['relative_lag_ms'], adc['control_uart'], adc['telemetry_tx_missed'])
            html += '<tr>' + ''.join(f'<td>{display(value)}</td>' for value in values) + '</tr>'
        html += ('</tbody></table><p>Отставание рассчитано от самой поздней записанной выборки DUT. '
                 'Счётчик пропусков относится ко всей телеметрии DUT с момента его запуска.</p>')
        html += '</html>'
        return html


class Cycle:
    def __init__(self, session, send, changed=lambda: None):
        self.session, self.send, self.changed = session, send, changed
        self.queue = []
        self.current = None
        self.pending_id = None
        self.deadline = 0
        self.awaiting = False
        self.waiting_manual = False
        self.awaiting_confirmation = False
        self.confirmation_id = None
        self.confirmation_answer = None
        self.stop_id = None
        self.stop_deadline = 0
        self.stop_problem = ''
        self.full_run = False
        self.cable = None

    @property
    def restore_pending(self):
        return bool(self.cable and self.cable['phase'] == 'restore')

    @property
    def cable_prompt(self):
        if not self.cable:
            return ''
        test = self.session.by_id[self.cable['test']].title
        other = ('GPS1 / Ser5 — длинное 10-контактное гнездо' if self.cable['other'] == 'i2c.j4'
                 else 'I²C2 — отдельное 4-контактное гнездо')
        if self.restore_pending:
            result = self.session.results[self.cable['test']]
            status = result_label(result)
            return (f'{test}: {status}. Верните кабель «{other}» в то же гнездо на проверяемой плате. '
                    'После возврата нажмите «Подключил обратно — продолжить». Возврат подтверждает оператор, программа его не обнаруживает.')
        return (f'Проверяем {test}. Временно отключите от проверяемой платы кабель «{other}». '
                f'Кабель «{test}» оставьте подключённым. Все остальные кабели остаются на месте. '
                'Нажмите «Отключил — проверить». Программа полагается на ваше подтверждение отключения.')

    def _cable_evidence(self):
        if not self.cable:
            return {}
        return dict(cable_token=self.cable['token'], connector_test=self.cable['test'],
                    parallel_cable=self.cable['other'], cable_disconnected_by_operator=self.cable['confirmed'],
                    cable_restored_by_operator=False, automatic_cable_detection=False)

    def _complete_step(self):
        if self.cable and self.cable['phase'] == 'test':
            self.session.results[self.current].evidence.update(self._cable_evidence())
            self.cable['phase'] = 'restore'
            self.session.log('i2c_cable', action='return_required', test=self.cable['test'], cable=self.cable['other'], token=self.cable['token'])
            self.pending_id = None
            self.awaiting = self.awaiting_confirmation = False
            self.waiting_manual = True
            self.changed()
        else:
            self._next()

    def restore_cable(self, token):
        if not self.restore_pending or token != self.cable['token']:
            return
        cable = self.cable
        self.session.log('i2c_cable', action='returned_confirmed', test=cable['test'], cable=cable['other'],
                         token=token, source='operator', automatic_detection=False)
        result = self.session.results[cable['test']]
        if result.evidence.get('cable_token') == token:
            result.evidence = {**result.evidence, 'cable_restored_by_operator': True}
        self.cable = None
        self.waiting_manual = False
        if self.current and not self.stop_problem:
            self._next()
        elif self.current:
            self._reset_current()
        else:
            self.changed()

    @property
    def busy(self):
        return self.current is not None

    def start(self, ids=None):
        if self.busy or self.cable or self.stop_problem or self.session.archived_telemetry is not None:
            return
        self.full_run = ids is None
        candidate_ids = self.session.by_id if self.full_run else ids
        self.queue = []
        for key in candidate_ids:
            test = self.session.by_id.get(key)
            if not test or not test.applicable or test.method == 'unavailable':
                continue
            if self.full_run and test.optional:
                self.session.set_result(key, 'skipped', detail='Необязательная проверка запускается отдельно.',
                                        origin='pc', evidence={'optional_not_run': True})
            else:
                self.queue.append(key)
        control = (self.session.dut or {}).get('control_uart')
        main = 'j7' if self.session.profile == 'v1' else 'j13'
        if control in (1, 5):
            service, spare = (main, 'j14') if control == 1 else ('j14', main)
            reserve = [f'uart.{spare}.{direction}' for direction in ('tx', 'rx')]
            if self.full_run and control == 1:
                self.queue = ['dut.identity', *reserve, *(key for key in self.queue if key != 'dut.identity' and key not in reserve)]
            elif not self.full_run and len(self.queue) == 1 and self.queue[0].startswith(f'uart.{service}.'):
                self.queue = reserve + self.queue
        self._next()

    def _next(self):
        if self.restore_pending:
            self.changed()
            return
        self.current = None
        self.pending_id = None
        self.confirmation_id = self.confirmation_answer = None
        self.awaiting = self.waiting_manual = self.awaiting_confirmation = False
        while self.queue:
            key = self.queue.pop(0)
            test = self.session.by_id[key]
            if not test.applicable:
                continue
            missing = self._missing_equipment(key)
            if missing:
                self.session.set_result(key, 'skipped', detail=f'{missing}: оператор указал отсутствие',
                                        origin='operator', evidence={'not_connected': True})
                continue
            if test.needs_dut and not self.session.dut and key != 'dut.identity':
                self.session.set_result(key, 'blocked', 1003, 'Нет идентифицированной проверяемой платы')
                continue
            self.current = key
            if self.session.profile == 'v2' and key in ('i2c.j4', 'i2c.j5'):
                self.cable = dict(test=key, other='i2c.j5' if key == 'i2c.j4' else 'i2c.j4',
                                  phase='disconnect', token=uuid.uuid4().hex, confirmed=False)
                self.waiting_manual = True
                self.session.set_result(key, 'needs_action', 9002, self.cable_prompt, origin='operator_required')
            elif test.method in ('prepare', 'manual'):
                self.waiting_manual = True
                self.session.set_result(key, 'needs_action', 9002, test.prompt, origin='operator_required')
            else:
                self._run()
            break
        self.changed()

    def _missing_equipment(self, key):
        setup = self.session.setup
        if setup.get('sd') is False and key in ('sd.rw', 'stress.combined'):
            return 'microSD'
        if setup.get('pwm') is False and key.startswith('pwm.'):
            return 'Коса PWM'
        if setup.get('rcin') is False and key.startswith('rcin.'):
            return 'Кабель RCIN'
        return ''

    def _run(self):
        test = self.session.by_id[self.current]
        self.waiting_manual = False
        self.awaiting_confirmation = False
        self.awaiting = True
        self.session.set_result(test.id, 'running', detail=test.prompt if test.method=='prepare' else 'Ожидание подтверждения команды', evidence=self._cable_evidence())
        self.pending_id = self.send('run', test=test.id, profile=self.session.profile)
        if type(self.pending_id) is not int or self.pending_id <= 0:
            self.session.set_result(test.id, 'blocked', 1005, 'Команда не отправлена тестеру')
            self.queue = []
            self.awaiting = False
            self._complete_step()
            return
        self.deadline = self.session.clock() + test.timeout_s
        self.changed()

    def continue_step(self):
        if self.current and self.waiting_manual and not self.awaiting_confirmation:
            if self.restore_pending:
                return  # A separate, deliberate return confirmation is required.
            if self.cable and self.cable['phase'] == 'disconnect':
                self.cable['confirmed'] = True
                self.cable['phase'] = 'test'
                self.session.log('i2c_cable', action='disconnected_confirmed', test=self.current, cable=self.cable['other'],
                                 token=self.cable['token'], source='operator', automatic_detection=False)
            self._run()

    def manual(self, answer):
        if answer not in ('pass', 'fail', 'skip'):
            raise ValueError('Неизвестный ответ оператора')
        if not self.current or not self.waiting_manual or not self.awaiting_confirmation:
            return
        test = self.session.by_id[self.current]
        if test.method != 'manual':
            return
        request_id = self.send('manual', test=test.id, answer=answer)
        if type(request_id) is not int or request_id <= 0:
            self._request_stop()
            self.session.set_result(test.id, 'blocked', 1005, 'Подтверждение не доставлено тестеру; повторите шаг')
            self._reset_current()
            return
        self.confirmation_id, self.confirmation_answer = request_id, answer
        self.confirmation_deadline = self.session.clock() + 3
        self.awaiting_confirmation = self.waiting_manual = False
        self.changed()

    def skip(self):
        if self.cable and self.current and self.waiting_manual:
            if self.restore_pending:
                return
            self.session.set_result(self.current, 'skipped', detail='Проверка разъёма пропущена оператором.',
                                    origin='operator', evidence={**self._cable_evidence(), 'operator_skipped': True})
            self.cable['phase'] = 'test'
            self._complete_step()
            return
        if self.current and self.waiting_manual:
            key = self.current
            if self.awaiting_confirmation:
                self._request_stop()
            self.session.set_result(key, 'skipped', 9002, 'Шаг пропущен оператором', origin='operator')
            if self.stop_problem:
                self._reset_current()
            else:
                self._next()

    def handle(self, frame):
        body = frame.body
        if frame.kind == 3 and body.get("event") == "can_snapshot":
            names = "IR PSR ECR CCCR TEST NBTP RXF0S RXF1S TXFQS TXBRP TXBTO TXBCF IE ILS ILE GPIOB_MODER GPIOB_AFRL GPIOB_OTYPER GPIOB_OSPEEDR GPIOB_PUPDR GPIOB_IDR GPIOD_MODER GPIOD_ODR GPIOD_IDR RCC_CR RCC_D2CCIP1R RCC_APB1HENR RCC_APB1HRSTR RCC_AHB1ENR CCU_CCFG GPIOA_MODER GPIOA_ODR".split()
            snapshot = dict(body)
            if isinstance(body.get('values'), list) and len(body['values']) == len(names):
                snapshot['registers'] = {key: f'0x{value:08X}' for key, value in zip(names, body['values']) if type(value) is int}
            self.session.log("can_snapshot", detail=str(snapshot), snapshot=snapshot)
            return
        if frame.kind == 2 and self.stop_id and body.get('id') == self.stop_id:
            self.session.log('stop_ack', request_id=self.stop_id, ok=body.get('ok') is True, code=body.get('code', 0))
            self.stop_id = None
            if body.get('ok') is True:
                self.stop_problem = ''
                self._next()
            else:
                self.queue.clear()
                self.stop_problem = body.get('detail') or 'Остановка не подтверждена. Нажмите «Стоп» ещё раз.'
                self.changed()
            return
        if frame.kind == 3 and body.get('event') == 'stop_unconfirmed':
            self.session.log('stop_unconfirmed', code=body.get('code', 1005))
            self.queue.clear()
            self.stop_problem = 'Остановка проверяемой платы не подтверждена. Нажмите «Стоп» ещё раз.'
            self.changed()
        if not self.current:
            return
        if self.confirmation_id and frame.kind == 2 and type(body.get('id')) is int and body['id'] == self.confirmation_id:
            if body.get('ok') is not True:
                self._request_stop()
                self.session.set_result(self.current, 'blocked', 1006, 'Тестер не принял подтверждение; повторите шаг')
            else:
                answer = self.confirmation_answer
                previous = asdict(self.session.results[self.current])
                previous.update(state='skipped' if answer == 'skip' else 'manual_passed' if answer == 'pass' else 'manual_failed',
                                code=9002 if answer == 'skip' else 0, origin='operator',
                                detail='Шаг пропущен оператором' if answer == 'skip' else 'Наблюдение оператора; подтверждение принято тестером')
                self.session.set_result(self.current, **previous)
            if self.stop_problem:
                self._reset_current()
            else:
                self._next()
            return
        if frame.kind == 2 and type(body.get('id')) is int and body.get('id') == self.pending_id and not body.get('ok', False):
            self.session.set_result(self.current, 'blocked', body.get('code', 1006), body.get('detail', 'Команда отклонена'))
            self._complete_step()
        if frame.kind == 3 and body.get('event') == 'result' and body.get('test') == self.current and type(body.get('request_id')) is int and body.get('request_id') == self.pending_id:
            state = body.get('state', 'failed')
            if not isinstance(state, str):
                return
            if state == 'passed' and (type(body.get('code', 0)) is not int or body.get('code', 0) != 0):
                raise ValueError('Успешный результат с кодом ошибки запрещён')
            if state == 'passed' and self.session.by_id[self.current].method == 'manual':
                state = 'needs_action'
                body = {**body, 'detail': self.session.by_id[self.current].prompt}
            # A manual result can only come from the explicit operator action.
            if state.startswith('manual_') or state not in TERMINAL | {'needs_action'}:
                return
            if self.cable:
                body = {**body, 'evidence': {**(body.get('evidence') or {}), **self._cable_evidence()}}
            self.session.set_result(self.current, state, body.get('code', 0), body.get('detail', ''),
                                    body.get('expected'), body.get('actual'), body.get('origin', 'tester'), body.get('duration_ms', 0),
                                    body.get('stage', ''), body.get('direction', ''), body.get('evidence'))
            if (state == 'blocked' and body.get('code') == 1005 and body.get('origin') == 'tester'
                    and body.get('detail') == 'Потеря служебной связи с проверяемой платой'):
                # The tester emits the terminal result before the link event.
                # Do not send the next physical command in this interval.
                self.queue.clear()
            if state == 'needs_action':
                if self.session.by_id[self.current].method != 'manual':
                    self.session.set_result(self.current, 'blocked', 9002, 'Нужна внешняя проверка, автоматический результат не получен')
                    self._complete_step()
                    return
                self.waiting_manual = True
                self.awaiting_confirmation = True
                self.awaiting = False
                self.deadline = self.session.clock() + 30
                self.changed()
            else:
                self._complete_step()

    def tick(self):
        if self.stop_id and self.session.clock() > self.stop_deadline:
            self.stop_id = None
            self.queue.clear()
            self.stop_problem = 'Ответ на остановку не получен. Нажмите «Стоп» ещё раз.'
            self.changed()
        if self.current and self.confirmation_id and self.session.clock() > self.confirmation_deadline:
            self._request_stop()
            self.session.set_result(self.current, 'blocked', 1006, 'Нет ответа тестера на подтверждение; повторите шаг')
            self._reset_current()
        elif self.current and (self.awaiting or self.awaiting_confirmation) and self.session.clock() > self.deadline:
            key = self.current
            self._request_stop()
            self.session.set_result(key, 'blocked', 9002 if self.awaiting_confirmation else 1006,
                                    'Окно ручной проверки истекло; повторите шаг' if self.awaiting_confirmation else 'Истёк срок проверки; результат не получен')
            self._reset_current()

    def stop(self, detail='Остановлено оператором', *, code=0, stage=''):
        self._request_stop()
        if self.current and not self.restore_pending:
            self.session.set_result(self.current, 'cancelled', code=code, detail=detail, origin='pc', stage=stage)
        self.queue = []
        self._reset_current()

    def _request_stop(self):
        request = self.send('stop')
        self.stop_id = request if type(request) is int and request > 0 else None
        self.session.log('stop', request_id=self.stop_id)
        self.stop_deadline = self.session.clock() + 3
        self.stop_problem = ('Ожидание подтверждения остановки…' if self.stop_id else
                             'Команда остановки не отправлена. Нажмите «Стоп» ещё раз.')
        if not self.stop_id:
            self.queue.clear()

    def _reset_current(self):
        if self.cable:
            if self.current:
                self.session.results[self.current].evidence.update(self._cable_evidence())
                if not self.cable['confirmed']:
                    self.session.results[self.current].evidence['not_measured'] = True
            self.cable['phase'] = 'restore'
            self.session.log('i2c_cable', action='return_required', test=self.cable['test'], cable=self.cable['other'], token=self.cable['token'])
        self.current = None
        self.pending_id = None
        self.confirmation_id = self.confirmation_answer = None
        self.awaiting = self.waiting_manual = self.awaiting_confirmation = False
        self.changed()
