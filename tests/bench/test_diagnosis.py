from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'pc'))
from mybox_bench.catalog import tests_for as catalog
from mybox_bench.session import Result, Session
from mybox_bench.diagnosis import error_catalog, explain, recovery_text
from mybox_bench.readiness import DUT_VERSION, TESTER_VERSION, start_problem


@pytest.mark.parametrize('profile',['v2','v2_vib'])
def test_synchronized_firmware_pair_is_required_for_every_profile(profile):
    s=Session(profile)
    s.tester=dict(role='tester',profile='v2_tester',version=TESTER_VERSION,protocol=3)
    s.dut=dict(role='dut',profile=profile,version=DUT_VERSION,protocol=3,can_evidence=True)
    assert 'синхронизацию попыток' in start_problem(s)
    s.tester['attempt_sync'] = True
    assert 'синхронизацию попыток' in start_problem(s)
    s.dut['attempt_sync'] = True
    assert not start_problem(s)
    s.dut['profile']='v1' if profile!='v1' else 'v2'
    assert 'Выберите ревизию' in start_problem(s)


@pytest.mark.parametrize('code', [*error_catalog(), 8999])
def test_every_code_has_a_distinguishing_check_or_unknown_fallback(code):
    test = next(test for test in catalog('v2') if test.id == 'dut.identity')
    result = Result(state='failed', code=code, detail='Первичные данные', stage='prepare')
    info = explain(test, result, 'v2')
    assert info['expected'] and info['distinguish'] and info['conclusion']
    assert 3 <= len(info['checks']) <= 5
    assert info['observed'] == 'Первичные данные' and info['stage'] == 'prepare'
    if code == 8999:
        assert 'Неизвестный' in info['summary']


@pytest.mark.parametrize('state,code,stage,evidence,expected,not_expected', [
    ('failed', 2105, 'can_echo', {'can_errors_before': 2, 'can_errors_after': 3, 'can_replies': 0,
                               'can_dut_rx': 0, 'can_dut_tx': 0, 'peer_ready': True}, '2 → 3', 'DUT сообщил RX 0'),
    ('blocked', 1005, 'prepare', {'can_replies': 0, 'can_errors_before': 0, 'can_errors_after': 0},
     'Измерение CAN не подтверждено', 'на тестере: 0'),
    ('passed', 0, 'can_echo', {'can_replies': 3, 'can_dut_rx': 4, 'can_dut_tx': 3},
     'DUT сообщил RX 4, подтверждённый TX 3', 'Отчёт со счётчиками DUT не получен'),
])
def test_archived_can_reports_distinguish_measured_facts_from_missing_peer(state,code,stage,evidence,expected,not_expected):
    test = next(test for test in catalog('v2') if test.id == 'can.2')
    result = Result(state=state, code=code, stage=stage, evidence=evidence)
    info = explain(test, result, 'v2')
    assert expected in info['actual'] and not_expected not in info['actual']
    assert result.actual is None and info['evidence'] == evidence


@pytest.mark.parametrize('profile,pin',[('v1',15),('v2',14),('v2_vib',14)])
def test_pwm_failure_uses_the_actual_dut_and_tester_pins(profile,pin):
    test=next(t for t in catalog(profile) if t.id=='pwm.1')
    text=recovery_text(test,Result(state='failed',code=2301),profile)
    assert f'J10/{pin} полётника → J10/14 тестера' in text


def test_unknown_error_and_missing_measurements_are_not_invented():
    test=next(t for t in catalog('v2') if t.id=='can.2')
    info=explain(test,Result(state='failed',code=8765,detail='<raw>'),'v2')
    assert info['node']=='CAN2 — рядом с USB-C'
    assert 'Неизвестный код 8765' in info['summary']
    assert info['observed']=='<raw>' and info['limitation']


def test_manual_failure_has_an_explanation_without_a_numeric_device_error():
    test=next(t for t in catalog('v2') if t.id=='osd.video')
    info=explain(test,Result(state='manual_failed',code=0),'v2')
    assert 'Оператор' in info['summary'] and any('Камера → CAM' in x for x in info['checks'])


def test_control_timeout_is_not_reported_as_proven_can_defect():
    test=next(t for t in catalog('v2') if t.id=='can.1')
    info=explain(test,Result(state='blocked',code=1006),'v2')
    assert 'служебную связь' in info['checks'][0]
    assert 'само по себе не определяет' in info['limitation']


