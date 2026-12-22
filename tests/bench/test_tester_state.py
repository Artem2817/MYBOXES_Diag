from pathlib import Path
import subprocess
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'pc'))
from mybox_bench.can_trace import expand_evidence
from mybox_bench.protocol import Parser
from mybox_bench.session import Result
from mybox_bench.catalog import tests_for as catalog
from mybox_bench.diagnosis import explain


@pytest.fixture(scope='module')
def tester_binary(tmp_path_factory):
    root = Path(__file__).resolve().parents[2]
    tmp = tmp_path_factory.mktemp('tester-native')
    (tmp/'build_id.h').write_text('#define MYBOX_BENCH_BUILD_ID "host-test"\n')
    binary = tmp/('tester.exe' if sys.platform == 'win32' else 'tester')
    subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra',
                    '-I', str(root/'tests/bench/native'), '-I', str(tmp),
                    '-I', str(root/'firmware/bench_tester'), '-I', str(root/'firmware/bench_shared'),
                    str(root/'tests/bench/native/tester.cpp'), '-o', str(binary)], check=True)
    return binary


@pytest.mark.parametrize('point', ['before', 'after', 'dar'])
def test_can2_early_failure_with_can1_control_and_peer_evidence(tester_binary, point):
    parser = Parser()
    frames = parser.feed(subprocess.check_output([str(tester_binary), f'can2_early_aggregate_{point}_send']))
    assert parser.errors == 0
    can1, can2 = [f.body for f in frames if f.body.get('event') == 'result']
    assert (can1['state'], can1['evidence']['can_replies']) == ('passed', 4)
    assert (can2['state'], can2['code'], can2['origin']) == ('failed', 2105, 'tester')
    assert can2['duration_ms'] in (23, 24)
    evidence = expand_evidence(can2['evidence'],'v2')
    snapshots = evidence['fdcan']
    assert snapshots['tester']['fdcan'] == 2 and snapshots['tester']['ready'] is not None
    assert evidence['can_replies'] == 0 and evidence['peer_ready']
    assert evidence['can_tester_trace']['silent_pin'] == 0
    test = next(test for test in catalog('v2') if test.id == 'can.2')
    result = Result(**{key: can2[key] for key in ('state', 'code', 'origin', 'stage', 'evidence')})
    diagnosis = explain(test, result, 'v2')
    actual = diagnosis['actual']
    assert ('0 → 0' if point == 'dar' else '0 → 1') in actual and 'тестере: 0' in actual
    if point == 'dar':
        assert 'отсутствие аппаратного ACK' in diagnosis['conclusion']
    if point in ('after','dar'):
        assert evidence['can_tester_trace']['event']['lec'] == 3
        assert evidence['can_tester_trace']['event']['tec'] == 8
        assert evidence['can_tester_trace']['first_send'] == 1
        assert evidence['can_dut_trace']['event'] is None
        assert snapshots['tester']['counters']['error_polls'] == 2 and snapshots['tester']['counters']['cel_sum'] == 3
        assert snapshots['tester']['first_error']['registers']['PSR']['decoded']['LEC_type'] == 'ACK'
        assert snapshots['tester']['first_send']['queued']
        header = snapshots['tester']['first_send']['first_message_ram_header']
        assert header['header0'] == '0x1A840000' and header['id'] == '0x6A1' and not header['FDF']
        assert snapshots['dut']['counters']['hardware_fifo_frames'] == 1
        assert snapshots['dut']['first_fifo_rx']['id'] == '0x456'
        assert snapshots['dut']['first_software_rx']['verdict'] == 'другой ID'
        assert 'DUT сообщил RX 0, подтверждённый TX 0' in actual and '(ACK)' in actual
    else:
        assert evidence['can_tester_trace']['sends'] == 0
        assert snapshots['tester']['first_send'] is None and snapshots['dut'] is None
        assert evidence['can_dut_rx'] is None and evidence['can_dut_tx'] is None
        assert 'Отчёт со счётчиками DUT не получен' in actual


def test_cancelled_can_attempt_has_its_own_trace_and_late_dut_is_ignored(tester_binary):
    parser = Parser()
    frames = parser.feed(subprocess.check_output([str(tester_binary), 'can_cancel_repeat']))
    assert parser.errors == 0
    stopped, repeated = (f.body for f in frames if f.body.get('event') == 'result')
    assert stopped['state'] == 'cancelled' and repeated['code'] == 2105
    initial = expand_evidence(stopped['evidence'],'v2')['fdcan']
    following = expand_evidence(repeated['evidence'],'v2')['fdcan']
    assert initial['tester']['attempt_nonce'] != following['tester']['attempt_nonce']
    assert initial['tester']['first_error'] is not None
    assert following['tester']['first_error'] is None and following['dut'] is None


@pytest.mark.parametrize('scenario,state,code', [
    ('uart_noise', 'failed', 2002), ('handoff_half', 'blocked', 1005),
    ('uart_extra', 'failed', 2002),
    ('uart_valid', 'passed', 0), ('uart_tx_valid', 'passed', 0),
    ('uart_tx_badcrc', 'failed', 2002), ('uart_tx_early', None, None),
    ('rcin_early', None, None), ('rcin_loss_early', None, None),
    ('rcin_loss_valid', 'passed', 0), ('rcin_valid', 'passed', 0),
    ('can_errors', 'failed', 2105), ('can_valid', 'passed', 0),
    ('can_no_proof', None, None), ('can_peer_failure', 'failed', 2105),
    ('can_proof_timeout', 'blocked', 1006),
    ('pwm_challenge', None, None), ('watchdog', None, None),
    ('pwm_jitter', 'failed', 2302), ('pwm_peer_forgery', None, None),
    ('i2c_noexchange', 'failed', 2203), ('i2c_valid', 'passed', 0),
    ('uid_handoff', 'blocked', 1008), ('wrong_uid', 'blocked', 1008),
    ('watchdog_late_ping', 'cancelled', 1005),
    ('manual_kept', 'needs_action', 9002),
    ('manual_reboot', 'blocked', 1004),
])
def test_production_state_machine(tester_binary, scenario, state, code):
    frames = Parser().feed(subprocess.check_output([str(tester_binary), scenario]))
    results = [f.body for f in frames if f.body.get('event') == 'result']
    if state is None:
        assert not results
    else:
        assert len(results) == 1
        assert (results[0]['state'], results[0]['code']) == (state, code)


@pytest.mark.parametrize('scenario',['manual_wrong_test','manual_late'])
def test_wrong_or_late_manual_confirmation_is_rejected_without_stopping_another_test(tester_binary,scenario):
    frames=Parser().feed(subprocess.check_output([str(tester_binary),scenario]))
    reply=[f.body for f in frames if f.kind==2 and f.body.get('id')==40][-1]
    assert reply['ok'] is False and reply['code']==1006
