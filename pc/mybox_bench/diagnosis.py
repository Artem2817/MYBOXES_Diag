"""Explain measured failures without guessing which component is defective."""
from functools import lru_cache
import json
from pathlib import Path
import sys


@lru_cache(maxsize=1)
def error_catalog():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
    path = base / 'config/bench/error-catalog.ru.json'
    if not path.exists():
        return {}
    return {int(x['code']): x for x in json.loads(path.read_text(encoding='utf-8'))['codes']}


def explain(test, result, profile):
    code = error_catalog().get(result.code, {}) if result.code else {}
    key = test.id
    node = test.title
    checks = []
    if key.startswith('uart.'):
        port = key.split('.')[1].upper()
        node = f'UART {port} · {test.title}'
        checks = [f'{port}: контакт 2 → контакт 3 другой платы; 3 → 2. Проверьте оба направления и общий GND.',
                  'Для RTS/CTS J13/J7: 5↔4 и 4↔5.',
                  'Для проверки J14 нужна уже проверенная резервная служебная связь J13.']
    elif key.startswith('can.'):
        number = key.split('.')[1]
        port = 'J16' if number == '1' else 'J17'
        node = f'CAN{number} · {port}'
        checks = [f'{port}: 2↔2 CANH, 3↔3 CANL, 4↔4 GND. CAN1 и CAN2 не объединять.',
                  'Проверьте согласование на двух концах и питание CAN-трансиверов.']
    elif key.startswith('i2c.'):
        port = key.split('.')[1].upper()
        node = f'I²C · {port}'
        pins = '2↔2 SCL, 3↔3 SDA' if port == 'J5' else '4↔4 SCL, 5↔5 SDA'
        checks = [f'{port}: {pins}, общий GND.',
                  'Подключите только одну внешнюю пару I²C. Остальные пары SCL/SDA отключите.']
    elif key.startswith('pwm.'):
        number = int(key.split('.')[1])
        pin = 16-number if profile == 'v1' else 15-number
        node = f'PWM{number} · плата J10/{pin}'
        checks = [f'Проверьте сигнал платы J10/{pin} и общий GND ряда J8.',
                  'PWM14 V1 измеряется осциллографом: 50 Гц, 1500 мкс.' if number == 14
                  else f'Этот сигнал должен приходить на J10/{15-number} тестера.']
    elif key.startswith('rcin.'):
        checks = ['Проверьте RCIN J10/1↔J10/1 и общий GND; внешние приёмники на время теста отключите.']
    elif key.startswith(('imu.', 'baro.')):
        checks = ['Проверьте питание и пайку указанного датчика, затем свежесть данных на вкладке «Датчики и ADC».']
    elif key == 'sd.rw':
        checks = ['Проверьте наличие и контакт тестовой SD-карты.',
                  'Проверьте файловую систему и свободное место; повторите с заведомо исправной картой.']
    elif key.startswith('heater.'):
        checks = ['Проверьте внешнее питание и установку резисторов нагрева.',
                  'Проверьте свежую температуру IMU1 для V2 Vib, IMU0 для V2.',
                  'Ток измеряйте при отключённом USB проверяемой платы. После защиты сначала устраните её причину.']
    elif key.startswith('osd.'):
        checks = ['Проверьте питание и пайку OSD. Для видео: камера → J3/2, монитор ← J2/2, земля — контакт 3.',
                  'Нужен рабочий входной видеосигнал; рисунок и живое видео подтверждает оператор.']
    elif key.startswith(('led.', 'buzzer.', 'safety.')):
        checks = ['Проверьте штатный аксессуар и его подключение на проверяемой плате; к тестеру его не подключают.',
                  test.prompt or 'Повторите шаг и наблюдение.']
    elif key.startswith(('usb.', 'swd.')):
        checks = ['Проверьте отдельный USB-кабель/программатор проверяемой платы и его драйвер.', test.prompt]
    else:
        checks = ['Проверьте условия указанного шага и повторите его.']

    # A missing control reply must not be presented as a proven sensor/port defect.
    if result.code in (1001, 1007):
        checks.insert(0, 'Сверьте выбранную ревизию, роль и совместимость диагностических прошивок в «Подготовке».')
    elif result.code in (1003, 1004, 1005, 1008):
        checks.insert(0, 'Восстановите питание платы, общий GND и служебные TX↔RX J14/J13; дождитесь идентификации.')
    elif result.code == 1006:
        checks.insert(0, 'Результат не получен или команда не подтверждена. Проверьте журнал и служебную связь J14/J13.')
    elif result.code in (1010, 1011):
        checks = ['Восстановите USB-связь ПК с V2-тестером, проверьте кабель, COM-порт и питание тестера.',
                  'Нажмите «Подключить», дождитесь идентификации устройств и повторите проверку.']

    problem = result.state in ('failed', 'manual_failed', 'blocked', 'cancelled')
    if result.state == 'manual_failed':
        summary = 'Оператор не подтвердил ожидаемое поведение'
    elif result.code:
        summary = code.get('message_ru', f'Неизвестный код {result.code}; сохранены исходные данные устройства')
    else:
        summary = ''
    return dict(node=node, summary=summary, observed=result.detail,
                checks=checks if problem else [],
                limitation=('Проверка узла прервана из-за связи с тестером; неисправность этого узла не установлена.' if result.code in (1010,1011)
                            else 'Отсутствие ответа само по себе не определяет неисправную деталь. Проверьте кабель, питание и обмен.') if problem else '',
                symbol=code.get('symbol', ''), retry=f'Повторить: {node}')


def recovery_text(test, result, profile):
    info = explain(test, result, profile)
    parts = [info['node'], info['summary'], 'Наблюдение: ' + info['observed'] if info['observed'] else '']
    if info['checks']:
        parts += ['Что проверить:'] + [f'{i}. {value}' for i, value in enumerate(info['checks'], 1)]
        parts += [info['limitation']]
    return '\n'.join(x for x in parts if x)
