from pathlib import Path
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'pc'))
from mybox_bench.catalog import tests_for as catalog
from mybox_bench.session import Result, Session
from mybox_bench.diagnosis import explain, recovery_text
from mybox_bench.readiness import start_problem


@pytest.mark.parametrize('profile',['v1','v2','v2_vib'])
def test_published_firmware_pair_is_compatible_for_every_profile(profile):
    s=Session(profile)
    s.tester=dict(role='tester',profile='v2_tester',version='0.3.5',protocol=3)
    s.dut=dict(role='dut',profile=profile,version='0.3.4',protocol=3,can_evidence=True)
    assert not start_problem(s)
    s.dut['profile']='v1' if profile!='v1' else 'v2'
    assert 'Выберите ревизию' in start_problem(s)


@pytest.mark.parametrize('profile,pin',[('v1',15),('v2',14),('v2_vib',14)])
def test_pwm_failure_uses_the_actual_dut_and_tester_pins(profile,pin):
    test=next(t for t in catalog(profile) if t.id=='pwm.1')
    text=recovery_text(test,Result(state='failed',code=2301),profile)
    assert f'платы J10/{pin}' in text and 'J10/14 тестера' in text


def test_unknown_error_and_missing_measurements_are_not_invented():
    test=next(t for t in catalog('v2') if t.id=='can.2')
    info=explain(test,Result(state='failed',code=8765,detail='<raw>'),'v2')
    assert info['node']=='CAN2 · J17'
    assert 'Неизвестный код 8765' in info['summary']
    assert info['observed']=='<raw>' and info['limitation']


def test_manual_failure_has_an_explanation_without_a_numeric_device_error():
    test=next(t for t in catalog('v2') if t.id=='osd.video')
    info=explain(test,Result(state='manual_failed',code=0),'v2')
    assert 'Оператор' in info['summary'] and any('J3/2' in x for x in info['checks'])


def test_control_timeout_is_not_reported_as_proven_can_defect():
    test=next(t for t in catalog('v2') if t.id=='can.1')
    info=explain(test,Result(state='blocked',code=1006),'v2')
    assert 'служебную связь' in info['checks'][0]
    assert 'само по себе не определяет' in info['limitation']
