"""Operator names for the existing bench connectors and signal directions."""

_UART = {
    'j13': 'Телеметрия 1',
    'j7': 'Телеметрия 2',
    'j4': 'GPS1 — последовательный порт',
    'j11': 'GPS2 — последовательный порт',
    'j14': 'Дополнительный последовательный порт (AUX)',
}

# Mini rev1.2 PCB cbc62c2: silk differs from the logical SERIAL order.
# V2 Vib uses the same base-board connector geometry. V1 uses function only.
_V2_UART = {
    'j13': 'Telem2 / Ser2 · SERIAL1',
    'j7': 'Telem1 / Ser1 · SERIAL2',
    'j14': 'Telem3 / Ser3 · AUX',
}
_V2_LOCATOR = {
    'j13': 'на обратной стороне у торца',
    'j7': 'боковое гнездо на обратной стороне',
    'j4': 'длинное 10-контактное гнездо GPS1 / Ser5',
    'j11': 'гнездо GPS2 / Ser4 у ряда CAM / VTX / ADC',
    'j14': 'отдельное 4-контактное гнездо на обратной стороне',
    'j17': 'боковое гнездо на обратной стороне рядом с USB-C',
}
_I2C = {
    'j5': 'I²C2 — отдельное гнездо',
    'j4': 'GPS1 — шина I²C',
    'j11': 'GPS2 — шина I²C',
}
GPS2_I2C_NOTE = ('Руководство Mini rev1.2 указывает, что I²C4 в этой ревизии не работает. '
                 'Сверьте исполнение экземпляра. Результат обмена не определяет состояние отдельной детали.')
MINI12_I2C4_SCL = (
    'Для штатной сборки Mini 1.2 владелец подтвердил отсутствие R20 под корпусом microSD. '
    'В производственной схеме R20 — подтяжка SCL к 3,3 В, 10 кОм. '
    'Поэтому I²C4 GPS2 не проверяется на Mini 1.2 и Mini 1.2 Vib и не влияет на итог. UART GPS2 проверяется отдельно.'
)
RCIN_LABEL = 'RCIN — вход приёмника на краю гребёнки PWM'


def uart_label(port, profile):
    return (_V2_UART if profile in ('v2', 'v2_vib') else {}).get(port, _UART[port])


def i2c_label(port):
    return _I2C[port]


def can_label(number, profile):
    return 'CAN2 — рядом с USB-C' if str(number) == '2' and profile in ('v2', 'v2_vib') else f'CAN{number}'


def locator(port, profile):
    return _V2_LOCATOR.get(port, '') if profile in ('v2', 'v2_vib') else ''


def service_ports(profile):
    return f'{uart_label("j13", profile)} и {uart_label("j14", profile)}'


def direction_label(direction):
    return {'tester_to_dut': 'тестер → полётник', 'dut_to_tester': 'полётник → тестер',
            'bidirectional': 'оба направления', 'none': '—'}.get(direction, direction)
