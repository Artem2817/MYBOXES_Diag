// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <stdint.h>
#include <math.h>
namespace dut {
// Return 9002 for the normal end of a bounded action; other codes are faults.
inline uint16_t guard_reason(uint32_t now,uint32_t lease,uint32_t until,bool heating,uint32_t sample_ms,float temp) {
    if(uint32_t(now-lease)>750) return 1005;
    if(int32_t(now-until)>=0) return 9002;
    if(heating && (!sample_ms || uint32_t(now-sample_ms)>250 || !isfinite(temp) || temp<0)) return 3105;
    if(heating && temp>=50) return 3103;
    return 0;
}
}
