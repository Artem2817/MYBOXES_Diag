"""Operator landmarks, independent of pin assignments and the bench protocol."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Site:
    key: str
    label: str
    x: float
    y: float
    w: float
    h: float
    note: str = ''


# Simplified coordinates verified against MINI cbc62c2 and its matching rev 1.2
# BOM, drawing and Gerber silk. Y is down from the PWM edge. The rear view is
# mirrored horizontally. Labels combine the visible marking and its purpose.
V2_TOP = (
    Site('cam', 'CAM', .11, .95, .15, .075, 'Вход видеосигнала от камеры.'),
    Site('vtx', 'VTX', .32, .95, .15, .075, 'Видеовыход на монитор.'),
    Site('adc', 'ADC', .55, .92, .16, .075, 'Входы воздушного давления и RSSI. Программа показывает напряжения.'),
    Site('gps2', 'GPS2 / Ser4', .82, .95, .20, .075, 'UART и I²C на одном гнезде. В руководстве к этой ревизии I²C4 указана как неработающая. Сверьте фактическую плату.'),
    Site('can1', 'CAN1', .12, .36, .16, .075, 'Разъём CAN1 на лицевой стороне рядом с гребёнкой.'),
    Site('can1_transceiver', 'Узел CAN1', .274, .244, .16, .07, 'Трансивер CAN1 входит в проверяемую цепь. Результат обмена не определяет состояние отдельной микросхемы.'),
    Site('power', 'Питание', .90, .43, .16, .15, 'Вход питания полётника. Здесь же входы измерителей батареи.'),
    Site('sd', 'microSD', .22, .58, .25, .16, 'Разъём тестовой карты памяти на лицевой стороне.'),
    Site('osd', 'OSD', .31, .77, .14, .075, 'Видеоналожение. Видимый результат зависит также от камеры и монитора.'),
    Site('led', 'LED', .50, .52, .11, .046, 'Управляемый индикатор платы. Его состояние подтверждает оператор.'),
    Site('boot', 'BOOT', .95, .69, .08, .055, 'Кнопка входа в загрузчик. Место контактов SWD на этой сборке не подтверждено.'),
)

V2_BOTTOM = (
    Site('telem1', 'Telem2 / Ser2', .93, .43, .13, .12, 'Надпись платы Mini 1.2. В диагностическом профиле это логический SERIAL1.'),
    Site('telem2', 'Telem1 / Ser1', .60, .95, .22, .075, 'Надпись платы Mini 1.2. В диагностическом профиле это логический SERIAL2.'),
    Site('aux', 'Telem3 / Ser3', .88, .62, .18, .085, 'Отдельное четырёхконтактное гнездо. Это дополнительный последовательный порт AUX.'),
    Site('gps1', 'GPS1 / Ser5', .23, .95, .26, .075, 'Длинное десятиконтактное гнездо. Здесь GPS1, I²C2, safety и зуммер.'),
    Site('i2c', 'I²C2', .87, .92, .17, .075, 'Отдельный внешний разъём I²C, рядом с торцом платы.'),
    Site('can2', 'CAN2', .12, .57, .17, .08, 'Боковое гнездо на обратной стороне рядом с USB-C.'),
    Site('can2_transceiver', 'Узел CAN2', .265, .502, .16, .07, 'Трансивер CAN2 входит в проверяемую цепь. Результат обмена не определяет состояние отдельной микросхемы.'),
    Site('usb', 'USB-C', .11, .39, .17, .09, 'USB той платы, которая указана в строке проверки.'),
    Site('mcu', 'Контроллер', .48, .71, .31, .19, 'Память Flash и RAM находятся в контроллере.'),
    Site('imu0', 'IMU0', .57, .34, .12, .065, 'Основной IMU на обратной стороне. Он даёт обратную связь нагрева на Mini 1.2.'),
    Site('imu_power', 'Питание IMU', .73, .41, .15, .067, 'Зона питания основного IMU. Проверки датчика не измеряют стабилизатор отдельно.'),
    Site('baro0', 'Барометр', .42, .31, .14, .064, 'Основной барометр на обратной стороне.'),
    Site('heater_power', 'Ключ нагрева', .48, .50, .15, .06, 'Ключ питания общего нагревателя. Результат относится к цепи подогрева.'),
    Site('heater.1', 'Нагрев', .61, .24, .12, .062, 'Одна из четырёх площадок резисторов. Проверяется общий нагреватель.'),
    Site('heater.2', 'Нагрев', .55, .43, .12, .062, 'Одна из четырёх площадок резисторов. Проверяется общий нагреватель.'),
    Site('heater.3', 'Нагрев', .42, .42, .12, .062, 'Одна из четырёх площадок резисторов. Проверяется общий нагреватель.'),
    Site('heater.4', 'Нагрев', .40, .20, .12, .062, 'Одна из четырёх площадок резисторов. Проверяется общий нагреватель.'),
)

# V1 component locations come from the historical d77c0b5 PCB, not the V2
# wiring numbering or its silk. Mount positions lack an equivalent drawing.
V1_TOP = (
    Site('cam', 'Камера', .11, .95, .15, .075, 'Вход видеосигнала.'),
    Site('vtx', 'Видеовыход', .32, .95, .17, .075, 'Выход на монитор.'),
    Site('gps2', 'GPS2', .82, .95, .20, .075, 'UART и I²C на одном гнезде.'),
    Site('can1', 'CAN1', .12, .38, .16, .075),
    Site('power', 'Питание', .90, .44, .16, .15),
    Site('sd', 'microSD', .22, .59, .25, .16),
    Site('osd', 'OSD', .31, .79, .14, .075),
    Site('aux', 'Доп. порт (AUX)', .54, .92, .24, .075, 'Отдельное четырёхконтактное гнездо на лицевой стороне V1.'),
    Site('boot', 'BOOT', .94, .65, .10, .055, 'Кнопка входа в загрузчик. Место контактов SWD на этой сборке не подтверждено.'),
)

V1_BOTTOM = (
    Site('telem1', 'Порт телеметрии 1', .93, .47, .13, .12, 'Функциональное имя в диагностике V1.'),
    Site('telem2', 'Порт телеметрии 2', .60, .95, .22, .075, 'Функциональное имя в диагностике V1.'),
    Site('gps1', 'GPS1', .23, .95, .26, .075, 'GPS1, I²C, safety и зуммер.'),
    Site('i2c', 'Отдельный I²C', .88, .66, .18, .075),
    Site('can2', 'CAN2', .87, .92, .17, .075),
    Site('usb', 'USB-C', .13, .64, .18, .09),
    Site('adc', 'ADC', .12, .39, .15, .075, 'Входы воздушного давления и RSSI. Программа показывает напряжения.'),
    Site('mcu', 'Контроллер', .48, .71, .31, .19),
    Site('imu0', 'IMU0', .57, .34, .12, .065, 'Основной IMU на обратной стороне V1.'),
    Site('imu_power', 'Питание IMU', .71, .41, .15, .065, 'Зона питания основного IMU. Проверки датчика не измеряют стабилизатор отдельно.'),
    Site('baro0', 'Барометр', .44, .29, .14, .064),
    Site('led', 'LED', .045, .88, .08, .05),
)

PWM_NOTE = 'Номера каналов сигнального ряда. Проверяется весь маршрут от полётника до тестера.'
RCIN_NOTE = 'Вход приёмника в крайней колонке общей гребёнки PWM.'


def _pwm_sites(profile):
    first, end, channels = (.044, .958, 14) if profile == 'v1' else (.076, .924, 13)
    spacing = (end - first) / channels
    return (
        Site('pwm', 'Гребёнка PWM', .50, .067, .88, .071, PWM_NOTE),
        *(Site(f'pwm.{ch}', str(ch), first + (ch - 1) * spacing, .135, .05, .06, f'Канал PWM{ch}. {PWM_NOTE}')
          for ch in range(1, channels + 1)),
        Site('rcin', 'RCIN', end, .135, .071, .06, RCIN_NOTE),
    )


def board_views(profile):
    if profile == 'v1':
        return {'top': _pwm_sites(profile) + V1_TOP, 'bottom': V1_BOTTOM}
    if profile not in ('v2', 'v2_vib'):
        return {}
    if profile == 'v2_vib':
        # The motherboard's heater resistors are unpopulated in the Vib profile.
        bottom = tuple(site for site in V2_BOTTOM if not site.key.startswith('heater.'))
        module = Site('vib_connector', 'Шлейф Vib', .52, .39, .15, .06,
                      'Гнездо шлейфа на основной плате. Координаты деталей дочерней платы не подтверждены.')
        return {'top': _pwm_sites(profile) + V2_TOP + (module,), 'bottom': bottom}
    return {'top': _pwm_sites(profile) + V2_TOP, 'bottom': V2_BOTTOM}


def board_mounts(profile, side):
    if profile in ('v2', 'v2_vib') and side in ('top', 'bottom'):
        return ((.096, .229), (.904, .229), (.096, .788), (.904, .788))
    return ()


def board_note(profile):
    if profile == 'v1':
        return 'Mini 1.1: упрощённые места по исторической PCB. Подписи экземпляра и положение крепежа не подтверждены.'
    if profile == 'v2_vib':
        return 'Mini 1.2 Vib: показана основная плата. Координаты деталей дочерней платы не подтверждены. Её проверки доступны в списке.'
    return 'Mini 1.2: виды из чертежа платы. Сверьте маркировку своего экземпляра.'


_UART = {'j13': 'telem1', 'j7': 'telem2', 'j4': 'gps1', 'j11': 'gps2', 'j14': 'aux'}
_LOCATION = {
    'tester.usb': ('usb',), 'usb.dut': ('usb',),
    'dut.identity': ('telem1', 'aux'), 'can.1': ('can1',), 'can.2': ('can2',),
    'i2c.j5': ('i2c',), 'i2c.j4': ('gps1',), 'i2c.j11': ('gps2',),
    'sd.rw': ('sd',), 'flash.read': ('mcu',), 'ram.scratch': ('mcu',),
    'osd.register': ('osd',), 'osd.video': ('osd', 'cam', 'vtx'),
    'led.visual': ('led',), 'buzzer.audio': ('gps1',),
    'safety.button': ('gps1',), 'safety.led': ('gps1',),
    'stress.combined': ('sd', 'imu0', 'baro0'),
    'dshot.capture': ('pwm',), 'swd.external': ('boot',),
}


def test_sites(test_id, profile):
    parts = test_id.split('.')
    if parts[0] == 'uart' and len(parts) == 3:
        return (_UART[parts[1]],) if parts[1] in _UART else ()
    if parts[0] == 'pwm' and len(parts) >= 2:
        return (f'pwm.{parts[1]}', 'pwm')
    if parts[0] == 'rcin':
        return ('rcin',)
    if test_id in ('can.1', 'can.2') and profile in ('v2', 'v2_vib'):
        port = f'can{parts[1]}'
        return (port, f'{port}_transceiver')
    if parts[:2] == ['imu', '0']:
        return ('imu0', 'imu_power')
    if parts[:2] == ['baro', '0']:
        return ('baro0',)
    if parts[0] == 'heater':
        if profile == 'v2_vib':
            return ('heater_power', 'vib_connector', 'power')
        if profile == 'v2':
            return ('heater.1', 'heater.2', 'heater.3', 'heater.4', 'heater_power', 'imu0', 'power')
    return _LOCATION.get(test_id, ())


def test_scope(test_id):
    if test_id == 'tester.usb':
        return 'tester'
    if test_id.startswith(('uart.', 'can.', 'i2c.', 'rcin.')) or test_id in (
            'dut.identity', 'stress.combined', 'dshot.capture'):
        return 'chain'
    if test_id.startswith('pwm.') and test_id != 'pwm.14.manual':
        return 'chain'
    return 'dut'


def test_note(test_id, profile):
    if test_id in ('can.1', 'can.2'):
        return 'Результат относится к обмену по цепи CAN. Состояние отдельного трансивера и место сбоя им не определяются.'
    if test_id.startswith('imu.0.'):
        return 'Питание показано как часть цепи IMU. Отдельного измерения стабилизатора нет.'
    if test_id == 'swd.external':
        return 'Показана кнопка BOOT. Место контактов SWD на плате не подтверждено.'
    if profile == 'v2_vib' and test_id == 'stress.combined':
        return 'На схеме показаны узлы основной платы. Прогон включает датчики модуля Vib, положение которых не подтверждено.'
    if profile == 'v2_vib' and test_id.startswith(('imu.1.', 'baro.1.', 'heater.')):
        return 'Результат включает дочерний модуль Vib. Точное положение деталей модуля не подтверждено.'
    if test_id.startswith('heater.'):
        return 'Подсветка показывает группу резисторов, ключ, питание и IMU обратной связи. Тест не определяет состояние отдельного резистора.'
    return ''
