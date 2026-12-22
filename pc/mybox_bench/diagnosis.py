"""Explain measured failures without guessing which component is defective."""
from functools import lru_cache
import json
from pathlib import Path
import sys

from .labels import GPS2_I2C_NOTE, MINI12_I2C4_SCL, RCIN_LABEL, can_label, direction_label, i2c_label, locator, service_ports, uart_label


@lru_cache(maxsize=1)
def error_catalog():
    base = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
    path = base / 'config/bench/error-catalog.ru.json'
    if not path.exists():
        return {}
    return {int(x['code']): x for x in json.loads(path.read_text(encoding='utf-8'))['codes']}


def handoff_block(test, result, profile):
    """Firmware 0.3.5 uses code 1005 for both refusal and actual loss of link."""
    main = 'j7' if profile == 'v1' else 'j13'
    expected_port = {main: 1, 'j14': 5}.get(test.id.split('.')[1]) if test.id.startswith('uart.') else None
    if (expected_port is None or result.state != 'blocked' or result.code != 1005
            or result.detail != 'Сначала проверьте оба направления другого служебного UART'
            or result.evidence.get('port') != expected_port or result.evidence.get('control_uart') != expected_port):
        return ''
    active, spare = (main, 'j14') if expected_port == 1 else ('j14', main)
    return (f'{uart_label(active, profile)} сейчас используется для служебной связи. '
            f'Для переноса проверьте {uart_label(spare, profile)} в обе стороны.')


