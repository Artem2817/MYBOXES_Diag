"""Instrument only the clean pinned CAN driver in the isolated bench build."""
from contextlib import contextmanager
import hashlib
import subprocess


_PATH = 'libraries/AP_HAL_ChibiOS/CANFDIface.cpp'
_HOOKS = b'''extern "C" bool mybox_can_active(uint8_t);
extern "C" bool mybox_can_first_error(uint8_t);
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
    } else if (phase==3) {
        out[0]=r->TXFQS;
        out[1]=r->TXBRP;
    } else {
        return false;
    }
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
        const bool trace_first = trace_error && mybox_can_first_error(self_index_);
        const uint32_t observed_psr = trace_first ? can_->PSR : 0U;
        const uint32_t observed_ir = trace_first ? can_->IR : 0U;
        const uint32_t observed_pending = trace_first ? can_->TXBRP : 0U;'''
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



@contextmanager
def bench_can_platform(checkout):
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
    patched = patched.replace(marker, _HOOKS + marker)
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
    path.write_bytes(patched)
    try:
        yield hashlib.sha256(patched).hexdigest()
    finally:
        path.write_bytes(original)
