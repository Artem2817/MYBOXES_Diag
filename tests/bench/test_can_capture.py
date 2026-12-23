"""Local register-capture regressions; the fixture does not emulate CAN silicon."""
import json
from pathlib import Path
import subprocess
import sys

from test_tester_state import tester_binary  # Reuse the production tester fixture.

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'pc'))
from mybox_bench.protocol import Parser
from mybox_bench.session import Cycle, Session


def test_capture_first_fault_nonce_reset_quiet_once_before_dut_cleanup(tmp_path):
    fixture = (ROOT/'tests/bench/native/dut.cpp').read_text()
    fixture = fixture.replace('int main(int argc,char **argv)', 'int native_scenario(int argc,char **argv)')
    fixture = fixture.rstrip()[:-1] + '\n return 0;\n}\n'
    # Instrument the fake peripheral cleanup, preserving the production stop() order.
    cleanup = 'void DutHardware::stop() { controlled_heat=false; armed=heating=false; heat_output=0; }'
    assert cleanup in fixture, 'Instrument the actual native cleanup implementation'
    fixture = fixture.replace(cleanup, r'''
void DutHardware::stop() {
    if(work.mode==Mode::Can) {
        assert(bench_rtt::state().capture[work.channel-1].valid);
        assert(!bench_rtt::state().context[work.channel-1].active);
    }
    peripheral_cleaned=true; controlled_heat=false; armed=heating=false; heat_output=0;
}''')
    (tmp_path/'build_id.h').write_text('#define MYBOX_DUT_BUILD_ID "host"\n')
    cpp = tmp_path/'capture.cpp'
    cpp.write_text('#include <cassert>\nbool peripheral_cleaned=false;\n' + fixture + r'''
unsigned capture_reads=0, quiet_reads=0;
extern "C" bool mybox_can_capture(uint8_t i,bool quiet,uint32_t *out) {
    assert(i==1 && work.mode==Mode::Can && !peripheral_cleaned);
    ++capture_reads;
    if(quiet) { ++quiet_reads; out[0]=0; out[1]=0x70f; out[2]=0; }
    for(unsigned n=3;n<32;n++) out[n]=0x100+n;
    return true;
}
int main() {
    setup();
    using namespace bench_rtt;
    begin(1,101); work.mode=Mode::Can; work.channel=2; peripheral_cleaned=false;
    fake_ms=1001; bench_can::irq(1,1,0);
    fake_ms=1002; bench_can::irq(1,2,0);
    mybox_can_first_snapshot(1,0,3,0x10010);
    error_locked(1,0x10010,3,0,1);
    const auto first=state().capture[1];
    assert(first.valid && first.source==1 && first.nonce==101);
    assert(first.value[0]==0 && first.value[1]==3 && first.value[2]==0x10010);
    assert(first.irq_ir==3 && first.irq_us==1001000);
    error_locked(1,0x20020,1,4,0);
    quiet_before_cleanup(1);
    assert(capture_reads==1 && quiet_reads==0 && state().capture[1].value[2]==0x10010);
    stop("first fault",2105);
    assert(peripheral_cleaned && capture_reads==1);
    char json[1024];
    assert(capture_json(1,"DUT1","host",0,json,sizeof(json)));
    puts(json);
    // A deliberate new attempt has a new capture, not the preceding fault.
    begin(1,102); work.mode=Mode::Can; work.channel=2; peripheral_cleaned=false;
    assert(!state().capture[1].valid && !state().context[1].irq_ir);
    stop("STOP command",0);
    assert(capture_reads==2 && quiet_reads==1 && peripheral_cleaned);
    assert(state().capture[1].source==2 && state().capture[1].nonce==102);
    quiet_before_cleanup(1); end(1,0,"duplicate stop");
    assert(capture_reads==2 && quiet_reads==1);
    assert(capture_json(1,"DUT1","host",0,json,sizeof(json)));
    puts(json);
    begin(1,103); work.mode=Mode::Can; work.channel=2; peripheral_cleaned=false;
    latch_locked(1,3);
    stop("aggregate fault",2105);
    assert(capture_reads==3 && quiet_reads==1 && state().capture[1].source==3);
    assert(capture_json(1,"DUT1","host",0,json,sizeof(json)));
    puts(json);
    begin(1,104); work.mode=Mode::Can; work.channel=2; peripheral_cleaned=false;
    push(1,FifoRx,0,0,0);
    quiet_before_cleanup(1);
    assert(capture_reads==4 && quiet_reads==1 && state().capture[1].source==4);
    assert(state().capture[1].value[1]==UINT32_MAX && state().capture[1].value[2]==UINT32_MAX);
    stop("active path cleanup",0);
}
''', encoding='utf-8')
    binary = tmp_path/('capture.exe' if sys.platform == 'win32' else 'capture')
    subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', '-I', str(tmp_path),
                    '-I', str(ROOT/'tests/bench/native'), '-I', str(ROOT/'firmware/bench_dut'),
                    '-I', str(ROOT/'firmware/bench_shared'), str(cpp), '-o', str(binary)], check=True)
    first, quiet, fallback = [json.loads(line) for line in subprocess.check_output([str(binary)]).decode().splitlines()]
    assert first['source'] == 1 and first['nonce'] == first['peer_request_id'] == 101
    assert first['phase'] == 'first_fault' and first['irq_ir_before_clear'] == 3
    assert first['values'][:3] == [0, 3, 0x10010]
    assert quiet['source'] == 2 and quiet['nonce'] == 102 and quiet['phase'] == 'before_cleanup'
    assert quiet['values'][:3] == [0, 0x70f, 0]
    assert fallback['source'] == 3 and fallback['phase'] == 'first_fault' and fallback['nonce'] == 103
    assert fallback['values'][:3] == [0xFFFFFFFF] * 3
    assert all(len(record['values']) == 32 for record in (first, quiet, fallback))


