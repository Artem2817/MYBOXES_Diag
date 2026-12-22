"""Run state and audit trail, independent of Qt and the serial port."""
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html import escape
import json
from pathlib import Path
import time
import uuid

from . import VERSION
from .catalog import tests_for
from .diagnosis import explain, recovery_text
from .labels import direction_label

TERMINAL = {'passed', 'failed', 'blocked', 'not_tested', 'skipped', 'manual_passed', 'manual_failed', 'unavailable', 'cancelled'}
LABELS = {'not_tested': 'Не проверено', 'running': 'Проверяется', 'passed': 'Проверено',
          'failed': 'Ошибка', 'blocked': 'Нет условий', 'needs_action': 'Нужно действие',
          'manual_passed': 'Подтверждено оператором', 'manual_failed': 'Отклонено оператором',
          'unavailable': 'Недоступно', 'cancelled': 'Остановлено', 'skipped': 'Пропущено'}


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
        self.configure(profile)

    def configure(self, profile, *, keep_dut=False):
        if not keep_dut:
            self.dut = None
        self.profile = profile
        self.tests = tests_for(profile)
        self.by_id = {t.id: t for t in self.tests}
        self.results = {t.id: Result() for t in self.tests}
        for test in self.tests:
            if test.method == 'unavailable':
                self.results[test.id] = Result(state='unavailable', code=9002, detail=test.prompt, origin='catalog')
        self.session_id = uuid.uuid4().hex
        self.created = datetime.now(timezone.utc).isoformat()
        self.events = []
        self.telemetry = {}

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
        self.results[test_id] = Result(state, int(code), str(detail), expected, actual, origin, int(duration_ms), str(stage), str(direction), evidence or {})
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

    def totals(self):
        counts = {state: 0 for state in LABELS}
        for result in self.results.values():
            counts[result.state] += 1
        counts['done'] = sum(v for k, v in counts.items() if k not in ('not_tested', 'running', 'needs_action', 'unavailable'))
        return counts

    def report(self):
        return {'schema': 1, 'version': VERSION, 'scope': self.scope, 'session_id': self.session_id,
                'created': self.created, 'profile': self.profile, 'tester': self.tester, 'dut': self.dut,
                'results': {k: asdict(v) for k, v in self.results.items()}, 'summary': self.totals(),
                'diagnostics': {test.id: explain(test, self.results[test.id], self.profile) for test in self.tests
                                if self.results[test.id].state in ('failed', 'manual_failed', 'blocked', 'cancelled')},
                'telemetry': {k: v['body'] for k, v in self.telemetry.items()}, 'events': self.events,
                'adc_scope': 'live_voltage_only_no_automatic_verdict'}

    def save(self, parent):
        dest = Path(parent) / self.session_id
        dest.mkdir(parents=True, exist_ok=True)
        report = self.report()
        (dest / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
        (dest / 'report.html').write_text(self.html_report(), encoding='utf-8')
        return dest

    def html_report(self):
        rows = []
        for test in self.tests:
            r = self.results[test.id]
            rows.append('<tr>' + ''.join('<td>' + escape(str(x)) + '</td>' for x in
                        (test.title, LABELS[r.state], r.code or '—', recovery_text(test, r, self.profile), r.expected, r.actual, r.origin,
                         r.stage, direction_label(r.direction), json.dumps(r.evidence, ensure_ascii=False))) + '</tr>')
        title = 'MYBOX DIAG · ' + str((self.dut or {}).get('uid', 'Плата не идентифицирована'))
        html = '<!doctype html><html lang="ru"><meta charset="utf-8"><title>' + escape(title) + '</title>'
        html += '<style>body{font:15px system-ui;margin:32px;color:#17202b}table{border-collapse:collapse;width:100%}td,th{border:1px solid #cbd5df;padding:9px;text-align:left;white-space:pre-wrap}th{background:#e9eef4}</style>'
        html += '<h1>' + escape(title) + '</h1><p>Область: ' + escape(self.scope) + '. ADC — только показания напряжений.</p>'
        counts = self.totals()
        html += '<p>Проверено: %s; подтверждено оператором: %s; ошибок: %s; нет условий: %s; пропущено: %s; недоступно: %s.</p>' % (counts['passed'], counts['manual_passed'], counts['failed']+counts['manual_failed'], counts['blocked'], counts['skipped'], counts['unavailable'])
        html += '<p>Сеанс: ' + escape(self.session_id) + '</p><table><tr><th>Проверка</th><th>Статус</th><th>Код</th><th>Подробности</th><th>Ожидалось</th><th>Получено</th><th>Источник</th><th>Этап</th><th>Направление</th><th>Измерения</th></tr>'
        html += ''.join(rows) + '</table></html>'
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

    @property
    def busy(self):
        return self.current is not None

    def start(self, ids=None):
        if self.busy:
            return
        self.queue = [key for key in (ids or self.session.by_id) if self.session.by_id[key].method != 'unavailable']
        self._next()

    def _next(self):
        self.current = None
        self.pending_id = None
        self.confirmation_id = self.confirmation_answer = None
        self.awaiting = self.waiting_manual = self.awaiting_confirmation = False
        while self.queue:
            key = self.queue.pop(0)
            test = self.session.by_id[key]
            if test.needs_dut and not self.session.dut and key != 'dut.identity':
                self.session.set_result(key, 'blocked', 1003, 'Нет идентифицированной проверяемой платы')
                continue
            self.current = key
            if test.method in ('prepare', 'manual'):
                self.waiting_manual = True
                self.session.set_result(key, 'needs_action', 9002, test.prompt, origin='operator_required')
            else:
                self._run()
            break
        self.changed()

    def _run(self):
        test = self.session.by_id[self.current]
        self.waiting_manual = False
        self.awaiting_confirmation = False
        self.awaiting = True
        self.session.set_result(test.id, 'running', detail=test.prompt if test.method=='prepare' else 'Ожидание подтверждения команды')
        self.pending_id = self.send('run', test=test.id, profile=self.session.profile)
        if type(self.pending_id) is not int or self.pending_id <= 0:
            self.session.set_result(test.id, 'blocked', 1005, 'Команда не отправлена тестеру')
            self.queue = []
            self.current = self.pending_id = None
            self.awaiting = False
            self.changed()
            return
        self.deadline = self.session.clock() + test.timeout_s
        self.changed()

    def continue_step(self):
        if self.current and self.waiting_manual and not self.awaiting_confirmation:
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
            self.send('stop')
            self.session.set_result(test.id, 'blocked', 1005, 'Подтверждение не доставлено тестеру; повторите шаг')
            self._next()
            return
        self.confirmation_id, self.confirmation_answer = request_id, answer
        self.confirmation_deadline = self.session.clock() + 3
        self.awaiting_confirmation = self.waiting_manual = False
        self.changed()

    def skip(self):
        if self.current and self.waiting_manual:
            key = self.current
            self.send('stop')
            self.session.set_result(key, 'skipped', 9002, 'Шаг пропущен оператором', origin='operator')
            self._next()

    def handle(self, frame):
        body = frame.body
        if not self.current:
            return
        if self.confirmation_id and frame.kind == 2 and type(body.get('id')) is int and body['id'] == self.confirmation_id:
            if body.get('ok') is not True:
                self.send('stop')
                self.session.set_result(self.current, 'blocked', 1006, 'Тестер не принял подтверждение; повторите шаг')
            else:
                answer = self.confirmation_answer
                previous = asdict(self.session.results[self.current])
                previous.update(state='skipped' if answer == 'skip' else 'manual_passed' if answer == 'pass' else 'manual_failed',
                                code=9002 if answer == 'skip' else 0, origin='operator',
                                detail='Шаг пропущен оператором' if answer == 'skip' else 'Наблюдение оператора; подтверждение принято тестером')
                self.session.set_result(self.current, **previous)
            self._next()
            return
        if frame.kind == 2 and type(body.get('id')) is int and body.get('id') == self.pending_id and not body.get('ok', False):
            self.session.set_result(self.current, 'blocked', body.get('code', 1006), body.get('detail', 'Команда отклонена'))
            self._next()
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
            self.session.set_result(self.current, state, body.get('code', 0), body.get('detail', ''),
                                    body.get('expected'), body.get('actual'), body.get('origin', 'tester'), body.get('duration_ms', 0),
                                    body.get('stage', ''), body.get('direction', ''), body.get('evidence'))
            if state == 'needs_action':
                if self.session.by_id[self.current].method != 'manual':
                    self.session.set_result(self.current, 'blocked', 9002, 'Нужна внешняя проверка, автоматический результат не получен')
                    self._next()
                    return
                self.waiting_manual = True
                self.awaiting_confirmation = True
                self.awaiting = False
                self.deadline = self.session.clock() + 30
                self.changed()
            else:
                self._next()

    def tick(self):
        if self.current and self.confirmation_id and self.session.clock() > self.confirmation_deadline:
            self.send('stop')
            self.session.set_result(self.current, 'blocked', 1006, 'Нет ответа тестера на подтверждение; повторите шаг')
            self._next()
        elif self.current and (self.awaiting or self.awaiting_confirmation) and self.session.clock() > self.deadline:
            key = self.current
            self.send('stop')
            self.session.set_result(key, 'blocked', 9002 if self.awaiting_confirmation else 1006,
                                    'Окно ручной проверки истекло; повторите шаг' if self.awaiting_confirmation else 'Истёк срок проверки; результат не получен')
            self._next()

    def stop(self, detail='Остановлено оператором', *, code=0, stage=''):
        self.send('stop')
        if self.current:
            self.session.set_result(self.current, 'cancelled', code=code, detail=detail, origin='pc', stage=stage)
        self.queue = []
        self.current = None
        self.pending_id = None
        self.confirmation_id = self.confirmation_answer = None
        self.awaiting = self.waiting_manual = self.awaiting_confirmation = False
        self.changed()
