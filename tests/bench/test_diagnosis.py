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
    assert 'I²C4 в этой ревизии не работает' in info['checks'][0]
    assert info['observed'] == result.detail
