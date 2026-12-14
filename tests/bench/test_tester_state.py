from pathlib import Path
import subprocess
import sys
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'pc'))
from mybox_bench.protocol import Parser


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
