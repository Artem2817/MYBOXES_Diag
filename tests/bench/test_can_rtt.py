"""Bounded CAN-only RTT logging, independent of physical SWD hardware."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import pytest

ROOT=Path(__file__).resolve().parents[2]


def test_rtt_ring_no_viewer_first_error_overflow_repeat_and_stop(tmp_path):
    cpp=tmp_path/'rtt.cpp'
    cpp.write_text(r'''
#include <cassert>
#include <string>
#include "bench_rtt.h"
bool viewer=false;
unsigned writes=0;
std::string captured;
extern "C" bool mybox_rtt_initialize() { return true; }
extern "C" unsigned mybox_rtt_write(const char *text,unsigned size) {
    writes++;
    if(!viewer) return 0;
    captured.append(text,size);
    return size;
}
int main() {
    using namespace bench_rtt;
    initialize("tester","test","UID");
    auto &s=state();
    // Nothing in the idle loop produces output or a heartbeat.
    const unsigned startup_writes=writes;
    for(unsigned n=0;n<100;n++) drain();
    assert(writes==startup_writes);
    begin(1,101);
    for(unsigned n=0;n<100;n++) push_locked(1,HardwareIrq,n);
    error_locked(1,0x10010,0x703,0x8000000,1);
    assert(s.first_pending[1] && s.first_error[1].value[1]==0x703);
    const unsigned pending=s.used;
    const unsigned before_irq_writes=writes;
    for(unsigned n=0;n<100;n++) push_locked(1,FifoRx,n);
    // Producers only copy fixed-size events, even when output is full.
    assert(writes==before_irq_writes && s.used==Capacity && s.dropped>0);
    for(unsigned n=0;n<100;n++) drain();
    assert(s.used==pending && s.first_pending[1] && s.output_busy==100);
    viewer=true;
    for(unsigned n=0;n<100;n++) drain();
    assert(!s.used && !s.first_pending[1]);
    assert(captured.find("event=ERROR")!=std::string::npos && captured.find("LEC=3")!=std::string::npos);
    assert(captured.find("nonce=101 ch=2")!=std::string::npos && captured.find("lost=0 ")==std::string::npos);
    assert(!needs_error_locked(1,0x10010,0x8000000));
    assert(needs_error_locked(1,0x10018,0x8000000));
    error_locked(1,0x10018,0x703,0x8000000,1);
    end(1,2105,"controller error");
    for(unsigned n=0;n<20;n++) drain();
    const unsigned ended_writes=writes;
    push_locked(1,HardwareIrq,123);
    for(unsigned n=0;n<100;n++) drain();
    assert(writes==ended_writes && captured.find("reason=controller error")!=std::string::npos);
    // New attempts retain nonce identity and keep the first new error.
    begin(1,102);
    push(1,RxCheck,0x6a1,8,102,102^0xa55a3cc3,1);
    error_locked(1,0x10020,0x703,0x8000000,1);
    end(1,0,"STOP command");
    for(unsigned n=0;n<20;n++) drain();
    assert(captured.find("nonce=102 ch=2")!=std::string::npos);
    assert(captured.find("event=RX_CHECK")!=std::string::npos);
    assert(captured.find("reason=STOP command")!=std::string::npos);
    begin(1,103);
    push(1,RxCheck,0x6a1,2);
    drain(); drain();
    assert(captured.find("rx_nonce=not_captured rx_check=not_captured")!=std::string::npos);
    // Replacing an unconsumed reserved error is explicitly counted.
    viewer=false;
    begin(0,200); error_locked(0,1,3,4,0);
    const auto lost=s.dropped;
    end(0,0,"cancel");
    begin(0,201); error_locked(0,2,3,4,0);
    assert(s.dropped==lost+1 && s.first_error[0].nonce==201);
    return 0;
}
''',encoding='utf-8')
    binary=tmp_path/('rtt.exe' if sys.platform=='win32' else 'rtt')
    subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-Werror',
                    '-I',str(ROOT/'tests/bench/native'),'-I',str(ROOT/'firmware/bench_shared'),
                    str(cpp),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True,timeout=10)


def test_official_rtt_sources_and_channel_zero_skip_mode(tmp_path):
    shared=ROOT/'firmware/bench_shared'
    source=json.loads((shared/'SEGGER_RTT_SOURCE.json').read_text())
    for item in source['files']:
        assert hashlib.sha256((shared/item['path']).read_bytes()).hexdigest()==item['sha256']
    cpp=tmp_path/'official.c'
    cpp.write_text(r'''
#include <assert.h>
#include <string.h>
#include "SEGGER_RTT.h"
int main(void) {
    SEGGER_RTT_Init();
    assert(_SEGGER_RTT.aUp[0].SizeOfBuffer==4096);
    assert(_SEGGER_RTT.aUp[0].Flags==SEGGER_RTT_MODE_NO_BLOCK_SKIP);
    char text[400]; memset(text,'C',sizeof(text));
    for(unsigned i=0;i<10;i++) assert(SEGGER_RTT_WriteSkipNoLock(0,text,sizeof(text))==1);
    const unsigned before=_SEGGER_RTT.aUp[0].WrOff;
    // No debugger consumer, no waits and no partial writes on a full channel 0.
    for(unsigned i=0;i<10000;i++) assert(SEGGER_RTT_WriteSkipNoLock(0,text,sizeof(text))==0);
    assert(_SEGGER_RTT.aUp[0].WrOff==before);
    _SEGGER_RTT.aUp[0].RdOff=before;
    assert(SEGGER_RTT_WriteSkipNoLock(0,text,sizeof(text))==1);
    return 0;
}
''',encoding='ascii')
    binary=tmp_path/('official.exe' if sys.platform=='win32' else 'official')
    subprocess.run(['gcc','-std=c11','-I',str(shared),'-include',str(shared/'bench_rtt_config.h'),
                    str(cpp),str(shared/'SEGGER_RTT.c'),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True,timeout=10)


def test_rtt_platform_and_driver_preserve_read_owners_and_restore(tmp_path,monkeypatch):
    sys.path.insert(0,str(ROOT/'tools'))
    import bench_rtt_platform as layout
    from bench_rtt_platform import _SECTION, _MPU
    from bench_can_platform import _ERROR, _HOOKS
    assert b'(NOLOAD)' in _SECTION and b'ORIGIN(ram0)' in _SECTION
    assert b'8192' in _SECTION and b'KEEP(*(.bench_rtt.cb))' in _SECTION
    assert b'MPU_REGION_4' in _MPU and b'MPU_RASR_SIZE_8K' in _MPU
    assert _ERROR.count(b'can_->ECR')==2
    assert _ERROR.count(b'can_->PSR')==1
    assert b'mybox_can_need_psr(self_index_,observed_ecr,observed_ir)' in _ERROR
    # Periodic snapshots deliberately avoid PSR/ECR and do not write IR W1C.
    executable=b'\n'.join(line for line in _HOOKS.splitlines() if not line.lstrip().startswith(b'//'))
    assert b'->PSR' not in executable and b'->ECR' not in executable
    assert b'->IR =' not in executable
    linker=tmp_path/layout._PATH
    linker.parent.mkdir(parents=True)
    original=b'SECTIONS\n{\n'+layout._MARK+b'\n}\n'
    linker.write_bytes(original)
    hw=tmp_path/'dedicated-hwdef.dat'
    hw.write_bytes(b'BOARD_DIAGNOSTIC\n')
    monkeypatch.setattr(layout.subprocess,'check_output',lambda *args,**kwargs:original)
    with pytest.raises(RuntimeError,match='simulated build failure'):
        with layout.bench_rtt_platform(tmp_path,hw):
            assert _SECTION in linker.read_bytes() and _MPU in hw.read_bytes()
            raise RuntimeError('simulated build failure')
    assert linker.read_bytes()==original and hw.read_bytes()==b'BOARD_DIAGNOSTIC\n'


@pytest.mark.parametrize('role,scenario',[
    ('tester','can2_early_aggregate_dar_send'),('dut','can_error'),
])
def test_production_can_state_machine_emits_role_nonce_and_final_reason(tmp_path,role,scenario):
    fixture=(ROOT/f'tests/bench/native/{role}.cpp').read_text()
    fixture=fixture.replace('int main(int argc,char **argv)', 'int native_scenario(int argc,char **argv)')
    fixture=fixture.rstrip()[:-1]+'\n return 0;\n}\n'
    (tmp_path/'build_id.h').write_text('#define MYBOX_BENCH_BUILD_ID "host"\n#define MYBOX_DUT_BUILD_ID "host"\n')
    cpp=tmp_path/'rtt_state.cpp'
    cpp.write_text(r'''
#include <cassert>
#include <string>
std::string captured;
extern "C" bool mybox_rtt_initialize() { return true; }
extern "C" unsigned mybox_rtt_write(const char *text,unsigned size) { captured.append(text,size); return size; }
''' + fixture + r'''
int main(int argc,char **argv) {
    assert(native_scenario(argc,argv)==0);
    for(unsigned n=0;n<100;n++) bench_rtt::drain();
    assert(captured.find("CAN_BOOT role=")!=std::string::npos);
    assert(captured.find("CAN_BOOT role=",captured.find("CAN_BOOT role=")+1)==std::string::npos);
    assert(captured.find("event=PREP")!=std::string::npos);
    assert(captured.find("event=END")!=std::string::npos);
    assert(captured.find("code=0x00000839")!=std::string::npos); // 2105
    assert(captured.find("reason=")!=std::string::npos);
    assert(captured.find("event=NO_CAPTURE")!=std::string::npos); // Host model has no silicon registers.
    const unsigned size=captured.size();
    for(unsigned n=0;n<100;n++) bench_rtt::drain();
    assert(captured.size()==size);
    return 0;
}
''',encoding='utf-8')
    binary=tmp_path/('rtt_state.exe' if sys.platform=='win32' else 'rtt_state')
    subprocess.run(['g++','-std=c++17','-Wall','-Wextra','-I',str(tmp_path),
                    '-I',str(ROOT/'tests/bench/native'),'-I',str(ROOT/f'firmware/bench_{role}'),
                    '-I',str(ROOT/'firmware/bench_shared'),str(cpp),'-o',str(binary)],check=True)
    subprocess.run([str(binary),scenario],check=True,capture_output=True,timeout=10)
