// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <hal.h>
#include <stdio.h>
#include "fields.h"

namespace bench_can {

struct Trace {
    bool recording = false;
    uint32_t psr = UINT32_MAX;
    uint32_t ecr = UINT32_MAX;
    uint32_t sends = 0;
    uint32_t first_tx_available = 0;
    // 0: no attempt, 1: queued, 2: no TX space, 3: send rejected.
    uint32_t first_send = 0;
};

inline Trace &slot(unsigned index) {
    static Trace traces[2]{};
    return traces[index];
}

inline void arm(unsigned index) {
    chSysLock();
    slot(index) = Trace{};
    slot(index).recording = true;
    chSysUnlock();
}

// Called only by the FDCAN error poll, which already owns the driver lock.
inline bool awaiting_event(unsigned index) {
    return index < 2 && slot(index).recording && slot(index).ecr == UINT32_MAX;
}

inline void capture(unsigned index, uint32_t ecr, uint32_t psr) {
    if (awaiting_event(index)) {
        slot(index).ecr = ecr;
        slot(index).psr = psr;
    }
}

inline void sent(unsigned index, bool writable, int16_t rc) {
    chSysLock();
    auto &trace = slot(index);
    if (!trace.sends++) {
        trace.first_tx_available = writable;
        trace.first_send = rc > 0 ? 1 : rc == 0 ? 2 : 3;
    }
    chSysUnlock();
}

inline Trace snapshot(unsigned index) {
    chSysLock();
    const Trace trace = slot(index);
    chSysUnlock();
    return trace;
}

inline void wire(char *out, size_t cap, const Trace &trace, bool silent_pin) {
    snprintf(out,cap,"{\"psr\":%lu,\"ecr\":%lu,\"sends\":%lu,\"first_tx_available\":%lu,\"first_send\":%lu,\"silent_pin\":%u}",
             (unsigned long)trace.psr,(unsigned long)trace.ecr,(unsigned long)trace.sends,
             (unsigned long)trace.first_tx_available,(unsigned long)trace.first_send,unsigned(silent_pin));
}

inline bool decode(const bench::Fields &fields, Trace &trace, bool &silent_pin) {
    const auto *raw=fields.find("trace");
    char body[192];
    if(!raw || !raw->size || raw->size>=sizeof(body)) { return false; }
    memcpy(body,raw->value,raw->size);
    body[raw->size]=0;
    bench::Fields nested;
    uint32_t silent=0;
    if(!nested.parse(body) || !nested.uint32("psr",trace.psr) || !nested.uint32("ecr",trace.ecr) ||
       !nested.uint32("sends",trace.sends) || !nested.uint32("first_tx_available",trace.first_tx_available) ||
       !nested.uint32("first_send",trace.first_send) || !nested.uint32("silent_pin",silent) ||
       trace.first_tx_available>1 || trace.first_send>3 || silent>1) { return false; }
    silent_pin=silent!=0;
    return true;
}

inline void report(char *out, size_t cap, const Trace &trace, bool silent_pin) {
    if(trace.ecr==UINT32_MAX) {
        snprintf(out,cap,"{\"event\":null,\"sends\":%lu,\"first_tx_available\":%lu,\"first_send\":%lu,\"silent_pin\":%u}",
                 (unsigned long)trace.sends,(unsigned long)trace.first_tx_available,(unsigned long)trace.first_send,unsigned(silent_pin));
        return;
    }
    snprintf(out,cap,"{\"event\":{\"lec\":%u,\"cel\":%u,\"tec\":%u,\"rec\":%u,\"bus_off\":%s,\"psr\":%lu,\"ecr\":%lu},\"sends\":%lu,\"first_tx_available\":%lu,\"first_send\":%lu,\"silent_pin\":%u}",
             unsigned(trace.psr&7U),unsigned((trace.ecr>>16)&255U),unsigned(trace.ecr&255U),
             unsigned((trace.ecr>>8)&127U),trace.psr&(1U<<7)?"true":"false",
             (unsigned long)trace.psr,(unsigned long)trace.ecr,(unsigned long)trace.sends,
             (unsigned long)trace.first_tx_available,(unsigned long)trace.first_send,unsigned(silent_pin));
}

} // namespace bench_can

// Define once per image. The isolated platform build obtains CEL from the
// driver's first existing ECR read. The driver itself does not read PSR.
extern "C" bool mybox_can_trace_want(uint8_t index);
extern "C" void mybox_can_trace_event(uint8_t index,uint32_t ecr,uint32_t psr);

#define MYBOX_CAN_TRACE_HOOKS() \
    extern "C" bool mybox_can_trace_want(uint8_t index) { return bench_can::awaiting_event(index); } \
    extern "C" void mybox_can_trace_event(uint8_t index,uint32_t ecr,uint32_t psr) { bench_can::capture(index,ecr,psr); }
