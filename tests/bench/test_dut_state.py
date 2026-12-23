from pathlib import Path
import subprocess
import sys
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'pc'))
from mybox_bench.can_trace import decode_trace
from mybox_bench.protocol import Parser


@pytest.fixture(scope='module')
def dut_binary(tmp_path_factory):
    root=Path(__file__).resolve().parents[2]
    tmp=tmp_path_factory.mktemp('dut-native')
    (tmp/'build_id.h').write_text('#define MYBOX_DUT_BUILD_ID "host-test"\n')
    binary=tmp/('dut.exe' if sys.platform=='win32' else 'dut')
    subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-I',str(root/'tests/bench/native'),
                    '-I',str(tmp),'-I',str(root/'firmware/bench_dut'),'-I',str(root/'firmware/bench_shared'),
                    str(root/'tests/bench/native/dut.cpp'),'-o',str(binary)],check=True)
    return binary


@pytest.mark.parametrize('scenario,state,code',[
    ('uart_rx_good','passed',0),('uart_rx_noise','failed',2002),('uart_tx_timing',None,None),
    ('uart_rx_extra','failed',2002),
    ('heat_control_bound','passed',0),
    ('bad_profile','blocked',1001),('manual','needs_action',9002),('safety','passed',0),
    ('sd_error','failed',3304),('rcin_good','passed',0),('rcin_loss','passed',0),('guard_latched','blocked',1005),
    ('buffered_stop','needs_action',9002),
    ('can_error','failed',2105),('sd_short_success','failed',3304),('selftest_bad_bits','failed',3005),('osd_late_fault','failed',3201),
])
def test_dut_production_state_machine(dut_binary,scenario,state,code):
    frames=Parser().feed(subprocess.check_output([str(dut_binary),scenario]))
    results=[f.body for f in frames if f.body.get('event')=='peer_result']
    if state is None: assert not results
    else:
        assert len(results)==1
        assert (results[0]['state'],results[0]['code'])==(state,code)


def test_can_proof_requires_confirmation_and_stable_window(dut_binary):
    frames=Parser().feed(subprocess.check_output([str(dut_binary),'can_proof']))
    observation, proof = frames
    assert observation.body['event'] == 'can_observation'
    trace = decode_trace(observation.body['fdcan'], 'dut', 'v2', 1, 33)
    assert trace['ready']['ms'] == 0 and trace['ready']['registers'] is None
    assert trace['first_error'] is None and trace['before_cleanup'] is not None
    assert trace['counters']['hardware_fifo_frames'] == 0
    body=proof.body
    assert body['event']=='can_result' and body['id']==33 and body['channel']==1
    assert body['rx_frames']==3 and body['tx_frames']==3 and body['errors']==0


def test_dut_acknowledges_stop_only_after_the_worker_releases_resources(dut_binary):
    frames = Parser().feed(subprocess.check_output([str(dut_binary), 'stop_worker_busy']))
    assert any(frame.kind == 2 and frame.body.get('id') == 44 and frame.body.get('ok') is True for frame in frames)
