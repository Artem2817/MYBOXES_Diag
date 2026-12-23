"""Instrument only the clean pinned CAN driver in the isolated bench build."""
from contextlib import contextmanager
import hashlib
import subprocess


_PATH = 'libraries/AP_HAL_ChibiOS/CANFDIface.cpp'
_HOOKS = b'''extern "C" void mybox_can_first_snapshot(uint8_t,uint32_t,uint32_t,uint32_t);
extern "C" bool mybox_can_active(uint8_t);
extern "C" bool mybox_can_need_psr(uint8_t,uint32_t,uint32_t);
extern "C" void mybox_can_error(uint8_t,uint32_t,uint32_t,uint32_t,uint32_t);
extern "C" void mybox_can_irq(uint8_t,uint32_t,uint32_t);
extern "C" void mybox_can_rx(uint8_t,uint8_t,uint32_t,uint32_t);
extern "C" void mybox_can_tx(uint8_t,uint32_t,uint32_t);

extern "C" bool mybox_can_sample(uint8_t index,uint8_t phase,uint32_t *out);
extern "C" bool mybox_can_sample(uint8_t index,uint8_t phase,uint32_t *out)
{
    if (index >= HAL_NUM_CAN_IFACES || !driver_initialised(index)) { return false; }
    const auto *r=CANIface::Can[index];
    // PSR and ECR are deliberately absent from periodic and manual snapshots.
    if (phase==0) {
        const uint32_t values[]={r->CCCR,r->IR,r->TXFQS,r->RXF0S,r->RXF1S};
        memcpy(out,values,sizeof(values));
    } else if (phase==1) {
        const uint32_t values[]={STM32_FDCANCLK,r->CCCR,r->TEST,r->NBTP,r->DBTP,r->GFC,r->SIDFC,r->XIDFC,
                                 r->XIDAM,r->IE,r->RXF0C,r->RXF1C,r->TXBC};
        memcpy(out,values,sizeof(values));
    } else if (phase==2) {
        const uint32_t values[]={r->CCCR,r->IR,r->TXFQS,r->TXBRP,r->TXBTO,r->TXBCF,r->RXF0S,r->RXF1S};
        memcpy(out,values,sizeof(values));
    } else if (phase==5) {
        const uint32_t values[]={r->IR,r->TXBTO,r->TXBCF,r->TXBRP};
        memcpy(out,values,sizeof(values));
    } else if (phase==3) {
        out[0]=r->TXFQS;
        out[1]=r->TXBRP;
    } else {
        return false;
    }
    return true;
}

'''
_CAPTURE = b'''extern "C" bool mybox_can_capture(uint8_t i,bool quiet,uint32_t *out) {
    if(i>=HAL_NUM_CAN_IFACES || !driver_initialised(i)) return false;
    const auto *r=CANIface::Can[i];
    if(quiet) { out[0]=r->IR; out[1]=r->PSR; out[2]=r->ECR; }
    else if(out[0]==UINT32_MAX) { out[0]=r->IR; }
    const uint32_t rest[]={r->CCCR,r->TEST,r->NBTP,r->RXF0S,r->RXF1S,r->TXFQS,r->TXBRP,r->TXBTO,r->TXBCF,r->IE,r->ILS,r->ILE,
        GPIOB->MODER,GPIOB->AFRL,GPIOB->OTYPER,GPIOB->OSPEEDR,GPIOB->PUPDR,GPIOB->IDR,GPIOD->MODER,GPIOD->ODR,GPIOD->IDR,
        RCC->CR,RCC->D2CCIP1R,RCC->APB1HENR,RCC->APB1HRSTR,RCC->AHB1ENR,FDCAN_CCU->CCFG,GPIOA->MODER,GPIOA->ODR};
    memcpy(out+3,rest,sizeof(rest)); return true;
}
'''
_GPIO = b'''extern "C" bool mybox_rtt_gpio(uint32_t *out);
extern "C" bool mybox_rtt_gpio(uint32_t *out)
{
    const uint32_t values[]={GPIOB->MODER,GPIOB->AFRL,GPIOB->IDR,
                            GPIOD->MODER,GPIOD->ODR,GPIOD->AFRL,GPIOD->IDR,
                            GPIOA->MODER,GPIOA->ODR,GPIOA->IDR,
                            RCC->CR,RCC->D2CCIP1R,
                            (RCC->APB1HENR & RCC_APB1HENR_FDCANEN) ? FDCAN_CCU->CCFG : UINT32_MAX};
    memcpy(out,values,sizeof(values));
    return true;
}

'''
_IRQ = b'    if (line_index == 0) {'
_RX = b'    //Acknowledge the FIFO entry we just read'
_TX = b'        //Set Add Request'
_ECR = b'    const uint8_t cel = can_->ECR >> 16;\n\n    if (cel != 0) {\n        stats.ecr = can_->ECR;'
_ERROR = b'''    const uint32_t observed_ecr = can_->ECR;
    const uint8_t cel = observed_ecr >> 16;

    if (cel != 0) {
        stats.ecr = can_->ECR;
        const bool trace_error = mybox_can_active(self_index_);
        const uint32_t observed_ir = trace_error ? can_->IR : 0U;
        const bool trace_first = trace_error && mybox_can_need_psr(self_index_,observed_ecr,observed_ir);
        const uint32_t observed_psr = trace_first ? can_->PSR : UINT32_MAX;
        const uint32_t observed_pending = trace_first ? can_->TXBRP : 0U;
        if(trace_first) mybox_can_first_snapshot(self_index_,observed_ir,observed_psr,observed_ecr);'''