def recorded_actual(test, result):
    parts = [str(result.actual)] if result.actual not in (None, '') else []
    if not test.id.startswith('can.'):
        return ' '.join(parts)
    if result.state not in ('passed', 'failed', 'blocked', 'cancelled'):
        return ' '.join(parts)
    values = result.evidence
    ready = values.get('peer_ready')
    if ready is True:
        parts.append('DUT подтвердил подготовку по служебной линии.')
    if result.stage == 'prepare' and ready is not True:
        parts.append('Измерение CAN не подтверждено на этапе подготовки.')
    if result.stage == 'can_echo':
        before, after = values.get('can_errors_before'), values.get('can_errors_after')
        delta, replies = values.get('can_errors'), values.get('can_replies')
        if type(before) is int and type(after) is int:
            parts.append(f'Суммарный счётчик HAL тестера: {before} → {after}.')
        elif type(delta) is int:
            parts.append(f'Изменение суммарного счётчика HAL тестера: {delta:+d}.')
        if type(replies) is int:
            parts.append(f'Подтверждённые эхо текущей попытки на тестере: {replies}.')
    rx, tx = values.get('can_dut_rx'), values.get('can_dut_tx')
    communicated = values.get('can_dut_observed')
    # Legacy firmware filled these fields only after a report with >=3 RX and TX on the DUT.
    if (type(rx) is int and type(tx) is int and
            (communicated is True or communicated is None and rx >= 3 and tx >= 3)):
        parts.append(f'DUT сообщил RX {rx}, подтверждённый TX {tx}.')
    else:
        parts.append('Отчёт со счётчиками DUT не получен.')
    for label, key in (('Тестер', 'can_tester_trace'), ('DUT', 'can_dut_trace')):
        trace = values.get(key)
        if not isinstance(trace, dict):
            continue
        sends = trace.get('sends')
        if type(sends) is int and sends >= 0:
            parts.append(f'{label} · попыток send: {sends}.')
            if sends:
                status = {1: 'кадр принят в очередь', 2: 'очередь заполнена', 3: 'команда отклонена'}.get(trace.get('first_send'))
                if status:
                    writable = 'доступен' if trace.get('first_tx_available') else 'недоступен'
                    parts.append(f'{label} · первый send: {status}. TX при select {writable}.')
        if trace.get('silent_pin') in (0, 1):
            parts.append(f'{label} · GPIO SILENT при снимке: {trace["silent_pin"]}.')
        event = trace.get('event')
        if isinstance(event, dict):
            lec = event.get('lec')
            kind = {1: 'stuff', 2: 'form', 3: 'ACK', 4: 'bit 1', 5: 'bit 0', 6: 'CRC'}.get(lec)
            if kind:
                parts.append(f'{label} · LEC при первой выборке HAL: {lec} ({kind}).')
            else:
                parts.append(f'{label} · уточняющий LEC отсутствует (код {lec}).')
            parts.append(f'{label} · TEC {event.get("tec")}, REC {event.get("rec")}, CEL {event.get("cel")}.')
            if type(event.get('cel')) is int and event['cel'] > 1:
                parts.append('К этому снимку контроллер учёл несколько событий. LEC относится к последнему из них.')
        else:
            parts.append(f'{label} · FDCAN не передал событие CEL для этой попытки.')
    observations = values.get('fdcan')
    if isinstance(observations, dict):
        for role, label in (('tester','Тестер'), ('dut','DUT')):
            trace = observations.get(role)
            if isinstance(trace, dict):
                count = (trace.get('counters') or {}).get('hardware_fifo_frames', 'нет захвата')
                parts.append(f'{label} · кадров из аппаратного FIFO: {count}.')
                ready = trace.get('ready') or {}
                proof = ready.get('backend_proof')
                if proof:
                    signature = 'подтверждены регистрами' if proof['ready_signature_match'] else 'есть расхождение регистров'
                    parts.append(f'{label} · Classic CAN / HSE 8 МГц: {signature}.')
            else:
                parts.append(f'{label} · аппаратная трасса не получена.')
    return ' '.join(parts)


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
        checks = [f'{node}: {pins}, общий GND.']
        if result.evidence.get('shared_i2c2'):
            checks.append('Параллельные GPS1 и I²C2 проверялись общей шиной. Чтобы различить ветви, оставьте одну из них.')
        if port == 'j11' and profile == 'v2':
            checks.insert(0, GPS2_I2C_NOTE + ' ' + MINI12_I2C4_SCL)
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
    elif key == 'sd.rw' or key == 'stress.combined' and 3301 <= result.code <= 3305:
        checks = ['Убедитесь, что тестовая карта вставлена в слот microSD.',
                  'Проверьте файловую систему и свободное место; повторите с заведомо исправной картой.']
    elif key.startswith('heater.'):
        checks = ['Проверьте внешнее питание и установку резисторов нагрева.',
                  'Проверьте свежую температуру IMU1 для Mini 1.2 Vib, IMU0 для Mini 1.2.']
        if key == 'heater.current':
            checks.append('Ток измеряйте при отключённом USB проверяемой платы.')
    elif key.startswith('osd.'):
        checks = ['Проверьте питание и пайку OSD. Камера → CAM, VTX → монитор; сигнальная земля — контакт 3.',
                  'Нужен рабочий входной видеосигнал; рисунок и живое видео подтверждает оператор.']
    elif key.startswith(('led.', 'buzzer.', 'safety.')):
        checks = ['Проверьте штатный аксессуар и его подключение на проверяемой плате; к тестеру его не подключают.',
                  test.prompt or 'Повторите шаг и наблюдение.']
    elif key.startswith('usb.'):
        checks = ['Проверьте отдельный USB-кабель проверяемой платы и его драйвер.', test.prompt]
    elif key.startswith('swd.'):
        checks = ['Проверьте подключение программатора проверяемой платы.', test.prompt]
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
        checks = ['Восстановите USB-связь ПК с тестером на Mini 1.2, проверьте кабель, COM-порт и питание тестера.',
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
    contract = code.get('diagnostic_ru', {})
    conclusion, alternatives, discriminate = _interpret(test, result, profile, transfer_note, contract)
    if result.code and not code and problem:
        conclusion = 'У этой версии приложения нет описания кода. Сохранены этап, источник и первичные данные.'
    return dict(node=node, summary=summary, observed=result.detail,
                checks=checks if problem else [],
                limitation=('Проверка узла прервана из-за связи с тестером; неисправность этого узла не установлена.' if result.code in (1010,1011)
                            else 'Отсутствие ответа само по себе не определяет неисправную деталь. Проверьте кабель, питание и обмен.') if problem else '',
                symbol=code.get('symbol', ''), retry=f'Повторить: {node}',
                conclusion=conclusion if problem else '', alternatives=alternatives if problem else '',
                distinguish=discriminate if problem else '',
                expected=result.expected if result.expected not in (None, '') else contract.get('expected', 'Ожидание не записано'),
                actual=recorded_actual(test, result) or 'Измерение не записано',
                stage=result.stage or 'Этап не записан', direction=direction_label(result.direction),
                source=result.origin or 'Источник не записан', evidence=result.evidence)


def _interpret(test, result, profile, transfer, contract):
    detail, code, stage = result.detail, result.code, result.stage
    evidence = result.evidence
    if transfer:
        return (transfer, 'Измеритель ещё не подключался к этому UART в рамках попытки.',
                'Получите успешный результат обоих направлений резервного UART, затем повторите.')
    if code == 1005:
        if 'остановк' in detail.lower() or stage == 'stop_confirmation':
            return ('Подтверждение готовности DUT после STOP отсутствует. Новый запуск заблокирован.',
                    'STOP мог не дойти, DUT мог ещё очищать выходы или ответ мог потеряться.',
                    'Повторите STOP и проверьте его подтверждение от того же UID.')
        if result.state == 'cancelled':
            return (detail or 'Проверка отменена до получения результата.',
                    'Состояние измеряемой цепи после прерывания неизвестно.',
                    'Сверьте события служебного UART и USB по времени отмены.')
        return ('Прервана служебная связь с DUT. ' + ('Подтверждение подготовки не получено.' if stage == 'prepare' else ''),
                'Сбой служебного UART, перезапуск, питание или задержка выполнения совместимы с этим наблюдением.',
                'Сравните ответ ping, DUT UID и время работы платы на момент сбоя.')
    if code == 1006:
        conclusion = ('Нет подтверждения готовности к измерению.' if stage == 'prepare'
                      else 'Служебное подтверждение результата не получено в срок.')
        if 'инициализац' in detail.lower() or 'поток' in detail.lower():
            conclusion = detail
        return (conclusion,
                'Запись не различает отказ команды, задержку DUT и пропуск служебного ответа.',
                'Проверьте журнал попытки с тем же ID: принятие команды, готовность и последний ответ DUT.')
    if code in (2001, 2002):
        count = evidence.get('uart_bytes') if result.direction == 'dut_to_tester' or evidence.get('peer_ready') else None
        count_text = ('Приёмник не принял ни одного байта.' if count == 0 else
                      f'Приёмник учёл {count} байт.' if type(count) is int else 'Количество байтов на принимающей стороне не записано.')
        return (count_text + (' Данные не совпали с заданием.' if code == 2002 else ''),
                'Возможны потеря сигнала, несовпадение настроек или сторонние байты. Перестановка TX/RX не доказана.',
                'Снимите один пакет на TX отправителя и RX получателя с общей временной шкалой.')
    if code in (2101, 2102, 2103, 2105):
        side = {'tester': 'тестер', 'dut': 'проверяемая плата'}.get(result.origin, 'сторона не записана')
        summary = {2101: ('Не подтверждена инициализация контроллера.' if stage == 'prepare'
                          else 'Передача или ответ CAN не подтверждены.'),
                   2102: 'Обнаружено состояние bus-off.',
                   2103: 'Кадр текущего теста не соответствует заданию.',
                   2105: 'Зафиксирована ошибка при проверке CAN.'}[code]
        if code == 2105:
            trace = evidence.get(f'can_{result.origin}_trace') or {}
            event = trace.get('event')
            if isinstance(event,dict) and event.get('lec') == 3:
                summary = 'Контроллер FDCAN зафиксировал отсутствие аппаратного ACK.'
            elif isinstance(event,dict):
                summary = 'Контроллер FDCAN передал аппаратное событие. Код LEC указан в измерениях.'
            elif evidence.get('can_errors'):
                summary = 'Суммарный счётчик HAL вырос.'
        return (f'{summary} Источник: {side}.',
                'Сумма включает события шины и операций TX/RX. Тип ошибки и причина требуют отдельного наблюдения.',
                'Снимите первый кадр и его ACK на CANH/CANL одновременно на обоих концах выбранной шины.')
    if code == 2201:
        qualified = (' У этой штатной сборки Mini 1.2 есть известное ограничение R20 на SCL.'
                     if profile == 'v2' and test.id == 'i2c.j11' else '')
        return ('HAL не подтвердил транзакцию I²C с тестовым адресом 0x42.' + qualified,
                'По одному коду нельзя отличить NACK адреса, ошибку данных или тайм-аут передачи.',
                'Запишите SCL/SDA на 0x42 и определите первый пропущенный ACK или незавершённый такт.')
    if code == 3105:
        qualified = (' В архивной записи температура в момент отказа не сохранена; превышение 42 °C возможно.'
                     if test.id == 'heater.current' and not result.actual else '')
        return (detail + qualified,
                'В зависимости от этапа возможны устаревшие данные, температура вне допуска при пуске или срабатывание защиты.',
                'Сопоставьте температуру, возраст выборки и статус защиты в момент команды нагрева.')
    return (detail or contract.get('expected', ''),
            contract.get('alternatives', 'Причинный признак не записан.'),
            contract.get('distinguish', 'Сопоставьте журнал конкретной попытки с её исходными измерениями.'))


def recovery_text(test, result, profile):
    info = explain(test, result, profile)
    parts = [info['node'], info['summary'], 'Наблюдение: ' + info['observed'] if info['observed'] else '']
    if info['checks']:
        parts += ['Что проверить:'] + [f'{i}. {value}' for i, value in enumerate(info['checks'], 1)]
        parts += [info['limitation']]
    parts += [info['conclusion'], info['alternatives'], info['distinguish']]
    return '\n'.join(x for x in parts if x)
