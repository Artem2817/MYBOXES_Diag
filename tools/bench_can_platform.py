"""Install the read-only CAN observation hook into a dedicated diagnostic build tree."""
from contextlib import contextmanager
import hashlib
import subprocess


_PATH = 'libraries/AP_HAL_ChibiOS/CANFDIface.cpp'
_ORIGINAL = b'    const uint8_t cel = can_->ECR >> 16;\n\n    if (cel != 0) {\n        stats.ecr = can_->ECR;'
_POLL = b'void CANIface::pollErrorFlagsFromISR()\n'
_TAP = b'''    const uint32_t observed_ecr = can_->ECR;
    const uint8_t cel = observed_ecr >> 16;

    if (cel != 0) {
        stats.ecr = can_->ECR;'''
_POLL_END = b'        }\n    }\n}\n\nvoid CANIface::pollErrorFlags()'
_OBSERVED_END = b'''        }
        if (mybox_can_trace_want(self_index_)) {
            mybox_can_trace_event(self_index_, observed_ecr, can_->PSR);
        }
    }
}

void CANIface::pollErrorFlags()'''
_DECLARATIONS = b'extern "C" bool mybox_can_trace_want(uint8_t);\nextern "C" void mybox_can_trace_event(uint8_t, uint32_t, uint32_t);\n'


@contextmanager
def bench_can_platform(checkout):
    """Keep the original ECR reads, interrupt order and CAN settings intact."""
    path = checkout / _PATH
    original = path.read_bytes()
    pinned = subprocess.check_output(['git', 'show', f'HEAD:{_PATH}'], cwd=checkout)
    if original != pinned or any(original.count(mark) != 1 for mark in (_ORIGINAL, _POLL, _POLL_END)):
        raise ValueError('Use a clean CAN driver in the pinned diagnostic build checkout')
    instrumented = original.replace(_ORIGINAL, _TAP).replace(_POLL, _DECLARATIONS + _POLL).replace(_POLL_END, _OBSERVED_END)
    path.write_bytes(instrumented)
    try:
        yield hashlib.sha256(instrumented).hexdigest()
    finally:
        path.write_bytes(original)