_END = b'        }\n    }\n}\n\nvoid CANIface::pollErrorFlags()'

_H7_LIMIT = b'#define MESSAGE_RAM_END_ADDR 0x4000B5FC\n\n#elif defined(STM32G4)'
_IFACE_CONSTRUCTOR = b'    if (index >= HAL_NUM_CAN_IFACES) {'
_H7_RAM_START = b'    uint32_t num_elements = 0;\n\n    can_->RXESC = 0x777; '
_H7_RAM_END = b'#endif\n}\n\nvoid CANIface::handleTxCompleteInterrupt'
_H7_RAM_LAYOUT = b'''    constexpr uint32_t rx_elements = FDCAN_NUM_RXFIFO0_SIZE / FDCAN_FRAME_BUFFER_SIZE;
    constexpr uint32_t tx_elements = FDCAN_TX_FIFO_BUFFER_SIZE / FDCAN_FRAME_BUFFER_SIZE;
    static_assert(rx_elements <= 64 && tx_elements <= 32, "FDCAN queue size out of range");

    // A bus-off reinitialization rewrites the registers using this interface's old slice.
    if (MessageRam_.EndAddress == 0) {
        const uint32_t rx_start = FDCANMessageRAMOffset_;
        const uint32_t tx_start = rx_start + rx_elements * FDCAN_FRAME_BUFFER_SIZE;
        const uint32_t end = tx_start + tx_elements * FDCAN_FRAME_BUFFER_SIZE;
        if (end > FDCAN_MESSAGE_RAM_WORDS) {
            AP_HAL::panic("CANFDIface: Message RAM Overflow!");
            return;
        }
        MessageRam_.RxFIFO0SA = SRAMCAN_BASE + rx_start * sizeof(uint32_t);
        MessageRam_.TxFIFOQSA = SRAMCAN_BASE + tx_start * sizeof(uint32_t);
        MessageRam_.EndAddress = SRAMCAN_BASE + end * sizeof(uint32_t);
        FDCANMessageRAMOffset_ = end;
    }

    can_->RXESC = 0x777;
    can_->TXESC = 0x7;
    can_->RXF0C = (MessageRam_.RxFIFO0SA - SRAMCAN_BASE) | (rx_elements << 16);
    can_->TXBC = (MessageRam_.TxFIFOQSA - SRAMCAN_BASE) | (tx_elements << 24);
'''




# Bench-only register recipe from the successful H743 Mini 1.2 RAM test.
_CLASSIC_RAM_LAYOUT = b"""    constexpr uint32_t rx_elements = 3;
    constexpr uint32_t tx_elements = 1;
    constexpr uint32_t words_per_bus = (rx_elements + tx_elements) * FDCAN_FRAME_BUFFER_SIZE;
    static_assert(2 * words_per_bus <= FDCAN_MESSAGE_RAM_WORDS, "Bench FDCAN RAM allocation");

    const uint32_t offset = can_interfaces[self_index_] * words_per_bus * sizeof(uint32_t);
    const uint32_t tx_offset = offset + rx_elements * FDCAN_FRAME_BUFFER_SIZE * sizeof(uint32_t);
    MessageRam_.RxFIFO0SA = SRAMCAN_BASE + offset;
    MessageRam_.TxFIFOQSA = SRAMCAN_BASE + tx_offset;
    MessageRam_.EndAddress = SRAMCAN_BASE + offset + words_per_bus * sizeof(uint32_t);
    can_->SIDFC = 0;
    can_->XIDFC = 0;
    can_->RXESC = 0;
    can_->TXESC = 0;
    can_->RXF0C = offset | (rx_elements << FDCAN_RXF0C_F0S_Pos);
    can_->RXF1C = 0;
    can_->TXBC = tx_offset | (tx_elements << FDCAN_TXBC_NDTB_Pos);
    can_->TXEFC = 0;
    auto *ram = reinterpret_cast<volatile uint32_t *>(MessageRam_.RxFIFO0SA);
    for (uint32_t i=0; i<words_per_bus; i++) {
        ram[i] = 0;
    }
    __DSB();
"""

