// SPDX-License-Identifier: GPL-3.0-or-later
#include <AP_HAL/AP_HAL.h>
#include <hal.h>
#include "bench_rtt_config.h"
#include "SEGGER_RTT.h"

extern "C" bool mybox_rtt_initialize();
extern "C" unsigned mybox_rtt_write(const char *, unsigned);

extern "C" bool mybox_rtt_initialize() {
    // board.c configures this region before C/C++ runtime initialization.
    // Evict any cache lines inherited from an earlier boot stage before RTT init.
    SCB_CleanInvalidateDCache_by_Addr(reinterpret_cast<uint32_t *>(0x30000000U),8192);
    __DSB();
    __ISB();
    SEGGER_RTT_Init();
    return true;
}

extern "C" unsigned mybox_rtt_write(const char *text, unsigned size) {
    // There is one producer, in the main loop. This official API never waits
    // and never takes the SEGGER IRQ lock while copying output.
    // RTT 7.50 returns a boolean success value, not the byte count.
    return SEGGER_RTT_WriteSkipNoLock(0,text,size) ? size : 0U;
}
