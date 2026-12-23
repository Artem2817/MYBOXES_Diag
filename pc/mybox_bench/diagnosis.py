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
            checks.append('Параллельные GPS1 и I²C2 проверялись общей шиной. Для отдельного результата выполните новую проверку разъёма по подсказкам.')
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

    checks = _repair_checks(test, result, profile, checks, transfer_note)

    problem = result.state in ('failed', 'manual_failed', 'blocked', 'cancelled')
    if result.state == 'manual_failed':
        summary = 'Оператор не подтвердил ожидаемое поведение'
    elif transfer_note:
        summary = 'Перенос служебной связи заблокирован'
    elif result.code:
        summary = code.get('message_ru', f'Неизвестный код {result.code}; сохранены исходные данные устройства')
    else:
        summary = ''
    if key.startswith('i2c.'):
        if result.state == 'failed' and result.code == 2201:
            summary = node + ': нет ответа по I²C'
        elif result.state == 'passed':
            summary = node + ': обмен по I²C подтверждён'
            if key in ('i2c.j4', 'i2c.j5') and profile == 'v2' and not result.evidence.get('cable_disconnected_by_operator'):
                summary += '; в архиве нет подтверждения отключения второго кабеля, отдельный разъём не подтверждён'
    contract = code.get('diagnostic_ru', {})
    conclusion, alternatives, discriminate = _interpret(test, result, profile, transfer_note, contract)
    if result.code and not code and problem:
        conclusion = 'У этой версии приложения нет описания кода. Сохранены этап, источник и первичные данные.'
    if not test.applicable:
        summary = test.prompt
        problem = False  # Keep the original observation; no current defect/repair verdict for an excluded test.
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