_CLASSIC_CLOCK = b"""        // Only change the FDCAN mux. The rest of the board keeps its PLL clocks.
        if (STM32_HSECLK != 8000000U || !(RCC->CR & RCC_CR_HSERDY)) {
            return false;
        }
        RCC->D2CCIP1R &= ~RCC_D2CCIP1R_FDCANSEL;
        // Match the RAM test's AF9 pad slew while preserving pin routing and pulls.
        GPIOD->OSPEEDR |= 3U | (3U << 2);
        GPIOB->OSPEEDR |= (3U << 10) | (3U << 12);
        RCC->APB1HENR |= RCC_APB1HENR_FDCANEN;
        (void)RCC->APB1HENR;
        RCC->APB1HRSTR |= RCC_APB1HRSTR_FDCANRST;
        (void)RCC->APB1HRSTR;
        RCC->APB1HRSTR &= ~RCC_APB1HRSTR_FDCANRST;
        if ((FDCAN_CCU->CCFG & FDCANCCU_CCFG_CDIV) != 0U) {
            return false;
        }"""

_CLASSIC_TIMING = b"""    if (bitrate != 500000U) {
        return false;
    }
    (void)fdbitrate;
    _bitrate = bitrate;
    _fdbitrate = 0;
    can_->CCCR = FDCAN_CCCR_INIT | FDCAN_CCCR_CCE | FDCAN_CCCR_DAR;
    can_->NBTP = (12U << FDCAN_NBTP_NTSEG1_Pos) | (1U << FDCAN_NBTP_NTSEG2_Pos);
    can_->GFC = FDCAN_GFC_RRFE | FDCAN_GFC_RRFS;

"""


def _replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f'Unexpected pinned FDCAN source near {old[:80]!r}')
    return source.replace(old,new)


def _replace_between(source, start, end, new):
    if source.count(start) != 1:
        raise ValueError(f'Unexpected pinned FDCAN interval start {start[:80]!r}')
    pos = source.index(start)
    stop = source.index(end,pos+len(start))
    return source[:pos] + new + source[stop:]


def _classic_can(source):
    source = _replace_once(source, _H7_RAM_LAYOUT, _CLASSIC_RAM_LAYOUT)
    source = _replace_once(source, b'#define FDCAN_FRAME_BUFFER_SIZE 18', b'#define FDCAN_FRAME_BUFFER_SIZE 4')
    source = _replace_once(source, b'extern "C" bool mybox_can_active(uint8_t);',
                           b'extern "C" bool mybox_can_active(uint8_t);\nextern "C" bool mybox_can_open_transceiver(uint8_t,uint32_t);')
    source = _replace_between(source, b'        RCC->APB1HENR  |= RCC_APB1HENR_FDCANEN;',
                              b'\n#endif', _CLASSIC_CLOCK)
    source = _replace_between(source, b'    /*\n     * CAN timings for this bitrate',
                              b'    //RX Config', _CLASSIC_TIMING)
    source = _replace_between(source, b'#if HAL_CANFD_SUPPORTED\n    can_->CCCR |= FDCAN_CCCR_FDOE',
                              b'    // finish initialisation here without filters',
                              b'    if (!mybox_can_open_transceiver(self_index_,can_->CCCR)) { return false; }\n\n')
    source = _replace_once(source, b'    if (frame.isErrorFrame() || (frame.dlc > 8 && !frame.isCanFDFrame()) ||\n        frame.dlc > 15) {',
                           b'    if (frame.isErrorFrame() || frame.isCanFDFrame() || frame.dlc > 8) {')
    source = _replace_between(source, b'        /*\n         * Seeking for an empty slot',
                              b'        // Copy Frame to RAM', b"""        constexpr uint8_t index = 0;
        if (can_->TXBRP & 1U) {
            stats.tx_overflow++;
            return 0;
        }

""")
    source = _replace_between(source, b'        if (frame.isCanFDFrame()) {\n            buffer[1]',
                              b'        // Write Frame to the message RAM',
                              b'        pending_tx_[index].canfd_frame = false;\n\n')
    source = _replace_once(source, b'        can_->TXBAR = (1 << index);',
                           b'        __DSB();\n        can_->TXBAR = (1 << index);')
    source = _replace_between(source, b'bool CANIface::canAcceptNewTxFrame() const',
                              b'/**\n * Total number of hardware failures',
                              b"""bool CANIface::canAcceptNewTxFrame() const
{
    return (can_->TXBC & FDCAN_TXBC_NDTB) != 0U && !(can_->TXBRP & 1U);
}

""")
    source = _replace_once(source, b'    for (uint8_t i = 0; i < AP_HAL::CANFrame::dlcToDataLength(frame.dlc); i++) {',
                           b'    const uint8_t bytes = MIN(8U,AP_HAL::CANFrame::dlcToDataLength(frame.dlc));\n'
                           b'    for (uint8_t i=0; i<bytes; i++) {')
    source = _replace_once(source, b'const uint32_t values[]={STM32_FDCANCLK,r->CCCR',
                           b'const uint32_t clock = !(RCC->D2CCIP1R & RCC_D2CCIP1R_FDCANSEL) &&\n'
                           b'                               (RCC->CR & RCC_CR_HSERDY) && !(FDCAN_CCU->CCFG & FDCANCCU_CCFG_CDIV)\n'
                           b'                               ? STM32_HSECLK : 0U;\n'
                           b'        const uint32_t values[]={clock,r->CCCR')
    return _replace_once(source, b'        out[1]=r->TXBRP;\n    } else {',
                         b'        out[1]=r->TXBRP;\n    } else if (phase==4) {\n'
                         b'        out[0]=RCC->CR;\n        out[1]=RCC->D2CCIP1R;\n        out[2]=FDCAN_CCU->CCFG;\n    } else {')