def test_handoff_refusal_does_not_relabel_actual_link_loss():
    test = next(t for t in catalog('v2') if t.id == 'uart.j13.tx')
    observed = 'Сначала проверьте оба направления другого служебного UART'
    refused = Result(state='blocked', code=1005, detail=observed, evidence={'port': 1, 'control_uart': 1})
    info = explain(test, refused, 'v2')
    assert info['summary'] == 'Перенос служебной связи заблокирован'
    assert 'Telem3 / Ser3 · AUX в обе стороны' in info['checks'][0]
    assert info['observed'] == observed

    lost = Result(state='cancelled', code=1005, stage='control_link')
    assert 'Потер' in explain(test, lost, 'v2')['summary']


def test_gps2_i2c_failure_keeps_observation_and_manufacturer_note():
    test = next(t for t in catalog('v2') if t.id == 'i2c.j11')
    result = Result(state='failed', code=2201, detail='Обмен не подтверждён')
    info = explain(test, result, 'v2')
    assert info['node'] == 'GPS2 — шина I²C'
    assert not info['checks'] and 'не проверяется' in info['summary'] and 'R20' in info['summary']
    assert info['observed'] == result.detail


@pytest.mark.parametrize('key,code,stage,required,absent', [
    ('can.2',2105,'can_echo',['CAN2','SILENT','60 Ом','питание','пайку','замена','Перемещение отказа'],['IC6']),
    ('can.2',2101,'prepare',['инициализации','не обоснованы'],['замена — обоснованный']),
    ('can.1',2104,'prepare',['SILENT','не обоснованы'],['осмотрите выводы']),
    ('can.2',1006,'prepare',['служебную связь','ID','не обоснованы'],['осмотрите выводы']),
    ('uart.j7.rx',2001,'uart_receive',['Telem1 / Ser1','TX → RX','служебный','резисторы/защиту','схеме'],[]),
    ('i2c.j5',2201,'i2c_echo',['подтяжек','SCL','SDA'],[]),
    ('sd.rw',3301,'prepare',['пропуск','не установлена'],['пайку']),
    ('sd.rw',3304,'sd_read',['картой','питание слота','пайку','не IMU'],[]),
    ('imu.0.stream',3003,'sensor',['замороженные','питание','CS','замену'],[]),
    ('baro.0.stream',3007,'sensor',['воздуха','давление','свежесть'],[]),
    ('heater.warmup',3103,'heater',['охлаждения','защиту не обходите','OFF'],[]),
    ('heater.current',3105,'heater',['IMU0','температурном запрете','не считаются'],[]),
    ('stress.combined',2502,'telemetry',['сырой код','калибровки','амперы не определены'],[]),
    ('stress.combined',3402,'power',['отключите питание','полярность','локализованный'],[]),
    ('ram.scratch',3702,'ram',['выделенная область','образа','не обоснована'],[]),
    ('rcin.ppm',2401,'rcin',['Тестер → полётник','протокол','пропуск'],[]),
    ('osd.video',0,'manual',['Камера → CAM','обвязки'],[]),
    ('led.visual',3501,'manual',['LED','полярность','резистор'],[]),
    ('safety.button',3503,'manual',['кнопку и LED','нажатии','пропуск'],[]),
    ('buzzer.audio',3502,'manual',['зуммер','полярность','пропуск'],[]),
    ('usb.dut',3601,'usb',['линиями данных','DFU','обвязку'],[]),
    ('swd.external',3603,'swd',['SWDIO','защиту','не меняйте'],[]),
])
def test_repair_steps_distinguish_preparation_software_and_local_hardware(key,code,stage,required,absent):
    test=next(t for t in catalog('v2') if t.id==key)
    result=Result(state='manual_failed' if not code else 'failed',code=code,stage=stage)
    info=explain(test,result,'v2')
    text=' '.join(info['checks'])
    assert 3 <= len(info['checks']) <= 5
    assert all(word in text for word in required), text
    assert all(word not in text for word in absent), text


def test_every_module_has_advice_but_non_failures_and_optional_skips_never_recommend_repair():
    for test in catalog('v2'):
        advice = explain(test,Result(state='manual_failed'), 'v2')['checks']
        if test.applicable:
            assert 3 <= len(advice) <= 5
        else:
            assert advice == []  # Known revision limitation is not a request for repair.
        for state in ('passed','manual_passed','skipped','unavailable','not_tested','running','needs_action'):
            assert explain(test,Result(state=state,evidence={'optional_not_run':test.optional}),'v2')['checks']==[]
