"""Explicit, bounded heater control; opening the view never sends a command."""
import math
from .readiness import start_problem


class HeaterControl:
    def __init__(self, session, send, stop, busy):
        self.session, self.send, self.stop, self.other_busy = session, send, stop, busy
        self.active = False
        self.pending = None
        self.request_id = None
        self.uid = None
        self.message = 'Нагрев не запрошен. Цель 40–60 °C, предел команды 100%, окно 225 с.'

    @property
    def busy(self):
        return self.active or self.pending is not None

    def problem(self):
        s = self.session()
        if self.other_busy():
            return 'Идёт проверка или ожидается STOP: ручной нагрев не перехватывает управление.'
        if self.pending:
            return 'Дождитесь подтверждения предыдущей команды.'
        problem = start_problem(s)
        if problem:
            return problem
        if s.profile != 'v2' or any(info.get('heater_target') is not True for info in (s.tester, s.dut)):
            return 'Нужны Mini 1.2 и поддержка heater_target обеими прошивками.'
        body, fresh = s.readings('imu0', .25)
        temperature = (body or {}).get('temperature_c')
        if not fresh or type(temperature) not in (int, float) or not math.isfinite(temperature):
            return 'Нет свежей достоверной температуры IMU0 (не старше 250 мс).'
        if temperature < 0 or temperature >= 65 or not self.active and temperature > 60:
            return 'Температура вне допуска: старт 0–60 °C; защита отключает нагрев при 65 °C.'
        return ''

    def apply(self, target):
        if type(target) not in (int, float) or not math.isfinite(target) or not 40 <= target <= 60:
            self.message = 'Цель должна быть конечным числом от 40 до 60 °C.'
            return False
        problem = self.problem()
        if problem:
            self.message = problem
            return False
        s = self.session()
        request = self.send('run', test='heater.control', profile='v2', target_centi=round(target * 100))
        if type(request) is not int or request <= 0:
            self.message = 'Команда нагрева не отправлена.'
            return False
        kind = 'target' if self.active else 'start'
        self.pending = (request, kind, s.clock()+3)
        if kind == 'start':
            self.request_id, self.uid = request, (s.dut or {}).get('uid')
        self.message = f'Цель {target:.2f} °C запрошена; ожидается подтверждение DUT.'
        s.log('heater_command', request_id=request, action=kind, target_c=target, dut_uid=self.uid, max_duty_percent=100, cutoff_c=65, duration_ms=225000)
        return True

    def off(self):
        self.session().log('heater_command', action='off')
        self.active, self.pending = False, None
        self.message = 'Запрошен STOP; фактическое состояние смотрите в свежей телеметрии.'
        self.stop()

    def disconnected(self):
        self.active, self.pending, self.request_id, self.uid = False, None, None, None
        self.message = 'Связь отсутствует; нагрев повторно не включается автоматически. Состояние неизвестно.'

    def handle(self, frame):
        b, s = frame.body, self.session()
        if b.get('event') in ('dut_link', 'link') and (b.get('connected') is False or b.get('dut_connected') is False):
            if self.busy:
                self.off()
            return
        if frame.kind == 2 and self.pending and b.get('id') == self.pending[0]:
            if b.get('ok') is not True:
                self.message = 'Команда отклонена: ' + str(b.get('detail') or b.get('code'))
                if self.pending[1] == 'start':
                    self.active = False
                self.pending = None
            elif self.pending[1] == 'target':
                s.log('heater_target_ack', request_id=b['id'])
                self.message = 'Изменение цели подтверждено DUT; фактическая цель и duty — в телеметрии.'
                self.pending = None
        if (b.get('event') == 'heater_ready' and b.get('request_id') == self.request_id
                and b.get('dut_uid') == self.uid and self.pending and self.pending[1] == 'start'):
            self.active, self.pending = True, None
            self.message = 'DUT подтвердил регулируемый нагрев. Смена цели не продлевает окно 225 с.'
            s.log('heater_ready', **{k:v for k,v in b.items() if k != 'event'})
        if b.get('event') == 'result' and b.get('test') == 'heater.control' and b.get('request_id') == self.request_id:
            self.active, self.pending = False, None
            self.message = str(b.get('detail') or 'Ручной нагрев завершён; проверьте телеметрию.')
            s.log('heater_result', **{k:v for k,v in b.items() if k != 'event'})

    def tick(self):
        if self.pending and self.session().clock() > self.pending[2]:
            self.off()
            self.message = 'Подтверждение нагрева не получено; запрошен безопасный STOP.'
        elif self.active:
            s = self.session()
            body, fresh = s.readings('imu0', .25)
            temperature = (body or {}).get('temperature_c')
            if ((s.dut or {}).get('uid') != self.uid or not fresh or type(temperature) not in (int,float)
                    or not math.isfinite(temperature) or not 0 <= temperature < 65):
                self.off()
                self.message = 'Утрачена достоверная температура/идентичность DUT; запрошен STOP.'