@contextmanager
def bench_can_platform(checkout, *, classic_hse=True):
    """Temporarily reuse H743 message RAM and observe the existing FDCAN error reads."""
    path = checkout / _PATH
    original = path.read_bytes()
    pinned = subprocess.check_output(['git', 'show', f'HEAD:{_PATH}'], cwd=checkout)
    marker = b'static inline void handleCANInterrupt'
    anchors = (marker, _IRQ, _RX, _TX, _ECR, _END, _H7_LIMIT, _IFACE_CONSTRUCTOR, _H7_RAM_START, _H7_RAM_END)
    if original != pinned or any(original.count(mark) != 1 for mark in anchors):
        raise ValueError('Use a clean CAN driver in the pinned diagnostic build checkout')
    start = original.index(_H7_RAM_START)
    end = original.index(_H7_RAM_END, start)
    patched = original[:start] + _H7_RAM_LAYOUT + original[end:]
    patched = patched.replace(_H7_LIMIT, b'#define FDCAN_MESSAGE_RAM_WORDS 2560U\n\n#elif defined(STM32G4)')
    patched = patched.replace(_IFACE_CONSTRUCTOR, b'    MessageRam_ = {};\n' + _IFACE_CONSTRUCTOR)
    patched = patched.replace(marker, _HOOKS + _CAPTURE + _GPIO + marker)
    patched = patched.replace(_IRQ, b'''    if (mybox_can_active(iface_index)) {
        const auto *r=CANIface::Can[iface_index];
        const uint32_t ir=r->IR;
        mybox_can_irq(iface_index,ir,line_index==1 && (ir&FDCAN_IR_TC) ? r->TXBTO : 0U);
    }
''' + _IRQ)
    # Count TC only on its owning IRQ line. The unmodified handler performs W1C.
    patched = patched.replace(b'mybox_can_irq(iface_index,ir,line_index==1', b'mybox_can_irq(iface_index,line_index==1 ? ir : ir & ~FDCAN_IR_TC,line_index==1')
    patched = patched.replace(_RX, b'''    if (mybox_can_active(self_index_)) {
        mybox_can_rx(self_index_,fifo_index,id,frame_ptr[1]);
    }

''' + _RX)
    patched = patched.replace(_TX, b'''        if (mybox_can_active(self_index_)) {
            mybox_can_tx(self_index_,buffer[0],buffer[1]);
        }
''' + _TX)
    patched = patched.replace(_ECR, _ERROR).replace(_END, b'''        }
        if (trace_error) {
            mybox_can_error(self_index_,observed_ecr,observed_psr,observed_ir,observed_pending);
        }
    }
}

void CANIface::pollErrorFlags()''')
    if classic_hse:
        patched = _classic_can(patched)
    path.write_bytes(patched)
    try:
        yield hashlib.sha256(patched).hexdigest()
    finally:
        path.write_bytes(original)