def test_dut_snapshot_forwarded_by_tester_saved_without_current_pc_test(tester_binary, tmp_path):
    parser = Parser()
    frames = parser.feed(subprocess.check_output([str(tester_binary), 'can_snapshot_forward']))
    assert parser.errors == 0
    snapshot_frame, = [f for f in frames if f.body.get('event') == 'can_snapshot']
    snapshot = snapshot_frame.body
    assert snapshot['role'] == 'dut' and snapshot['uid'] == 'DUT1'
    assert snapshot['build'] == 'dut-host-build' and snapshot['channel'] == 2
    assert snapshot['id'] == snapshot['nonce'] == snapshot['peer_request_id']
    assert snapshot['tester_request_id'] == 19 and snapshot['pc_request_id'] == 0
    assert snapshot['values'] == list(range(0x100, 0x120))
    session = Session()
    cycle = Cycle(session, lambda *args, **kwargs: 0)
    assert cycle.current is None
    cycle.handle(snapshot_frame)
    report = json.loads(json.dumps(session.report()))
    event, = [e for e in report['events'] if e['event'] == 'can_snapshot']
    stored = event['snapshot']
    assert all(stored[key] == value for key, value in snapshot.items())
    assert stored['registers']['IR'] == '0x00000100'
    assert stored['registers']['GPIOB_OTYPER'] == '0x00000111'
    assert stored['registers']['GPIOA_ODR'] == '0x0000011F'
    saved = session.save(tmp_path)
    disk = json.loads((saved/'report.json').read_text(encoding='utf-8'))
    assert next(e['snapshot'] for e in disk['events'] if e['event'] == 'can_snapshot') == stored


def test_driver_first_snapshot_precedes_abort_preserves_ecr_read_sequence(tmp_path):
    sys.path.insert(0, str(ROOT/'tools'))
    from bench_can_platform import _ERROR
    cpp = tmp_path/'driver_capture.cpp'
    cpp.write_text(r'''
#include <cassert>
#include <cstdint>
unsigned ecr_reads=0, psr_reads=0, snapshots=0;
bool abort_started=false, recording=true;
struct ReadEcr { operator uint32_t() { return ++ecr_reads==1 ? 0x10010U : 0x10U; } };
struct ReadPsr { operator uint32_t() { ++psr_reads; return 3U; } };
struct Registers { ReadEcr ECR; ReadPsr PSR; uint32_t IR=0,TXBRP=1; } registers;
bool mybox_can_active(uint8_t) { return recording; }
bool mybox_can_need_psr(uint8_t,uint32_t,uint32_t) { return true; }
void mybox_can_first_snapshot(uint8_t i,uint32_t ir,uint32_t psr,uint32_t ecr) {
    assert(!abort_started && i==1 && ir==0 && psr==3 && ecr==0x10010);
    assert(ecr_reads==2 && psr_reads==1); ++snapshots;
}
void poll() {
    auto *can_=&registers;
    const uint8_t self_index_=1;
    struct { uint32_t ecr=0; } stats;
''' + _ERROR.decode() + r'''
        // Represents the unchanged abort-on-error loop following the injected prefix.
        abort_started=true;
        assert(stats.ecr==0x10 && observed_ecr==0x10010 && observed_pending==(recording?1U:0U));
    }
}
int main() {
    poll(); assert(snapshots==1 && ecr_reads==2 && psr_reads==1 && abort_started);
    abort_started=false; recording=false; ecr_reads=psr_reads=snapshots=0;
    poll(); assert(snapshots==0 && ecr_reads==2 && psr_reads==0 && abort_started);
}
''', encoding='utf-8')
    binary = tmp_path/('driver_capture.exe' if sys.platform == 'win32' else 'driver_capture')
    subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', '-Werror', str(cpp), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True, timeout=10)
