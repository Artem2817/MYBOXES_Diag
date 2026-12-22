"""Exercise the Mini 1.2 experimental Message RAM layout and report signature."""
from base64 import b64encode
from pathlib import Path
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT/'tools'), str(ROOT/'pc')]
from bench_can_platform import _CLASSIC_RAM_LAYOUT, _CLASSIC_TIMING
from mybox_bench.can_trace import _WORDS, decode_trace


_CPP = '''
#include <algorithm>
#include <cstdint>

static uint32_t message_ram[2560];
static const uintptr_t SRAMCAN_BASE=reinterpret_cast<uintptr_t>(message_ram);
constexpr uint32_t FDCAN_MESSAGE_RAM_WORDS=2560U;
constexpr uint32_t FDCAN_FRAME_BUFFER_SIZE=4U;
constexpr uint32_t FDCAN_RXF0C_F0S_Pos=16;
constexpr uint32_t FDCAN_TXBC_NDTB_Pos=16;
constexpr uint32_t FDCAN_CCCR_INIT=1, FDCAN_CCCR_CCE=2, FDCAN_CCCR_DAR=64;
constexpr uint32_t FDCAN_NBTP_NTSEG1_Pos=8, FDCAN_NBTP_NTSEG2_Pos=0;
constexpr uint32_t FDCAN_GFC_RRFE=1, FDCAN_GFC_RRFS=2;
constexpr uint8_t can_interfaces[]={0,1};
void __DSB() {}

struct Registers {
    uint32_t CCCR{},NBTP{},GFC{};
    uint32_t SIDFC{},XIDFC{},RXESC{},TXESC{},RXF0C{},RXF1C{},TXBC{},TXEFC{};
};

struct CANIface {
    explicit CANIface(uint8_t index) : self_index_(index) {}
    uint8_t self_index_;
    uint32_t _bitrate{},_fdbitrate{};
    struct {
        uintptr_t RxFIFO0SA{},TxFIFOQSA{},EndAddress{};
    } MessageRam_;
    Registers registers;
    Registers *can_=&registers;
    void setupMessageRam();
    bool configure(uint32_t bitrate,uint32_t fdbitrate);
};

void CANIface::setupMessageRam() {
'''

_SCENARIO = '''
    setupMessageRam();
    return true;
}
int main() {
    CANIface can1(0),can2(1);
    std::fill_n(message_ram,32,0xffffffff);
    if (!can2.configure(500000,2000000) || message_ram[0]!=0xffffffff || message_ram[16]!=0) return 1;
    if (can2.registers.CCCR!=0x43 || can2.registers.NBTP!=0xc01 || can2.registers.GFC!=3 ||
        can2.registers.RXF0C!=0x30040 || can2.registers.TXBC!=0x10070 || can2._fdbitrate!=0) return 2;
    message_ram[16]=0xaabb;
    if (!can1.configure(500000,0) || can1.registers.RXF0C!=0x30000 ||
        can1.registers.TXBC!=0x10030 || message_ram[16]!=0xaabb) return 3;
    message_ram[0]=0xccdd;
    for (unsigned i=0;i<20;i++) {
        if (!can2.configure(500000,0) || message_ram[0]!=0xccdd ||
            can2.MessageRam_.EndAddress-SRAMCAN_BASE!=0x80 || can2.registers.TXBC!=0x10070) return 4;
    }
    if (can2.configure(1000000,0)) return 5;
    return 0;
}
'''


def test_classic_can_config_matches_ram_reference_and_keeps_regions_disjoint(tmp_path):
    source = tmp_path/'classic_can.cpp'
    source.write_text(_CPP + _CLASSIC_RAM_LAYOUT.decode() + '\n}\nbool CANIface::configure(uint32_t bitrate,uint32_t fdbitrate) {\n'
                      + _CLASSIC_TIMING.decode() + _SCENARIO, encoding='ascii')
    binary = tmp_path/('classic_can.exe' if sys.platform=='win32' else 'classic_can')
    subprocess.run(['g++','-std=c++17','-Wall','-Wextra',str(source),'-o',str(binary)],check=True)
    subprocess.run([str(binary)],check=True)


def test_trace_distinguishes_confirmed_classic_hse_from_clock_or_silent_mismatch():
    values = dict.fromkeys(_WORDS,0)
    values.update(schema=1,logical=2,valid=18,clock=8000000,CCCR=0x40,NBTP=0xc01,GFC=3,
                  RXF0C=0x30040,TXBC=0x10070,rcc_cr=1<<17,init_exit_ms=1,init_exit_cccr=0x43)
    def trace(**override):
        row = values | override
        raw = struct.pack(f'<{len(_WORDS)}I',*(row[name] for name in _WORDS))
        return decode_trace(b64encode(raw).decode(),'dut','v2',2,45)
    ready = trace()['ready']
    assert ready['nominal_bitrate']==500000 and ready['backend_proof']['ready_signature_match']
    assert trace()['init_exit']['registers']['CCCR']['decoded']['INIT']
    assert ready['backend_proof']['init_exit_verified']
    reused = trace(init_exit_ms=0xffffffff,init_exit_cccr=0)
    assert reused['init_exit'] is None
    assert reused['ready']['backend_proof']['ready_signature_match']
    assert reused['ready']['backend_proof']['init_exit_verified'] is None
    for changed in ({'rcc_d2ccip1r':1<<28},{'ccu_ccfg':1<<16},{'init_exit_gpio':1},{'CCCR':0x300}):
        assert not trace(**changed)['ready']['backend_proof']['ready_signature_match']