def _repair_checks(test, result, profile, checks, transfer):
    """Ordered repair advice, gated by evidence; never a component verdict."""
    key, code = test.id, result.code
    catalog = error_catalog()
    domain = catalog.get(code, {}).get('domain', '')
    save = 'Сохраните JSON/HTML, версии обеих прошивок и этап сбоя; повторите только этот шаг.'
    no_repair = 'По этой записи аппаратный отказ не установлен; пайка и замена деталей пока не обоснованы.'
    if transfer:
        return [transfer, 'Дождитесь подтверждённого переноса служебного канала, затем повторите выбранное направление.',
                'Если перенос не подтверждён, сохраните журнал STOP/готовности и UID; измеряемый UART ещё не оценён.']
    if code and code not in catalog:
        return ['Сохраните код ошибки, этап, UID и версии: описание этой ошибки приложению неизвестно.',
                'Сверьте совместимость комплекта и повторите шаг после восстановления готовности.', no_repair]
    if result.state == 'cancelled':
        return ['Уточните причину отмены в журнале; незавершённое измерение не оценивает исправность узла.',
                'Дождитесь подтверждения STOP и готовности обеих плат перед новым запуском.', save]
    if code in (1001, 1007):
        return [checks[0], 'Сверьте роль, профиль и build ID с таблицей именно этого комплекта; не обходите блокировку.',
                'После совместимой идентификации повторите шаг; при повторном отказе сохраните отчёт.', no_repair]
    if code == 1002:
        return ['Отключите внешнее воздействие и повторите самопроверку тестера в штатной конфигурации.',
                'Проверьте питание тестера и соответствие его роли/прошивки комплекту.',
                'Сохраните конкретный проваленный этап самопроверки; не переносите вывод на проверяемую плату.', no_repair]
    if code in (1010, 1011):
        return [*checks, 'При повторном обрыве сохраните COM/UID, версии и время перезапуска; проверяемый модуль ещё не оценён.']
    if code in (1003, 1004, 1005, 1006, 1008):
        return [checks[0], 'Сверьте активный служебный UART, UID, готовность и последний подтверждённый STOP в журнале.',
                'При перезапуске проверьте стабильность питания; при тайм-ауте — доставку команды и ответа с тем же ID.',
                save + ' ' + no_repair]
    if domain == 'fixture':
        steps = {
            9001: 'Сверьте выбранную ветвь/разъём и подтверждение подготовки; не запускайте неподдержанный маршрут.',
            9002: 'Подготовьте указанный внешний прибор и повторите ручное наблюдение.',
            9003: 'Проверьте действующую калибровку оснастки и единицы измерения.',
            9004: 'Сохраните журнал переполнения захвата; снизьте объём наблюдения штатным способом и повторите шаг.',
        }
        return [steps[code], 'Проверьте готовность оснастки и её соединений перед повтором.', no_repair]
    if key.startswith('uart.'):
        signal = ('Сверьте RTS/CTS в обе стороны и уровни управления потоком.' if code == 2004 or key.endswith('.flow')
                  else 'Сверьте направление TX → RX, скорость и уровни; сравните TX отправителя и RX получателя.')
        observed = ('При нуле байтов ищите отсутствие сигнала; неверный байт и ошибка кадра требуют проверки уровней/скорости.'
                    if code in (2001, 2002, 2003, 2005) else 'Не принимайте служебный UART за свободный измеряемый канал.')
        return [checks[0], signal + ' Проверьте активный служебный канал.', observed,
                'Если сигнал теряется между платами, обесточьте их и осмотрите разъём, пайку и дорожку; '
                'резисторы/защиту проверяйте только по схеме этой ревизии. Отдельная UART-микросхема не предполагается.']
    if key.startswith('can.'):
        if code == 2104 or code == 2101 and result.stage in ('prepare', 'init', 'can_init'):
            return ['Проверьте в отчёте подготовку контроллера и нормальный режим обеих плат; сверяйте выбранный CAN.',
                    'Сохраните stage, build ID и снимки CCCR/SILENT; отказ инициализации не доказывает неисправность трансивера.',
                    'Повторите шаг после восстановления готовности. ' + no_repair]
        if code == 2103:
            return ['Сверьте выбранный CAN, ID, DLC и nonce кадра с текущей попыткой; исключите посторонний источник.',
                    'Проверьте режим и совместимость прошивок обеих плат, затем сравните принятые и ожидаемые байты.',
                    save, 'Если остаются аппаратные ошибки, проверьте сигнал и питание; неверный payload сам по себе не требует замены трансивера.']
        if code not in (2101, 2102, 2105) and result.state != 'manual_failed':
            return [save, 'Сверьте этап команды и готовность CAN обеих плат.', no_repair]
        termination = ('На обесточенной соединённой паре Mini 1.2 штатные два резистора по 120 Ом дают около 60 Ом между CANH/CANL.'
                       if profile in ('v2', 'v2_vib') else 'Проверьте согласование обоих концов по точной схеме ревизии.')
        return [checks[0] + ' Обе платы должны быть в нормальном режиме, не SILENT.',
                termination + ' Проверьте питание трансиверов и уровни сигнала на обоих концах.',
                'Если это исключено, обесточьте платы и осмотрите выводы, пайку и обвязку трансивера выбранного разъёма на обеих платах.',
                'При сохранении ACK/нет RX вероятен отказ трансивера; его замена — обоснованный следующий шаг после предыдущих проверок. '
                'Перемещение отказа вместе с микросхемой подтверждает локализацию; один ACK error не является таким доказательством.']
    if key.startswith('i2c.'):
        intro = 'Подтвердите выбранную шину и готовность обеих плат; проверьте питание внешних устройств.'
        if key == 'i2c.j11' and profile == 'v2':
            intro = ('Руководство Mini 1.2: I²C4 в этой ревизии не работает. Владелец подтвердил отсутствие R20 '
                     '(подтяжка SCL, 10 кОм) под microSD. Подтвердите внешнюю подтяжку перед тестом. '
                     'В Mini 1.3 исправлено по словам владельца; профиль 1.2 не подтверждает 1.3.')
        wiring = next((x for x in checks if 'общий GND' in x), 'Проверьте SDA/SCL и общий GND.')
        isolation = ('GPS1 и отдельный I²C2 — одна общая шина; два кабеля не подтверждают каждую ветвь отдельно.'
                     if profile == 'v2' and key in ('i2c.j4', 'i2c.j5') else '')
        symptom = ('Найдите, кто удерживает SCL/SDA низкой; отключайте внешние устройства только без питания.'
                   if code in (2202, 2204) else
                   'Сверьте адрес и ACK по фазам; при неверном чтении сравните записанные и прочитанные байты.' if code == 2203 else
                   'Сверьте тестовый адрес 0x42, питание и наличие подтяжек SDA/SCL; отсутствие ACK не локализует деталь.')
        return [intro, wiring + ' ' + isolation, symptom,
                'Если уровни и подготовка верны, осмотрите пайку разъёма, подтяжек и дорожек по ревизии; затем локализуйте ветвь до замены компонентов.']
    if domain == 'adc' or key.startswith('adc.'):
        return ['Проверьте внешний источник, выбранный канал и общий GND; не превышайте допустимое напряжение входа.',
                'Сверьте возраст выборки и сырой код: нет данных или устаревшие данные сначала требуют проверки телеметрии.',
                'Сравните напряжение на входе и после делителя; проверьте коэффициенты, нулевой сдвиг и калибровку датчика. Без калибровки амперы не определены.',
                'Если питание и свежие данные подтверждены, обесточьте плату и осмотрите делитель, пайку разъёма и обвязки ADC; не начинайте с замены STM32.']
    if domain == 'power':
        return ['Прекратите проверку при превышении тока или неожиданном напряжении; отключите питание перед осмотром.',
                'Сверьте полярность, источник, нагрузку и точки измерения с точной схемой; исключите внешнюю нагрузку.',
                'Проверьте выходы стабилизаторов и отсутствие замыкания на соответствующей цепи.',
                'При подтверждённой неисправности цепи осмотрите её пайку и обвязку; заменяйте только локализованный элемент.']
    if domain == 'sd' or key == 'sd.rw':
        if code == 3301:
            return ['Установите тестовую microSD только если хотите выполнить этот шаг.',
                    'Если карта осознанно отсутствует, выберите пропуск; неисправность слота не установлена.',
                    'После установки исправной тестовой карты повторите одиночную проверку.']
        return ['Установите тестовую microSD; если карта осознанно отсутствует, пропустите шаг — это не поломка.',
                'Проверьте файловую систему и свободное место; повторите с исправной тестовой картой без ценных данных.',
                'При повторном отказе проверьте питание слота, контакты и целостность линий по схеме.',
                'Обесточьте плату, осмотрите пайку слота и обвязки; подозревайте слот/цепь после исключения карты, не IMU.']
    if key.startswith(('imu.', 'baro.')) or domain == 'sensor':
        if code in (3006, 3007):
            return [('Повторите указанное движение платы и наблюдайте оси IMU.' if code == 3006 else
                     'Проверьте доступ воздуха к барометру; не прикладывайте опасное давление.'),
                    'Сверьте выбранный датчик, единицы, свежесть выборок и ожидаемую реакцию в отчёте.',
                    'Если свежий сигнал не реагирует, проверьте питание, соединение и настройки; затем осмотрите пайку датчика и обвязки.',
                    'Замена датчика обоснована после исключения подготовки и питания, при устойчивом отказе его отдельной проверки.']
        symptom = ('Проверьте свежесть и счётчик выборок; замороженные данные отделяйте от неверного измерения.'
                   if code == 3003 or key.endswith('.stream') else
                   'Сверьте ID и настройки датчика с выбранным профилем; self-test и ответ на движение/давление оценивайте отдельно.')
        return [symptom, 'Проверьте питание нужного датчика и соединение; у Vib отдельно проверьте дочернюю плату.',
                'По точной схеме проверьте обмен, CS там, где он есть, и обвязку; обесточьте плату перед осмотром пайки.',
                'Если питание, соединение и настройки верны, повторите одиночный тест; устойчивый отказ локализованного датчика обосновывает его замену.']
    if key.startswith('heater.'):
        if code == 3103:
            return ['Отключите нагрев и дождитесь охлаждения; пределы и защиту не обходите.',
                    'Сверьте свежую температуру выбранной IMU с командой нагрева и временем события.',
                    'Если температура растёт после команды OFF, отключите внешнее питание и проверьте ключ/его управление по схеме.',
                    'Заменяйте ключ только после подтверждения проводимости при выключенном управлении; горячий датчик сам по себе не доказывает отказ.']
        if code == 3105:
            return ['Сверьте свежесть и допустимость температуры IMU обратной связи; не повторяйте нагрев с недостоверной температурой.',
                    'Для Mini 1.2 это IMU0, для Mini 1.2 Vib — IMU1. Проверьте этап отказа и порог допуска из отчёта.',
                    'При температурном запрете дождитесь охлаждения; при пропаже данных сначала восстановите питание/обмен датчика.',
                    'По одному 3105 ключ и резисторы нагрева не считаются неисправными; сохраните температуру и статус защиты.']
        return [checks[0], checks[1],
                ('Проверьте команду OFF и фактическое потребление; при продолжающемся нагреве отключите питание.' if key == 'heater.off' or code == 3106 else
                 'Сравните команду/duty, свежую температуру и фактическое потребление; команда не является измерением тока. '
                 + ('Ток измеряйте при отключённом USB проверяемой платы.' if key == 'heater.current' else '')),
                'Если питание и обратная связь исправны, осмотрите всю группу резисторов нагрева, их пайку, ключ и управление; заменяйте только локализованный элемент.']
    if key.startswith('pwm.') or domain == 'pwm':
        symptom = ('Сверьте номер канала и место сигнала: ошибка канала не означает отсутствие импульсов.' if code == 2304 else
                   'Сравните период и ширину с заданием в отчёте; при отсутствии фронтов проверьте сигнал на обоих концах.')
        return [checks[0], checks[1] if len(checks) > 1 else 'Сверьте общий GND и выбранный канал с таблицей подключения.',
                symptom, 'Снимите внешнюю нагрузку; при пропадании сигнала обесточьте платы и осмотрите гребёнку, пайку и дорожку выбранного канала. Осознанно неподключённая коса — пропуск.']
    if key.startswith('rcin.'):
        return [checks[0], 'Сверьте выбранный протокол и уровни входа; неподдержанный SBUS не оценивает исправность.',
                'Проверьте сигнал тестера и его приход на RCIN; для потери сигнала сравните момент выключения с реакцией DUT.',
                'Если сигнал доходит, обесточьте плату и осмотрите контакт на краю PWM, пайку и входную цепь по ревизии; без подключённого RCIN выберите пропуск.']
    if key.startswith('osd.'):
        return [checks[0], 'Для видео проверьте исправную камеру, монитор, вход и выход; для регистров — питание и обмен OSD.',
                'При наличии входного сигнала сравните выход с включённым рисунком; отсутствие камеры не доказывает отказ OSD.',
                'Если подготовка и питание верны, обесточьте плату, осмотрите пайку OSD и её обвязки; замену OSD обосновывает локализованный устойчивый отказ.']
    if key.startswith('led.'):
        return ['Повторите команду мигания и наблюдайте LED именно проверяемой платы.',
                'Проверьте питание и изменение управляющего сигнала по схеме ревизии.',
                'Если управление есть, обесточьте плату и осмотрите LED, его полярность, пайку и резистор; затем проверяйте/заменяйте локализованный элемент.']
    if key.startswith('buzzer.'):
        return ['Подключите штатный совместимый зуммер к проверяемой плате и повторите ручной шаг.',
                'Проверьте его питание, полярность и управляющий сигнал; отсутствие аксессуара — пропуск.',
                'Проверьте зуммер отдельно; затем обесточьте плату и осмотрите разъём, пайку и цепь управления по схеме.']
    if key.startswith('safety.'):
        return [test.prompt, 'Проверьте штатный аксессуар, общий провод и питание; кнопку и LED оценивайте отдельно.',
                'Сравните уровень входа при нажатии/отпускании или управление LED с наблюдением.',
                'Если аксессуар исправен, обесточьте плату и осмотрите разъём и цепь соответствующего входа/выхода; неподключённый аксессуар — пропуск.']
    if key.startswith('usb.') or key == 'tester.usb':
        return ['Проверьте USB-кабель с линиями данных, разъём и идентификацию нужной платы; попробуйте исправный кабель/порт ПК.',
                'Сверьте драйвер, роль, версию и загрузчик; DFU и рабочий COM — разные режимы.',
                'Проверьте питание; при устойчивом отказе с исправным кабелем обесточьте плату и осмотрите USB-разъём и его обвязку по ревизии.']
    if key.startswith('swd.'):
        return ['Сверьте SWDIO, SWCLK, GND и опорное питание программатора; исключите другую активную отладочную сессию.',
                'Сверьте устройство, режим загрузки и защиту доступа; отказ подключения не доказывает поломку MCU.',
                'При исправном программаторе обесточьте плату и осмотрите контактные площадки, пайку и линии SWD; не меняйте защиту или MCU наугад.']
    if key.startswith(('flash.', 'ram.')) or domain == 'mcu':
        return ['Сохраните адрес, ожидаемое/прочитанное значение и версии; тестируется только выделенная область.',
                'Проверьте стабильность питания, роль/образ и повторяемость на том же участке без внешней нагрузки.',
                'Перед аппаратным ремонтом исключите ошибку образа, выделения памяти или тактирования; по одному коду замена STM32 не обоснована.']
    return ['Сверьте условия и этап выбранной проверки; подготовьте указанные в ней соединения.', save, no_repair]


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
