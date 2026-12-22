"""Explain measured failures without guessing which component is defective."""
from functools import lru_cache
import json
from pathlib import Path
import sys

from .labels import GPS2_I2C_NOTE, RCIN_LABEL, can_label, i2c_label, locator, service_ports, uart_label


@lru_cache(maxsize=1)
def error_catalog():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
    path = base / 'config/bench/error-catalog.ru.json'
    if not path.exists():
        return {}
    return {int(x['code']): x for x in json.loads(path.read_text(encoding='utf-8'))['codes']}


def handoff_block(test, result, profile):
    """Firmware 0.3.5 uses code 1005 for both refusal and actual loss of link."""
    expected_port = {'j13': 1, 'j14': 5}.get(test.id.split('.')[1]) if test.id.startswith('uart.') else None
    if (expected_port is None or result.state != 'blocked' or result.code != 1005
            or result.detail != 'Сначала проверьте оба направления другого служебного UART'
            or result.evidence.get('port') != expected_port or result.evidence.get('control_uart') != expected_port):
        return ''
    active, spare = ('j13', 'j14') if expected_port == 1 else ('j14', 'j13')
    return (f'{uart_label(active, profile)} сейчас используется для служебной связи. '
            f'Для переноса проверьте {uart_label(spare, profile)} в обе стороны.')


def explain(test, result, profile):
    code = error_catalog().get(result.code, {}) if result.code else {}
    key = test.id
    node = test.title
    checks = []
    if key.startswith('uart.'):
        port = key.split('.')[1]
        node = uart_label(port, profile)
        place = locator(port, profile)
        if place:
            node += ' — ' + place
        checks = [f'{node}: контакт 2 → контакт 3 другой платы, 3 → 2. Проверьте общий GND.']
        if port in ('j13', 'j7'):
            checks.append('Для RTS/CTS: контакты 5↔4 и 4↔5.')
    elif key.startswith('can.'):
        number = key.split('.')[1]
        node = can_label(number, profile)
        checks = [f'{node}: 2↔2 CANH, 3↔3 CANL, 4↔4 GND. CAN1 и CAN2 не объединять.',
                  'Проверьте согласование на двух концах и питание CAN-трансиверов.']
    elif key.startswith('i2c.'):
        port = key.split('.')[1]
        node = i2c_label(port)
        pins = '2↔2 SCL, 3↔3 SDA' if port == 'j5' else '4↔4 SCL, 5↔5 SDA'
        checks = [f'{node}: {pins}, общий GND.',
                  'Подключите только одну внешнюю пару I²C. Остальные пары SCL/SDA отключите.']
        if port == 'j11' and profile in ('v2', 'v2_vib'):
            checks.insert(0, GPS2_I2C_NOTE)
    elif key.startswith('pwm.'):
        number = int(key.split('.')[1])
        pin = 16-number if profile == 'v1' else 15-number
        node = f'PWM{number} — сигнальный ряд гребёнки PWM'
        checks = ([f'Измерьте выход PWM14 полётника осциллографом (J10/{pin}): 50 Гц, 1500 мкс.']
                  if number == 14 else
                  [f'Полётник → тестер: сигнал PWM{number} и общий GND. Осмотрите жгут PWM.',
                   f'По схеме: J10/{pin} полётника → J10/{15-number} тестера, земля J8.'])
    elif key.startswith('rcin.'):
        node = RCIN_LABEL
        checks = ['Тестер → полётник: соедините RCIN обеих гребёнок и общий GND. Отключите внешний приёмник.']
    elif key.startswith(('imu.', 'baro.')):
        checks = ['Проверьте питание и пайку указанного датчика, затем свежесть данных на вкладке «Датчики и ADC».']
    elif key == 'sd.rw':
        checks = ['Убедитесь, что тестовая карта вставлена в слот microSD.',
                  'Проверьте файловую систему и свободное место; повторите с заведомо исправной картой.']
    elif key.startswith('heater.'):
        checks = ['Проверьте внешнее питание и установку резисторов нагрева.',
                  'Проверьте свежую температуру IMU1 для V2 Vib, IMU0 для V2.',
                  'Ток измеряйте при отключённом USB проверяемой платы. После защиты сначала устраните её причину.']
    elif key.startswith('osd.'):
        checks = ['Проверьте питание и пайку OSD. Камера → CAM, VTX → монитор; сигнальная земля — контакт 3.',
                  'Нужен рабочий входной видеосигнал; рисунок и живое видео подтверждает оператор.']
    elif key.startswith(('led.', 'buzzer.', 'safety.')):
        checks = ['Проверьте штатный аксессуар и его подключение на проверяемой плате; к тестеру его не подключают.',
                  test.prompt or 'Повторите шаг и наблюдение.']
    elif key.startswith(('usb.', 'swd.')):
        checks = ['Проверьте отдельный USB-кабель/программатор проверяемой платы и его драйвер.', test.prompt]
    else:
        checks = ['Проверьте условия указанного шага и повторите его.']

    # A missing control reply must not be presented as a proven sensor/port defect.
    transfer_note = handoff_block(test, result, profile)
    if transfer_note:
        checks.insert(0, transfer_note)
    elif result.code in (1001, 1007):
        checks.insert(0, 'Сверьте выбранную ревизию, роль и совместимость диагностических прошивок в «Подготовке».')
    elif result.code in (1003, 1004, 1005, 1008):
        checks.insert(0, f'Восстановите питание и общий GND. Проверьте служебные порты {service_ports(profile)} и дождитесь идентификации.')
    elif result.code == 1006:
        checks.insert(0, f'Результат не получен или команда не подтверждена. Проверьте журнал и служебную связь ({service_ports(profile)}).')
    elif result.code in (1010, 1011):
        checks = ['Восстановите USB-связь ПК с V2-тестером, проверьте кабель, COM-порт и питание тестера.',
                  'Нажмите «Подключить», дождитесь идентификации устройств и повторите проверку.']

    problem = result.state in ('failed', 'manual_failed', 'blocked', 'cancelled')
    if result.state == 'manual_failed':
        summary = 'Оператор не подтвердил ожидаемое поведение'
    elif transfer_note:
        summary = 'Перенос служебной связи заблокирован'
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
