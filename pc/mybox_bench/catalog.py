"""Explicit coverage: unavailable and manual steps remain visible."""
from dataclasses import dataclass

from .labels import MINI12_I2C4_SCL, can_label, direction_label, i2c_label, uart_label

PROFILES = {'v1': 'Mini 1.1', 'v2': 'Mini 1.2', 'v2_vib': 'Mini 1.2 Vib'}
RUN_PROFILES = ('v2', 'v2_vib')
PENDING_MODELS = ('Mini 1.3', 'Mini 1.3 Vib')
TESTER_LABEL = 'Тестер на Mini 1.2'
OPTIONAL_TEST_IDS = frozenset({
    'heater.current', 'swd.external', 'usb.dut', 'tester.usb',
    'buzzer.audio', 'safety.button', 'safety.led',
})


@dataclass(frozen=True)
class Test:
    id: str
    title: str
    group: str
    method: str = 'automatic'
    needs_dut: bool = True
    timeout_s: float = 12
    prompt: str = ''
    applicable: bool = True

    @property
    def optional(self):
        return self.id in OPTIONAL_TEST_IDS


def tests_for(profile):
    if profile not in PROFILES:
        raise ValueError('Unknown profile')
    tests = [Test('tester.usb', 'Связь ПК с тестером', 'Стенд', needs_dut=False),
             Test('dut.identity', 'Идентификация проверяемой платы', 'Стенд')]
    for port in ('j13', 'j7', 'j4', 'j11', 'j14'):
        title = uart_label(port, profile)
        tests += [Test(f'uart.{port}.tx', f'{title}: {direction_label("tester_to_dut")}', 'UART'),
                  Test(f'uart.{port}.rx', f'{title}: {direction_label("dut_to_tester")}', 'UART')]
        if port in ('j13', 'j7'):
            tests.append(Test(f'uart.{port}.flow', f'{title}: RTS/CTS', 'UART'))
    tests += [Test(f'can.{n}', f'{can_label(n, profile)}: двусторонний обмен', 'CAN') for n in (1, 2)]
    tests += [Test(f'pwm.{n}', f'PWM{n}: импульсы и период', 'Выходы') for n in range(1, 14)]
    if profile == 'v1':
        tests.append(Test('pwm.14.manual', 'PWM14: внешнее измерение', 'Выходы', 'manual',
                          prompt='Измерьте выход PWM14 на гребёнке PWM полётника осциллографом и подтвердите результат.'))
    tests += [Test('rcin.ppm', 'RCIN: известные каналы PPM', 'RCIN'),
              Test('rcin.sbus', 'RCIN: кадры SBUS', 'RCIN', 'unavailable', prompt='SBUS пока не реализован; в этот прогон не входит.'),
              Test('rcin.loss', 'RCIN: потеря сигнала', 'RCIN')]
    for port in (('j4', 'j5', 'j11') if profile == 'v2' else ('j5', 'j4', 'j11')):
        title = i2c_label(port)
        applicable = not (profile in ('v2', 'v2_vib') and port == 'j11')
        if not applicable:
            prompt = ('GPS2 I²C4 не проверяется на Mini 1.2 и Mini 1.2 Vib: в штатной сборке отсутствует '
                      'подтяжка SCL R20. Это ограничение ревизии, не ошибка экземпляра. UART GPS2 проверяется отдельно.')
        elif profile == 'v2':
            prompt = f'{title}: следуйте подсказке отключения и возврата одного кабеля.'
        else:
            prompt = f'{title}. Подключите только эту пару SCL/SDA. Остальные внешние пары I²C отключите. UART и GND можно оставить.'
        tests.append(Test(f'i2c.{port}', title, 'I²C', 'prepare', prompt=prompt, applicable=applicable))
    for n in range(2 if profile == 'v2_vib' else 1):
        for kind, title in [('identity', 'ID и конфигурация'), ('stream', 'новые измерения'), ('selftest', 'встроенный self-test')]:
            tests.append(Test(f'imu.{n}.{kind}', f'IMU{n}: {title}', 'Датчики'))
        for kind, title in [('identity', 'ID и коэффициенты'), ('stream', 'новые измерения')]:
            tests.append(Test(f'baro.{n}.{kind}', f'Барометр {n}: {title}', 'Датчики'))
    tests += [Test('sd.rw', 'microSD: запись, чтение и сравнение', 'Память', timeout_s=20),
              Test('flash.read', 'Flash: контроль содержимого', 'Память'),
              Test('ram.scratch', 'RAM: выделенный тестовый участок', 'Память'),
              Test('osd.register', 'OSD: обмен и регистры', 'OSD'),
              Test('osd.video', 'OSD: живое видео и рисунок', 'OSD', 'manual',
                   prompt='Камера → CAM, VTX → экран. Проверьте живое видео и изменяющийся рисунок MYBOX.')]
    if profile != 'v1':
        tests += [Test('heater.warmup', 'Подогрев: прогрев и регулирование', 'Подогрев', timeout_s=240),
                  Test('heater.current', 'Подогрев: изменение тока', 'Подогрев', 'manual',
                       prompt='Сверьте потребление на блоке питания при выключенном и включённом нагреве. USB проверяемой платы должен быть отключён.'),
                  Test('heater.off', 'Подогрев: отключение', 'Подогрев')]
    for id_, title, prompt in [('led.visual', 'LED', 'Проверьте мигание LED проверяемой платы.'),
                                ('buzzer.audio', 'Зуммер', 'Подключите штатный зуммер и проверьте звук.'),
                                ('safety.button', 'Кнопка safety', 'Нажмите и отпустите кнопку safety.'),
                                ('safety.led', 'LED safety', 'Проверьте световой рисунок LED safety.')]:
        tests.append(Test(id_, title, 'Индикация', 'prepare' if id_=='safety.button' else 'manual',
                          timeout_s=35 if id_=='safety.button' else 12,
                          prompt='После «Продолжить» нажмите и отпустите кнопку safety.' if id_=='safety.button' else prompt))
    tests += [Test('stress.combined', 'Совместная работа датчиков, SD и связи', 'Общий прогон', timeout_s=45),
              Test('dshot.capture', 'DShot: измерение кадров', 'Выходы', 'unavailable', prompt='DShot пока не реализован; в этот прогон не входит.'),
              Test('usb.dut', 'USB проверяемой платы', 'Сервис', 'manual',
                   prompt='Подключите USB проверяемой платы к ПК. Проверьте идентификацию и обмен; ток нагрева сейчас не оценивается.'),
              Test('swd.external', 'SWD и режим загрузки', 'Сервис', 'manual',
                   prompt='Проверьте связь программатора с MCU и вход в режим загрузки. Этот шаг требует внешнего программатора.')]
    return tests
