"""Compile the allocator code injected into the pinned H743 driver against register doubles."""
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
from bench_can_platform import _H7_RAM_LAYOUT


_PREFIX = '''
#include <cstdint>
#include <stdexcept>

namespace AP_HAL {
[[noreturn]] void panic(const char *text) { throw std::runtime_error(text); }
}

constexpr uint32_t SRAMCAN_BASE=0x4000AC00U;
constexpr uint32_t FDCAN_MESSAGE_RAM_WORDS=2560U;
constexpr uint32_t FDCAN_FRAME_BUFFER_SIZE=18U;
constexpr uint32_t FDCAN_NUM_RXFIFO0_SIZE=108U;
constexpr uint32_t FDCAN_TX_FIFO_BUFFER_SIZE=126U;
constexpr uint32_t words_per_interface=FDCAN_NUM_RXFIFO0_SIZE+FDCAN_TX_FIFO_BUFFER_SIZE;

struct Registers {
    uint32_t RXESC{}, TXESC{}, RXF0C{}, TXBC{};
};

struct CANIface {
    static uint32_t FDCANMessageRAMOffset_;
    struct {
        uint32_t RxFIFO0SA{}, TxFIFOQSA{}, EndAddress{};
    } MessageRam_;
    Registers registers;
    Registers *can_=&registers;
    void setupMessageRam();
};
uint32_t CANIface::FDCANMessageRAMOffset_=0;

void CANIface::setupMessageRam() {
'''

_SCENARIO = '''
}
int main() {
    CANIface can1,can2;
    can1.setupMessageRam();
    can2.setupMessageRam();
    if (can1.registers.RXF0C!=0x00060000 || can1.registers.TXBC!=0x070001b0 ||
        can2.registers.RXF0C!=0x000603a8 || can2.registers.TXBC!=0x07000558) return 1;

    // Run the allocation step that init() calls when an already initialized
    // interface enters bus-off. Also clear the register doubles to check reprogramming.
    for (unsigned retry=0;retry<20;retry++) {
        can2.registers={};
        can1.registers={};
        can2.setupMessageRam();
        can1.setupMessageRam();
        if (CANIface::FDCANMessageRAMOffset_!=2*words_per_interface ||
            can2.registers.RXF0C!=0x000603a8 || can2.registers.TXBC!=0x07000558 ||
            can2.registers.RXESC!=0x777 || can2.registers.TXESC!=7 ||
            can1.registers.RXF0C!=0x00060000 || can1.registers.TXBC!=0x070001b0) return 2;
    }

    CANIface last,overflow;
    CANIface::FDCANMessageRAMOffset_=FDCAN_MESSAGE_RAM_WORDS-words_per_interface;
    last.setupMessageRam();
    if (CANIface::FDCANMessageRAMOffset_!=2560 || last.MessageRam_.EndAddress!=0x4000D400) return 3;
    try {
        overflow.setupMessageRam();
    } catch (const std::runtime_error&) {
        return overflow.MessageRam_.EndAddress==0 && overflow.registers.TXBC==0 &&
               CANIface::FDCANMessageRAMOffset_==2560 ? 0 : 4;
    }
    return 5;
}
'''


def test_h743_can_reinit_reuses_message_ram_and_checks_exact_boundary(tmp_path):
    source = tmp_path / 'fdcan_message_ram.cpp'
    source.write_text(_PREFIX + _H7_RAM_LAYOUT.decode() + _SCENARIO, encoding='ascii')
    binary = tmp_path / ('fdcan_message_ram.exe' if sys.platform == 'win32' else 'fdcan_message_ram')
    subprocess.run(['g++', '-std=c++17', '-Wall', '-Wextra', str(source), '-o', str(binary)], check=True)
    subprocess.run([str(binary)], check=True)
