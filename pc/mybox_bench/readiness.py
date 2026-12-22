"""Compatibility checks before any physical test is started."""
from .catalog import PROFILES, RUN_PROFILES
from .labels import service_ports

TESTER_VERSION = '0.3.11'
DUT_VERSION = '0.3.11'


def tester_problem(info):
    if not info:
        return 'Подключите тестер на Mini 1.2 по USB и выберите его COM-порт.'
    if (info.get('role') != 'tester' or info.get('profile') != 'v2_tester'
            or type(info.get('protocol')) is not int or info['protocol'] != 3):
        return 'Тестеру на Mini 1.2 нужна диагностическая прошивка MBX3.'
    if info.get('version') != TESTER_VERSION:
        return f'Тестер: HEX {info.get("version", "не указана")}. Установите проверенную версию {TESTER_VERSION}.'
    if info.get('attempt_sync') is not True:
        return 'Тестер: этот HEX не поддерживает подтверждение остановки и синхронизацию попыток.'
    return ''


def dut_problem(info, profile):
    if not info:
        return f'Плата не найдена. Проверьте питание, общий GND и TX↔RX служебных портов {service_ports(profile)}.'
    if info.get('role') != 'dut' or info.get('profile') != profile:
        actual = PROFILES.get(info.get('profile'), str(info.get('profile', 'не указана')))
        return f'Выбрана {PROFILES[profile]}, обнаружена {actual}. Выберите ревизию, соответствующую DUT HEX.'
    if type(info.get('protocol')) is not int or info['protocol'] != 3:
        return 'Проверяемой плате нужна диагностическая прошивка MBX3.'
    if info.get('version') != DUT_VERSION:
        return f'Плата: HEX {info.get("version", "не указана")}. Установите DUT {DUT_VERSION} для {PROFILES[profile]}.'
    if info.get('can_evidence') is not True:
        return 'DUT не подтверждает поддержку доказательств CAN. Заново проверьте загруженный DUT HEX.'
    if info.get('attempt_sync') is not True:
        return 'Проверяемая плата: этот HEX не поддерживает подтверждение остановки и синхронизацию попыток.'
    return ''


def start_problem(session, test_id=None):
    if session.profile not in RUN_PROFILES:
        return 'Профиль Mini 1.1 доступен для просмотра сохранённых отчётов.'
    problem = tester_problem(session.tester)
    if problem:
        return problem
    if test_id == 'tester.usb':
        return ''
    if test_id == 'dut.identity' and session.dut is None:
        return ''  # An explicit identity check is useful when discovery has no reply.
    return dut_problem(session.dut, session.profile)
