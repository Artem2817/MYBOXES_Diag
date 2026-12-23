// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <AP_HAL/AP_HAL.h>
#include <hal.h>
#include <stdio.h>
#include "fields.h"
#include "bench_rtt.h"

extern "C" bool mybox_can_sample(uint8_t, uint8_t, uint32_t *) __attribute__((weak));
extern "C" bool mybox_can_active(uint8_t);
extern "C" bool mybox_can_need_psr(uint8_t,uint32_t,uint32_t);
extern "C" void mybox_can_error(uint8_t, uint32_t, uint32_t, uint32_t, uint32_t);
extern "C" void mybox_can_irq(uint8_t, uint32_t, uint32_t);
extern "C" void mybox_can_rx(uint8_t, uint8_t, uint32_t, uint32_t);
extern "C" void mybox_can_tx(uint8_t, uint32_t, uint32_t);
extern "C" bool mybox_can_open_transceiver(uint8_t, uint32_t);

namespace bench_can {

// Version 1 of the compact MBX3 diagnostic payload, mirrored by pc/can_trace.py.
enum Word : unsigned {
    Schema, BaselineGpio, BaseCCCR, BaseIR, BaseTXFQS, BaseRXF0S, BaseRXF1S,
    ReadyMs, ReadyGpio, Clock, CCCR, TEST, NBTP, DBTP, GFC, SIDFC, XIDFC, XIDAM, IE, RXF0C, RXF1C, TXBC,
    Sends, SendMs, SendId, SendMeta, SendResult, SendTXFQS, SendTXBRP,
    RxCount, RxMs, RxFifo, RxHeader0, RxHeader1, SoftwareRx, SoftwareVerdict, SoftwareId,
    IrSeen, TxComplete, TxMs, TxBTO,
    ErrorPolls, FirstErrorMs, PSR, ECR, ErrorIR, ErrorTXBRP, CelTotal,
    FinalMs, FinalGpio, EndCCCR, EndIR, EndTXFQS, EndTXBRP, EndTXBTO, EndTXBCF, EndRXF0S, EndRXF1S,
    Logical, Valid, TxHeader0, TxHeader1, TxHeaderValid, RccCr, RccD2ccip1r, CcuCcfg, InitExitMs, InitExitGpio, InitExitCCCR, Words
};
static_assert(Words % 3 == 0, "Complete base64 words");
constexpr unsigned Encoded = Words * 16 / 3;
constexpr uint32_t Missing = UINT32_MAX;
constexpr char Alphabet[] = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

struct Trace {
    bool recording = false;
    uint32_t started = 0;
    uint32_t word[Words]{};
};

inline Trace &slot(unsigned index) {
    static Trace traces[2]{};
    return traces[index];
}

inline void sample(unsigned index, unsigned phase, Word start) {
    auto &trace = slot(index);
    if (mybox_can_sample && mybox_can_sample(index,phase,trace.word + start)) {
        trace.word[Valid] |= 1U << phase;
    }
}

inline void arm(unsigned index, bool initialized = false, bool silent = false) {
    chSysLock();
    auto &trace = slot(index);
    trace = Trace{};
    trace.recording = true;
    trace.started = AP_HAL::millis();
    trace.word[Schema] = 1;
    trace.word[Logical] = index + 1;
    trace.word[BaselineGpio] = silent;
    trace.word[ReadyMs] = trace.word[FinalMs] = trace.word[InitExitMs] = Missing;
    if (initialized) { sample(index,0,BaseCCCR); }
    chSysUnlock();
}

inline uint32_t elapsed(const Trace &trace) { return AP_HAL::millis() - trace.started; }

inline void before_init_exit(unsigned index, uint32_t cccr, bool silent) {
    chSysLock();
    bench_rtt::push_locked(index,bench_rtt::InitExit,cccr,silent);
    auto &trace = slot(index);
    if (trace.recording) {
        trace.word[InitExitMs] = elapsed(trace);
        trace.word[InitExitGpio] = silent;
        trace.word[InitExitCCCR] = cccr;
    }
    chSysUnlock();
}

inline void ready(unsigned index, bool silent) {
    chSysLock();
    auto &trace = slot(index);
    trace.word[ReadyMs] = elapsed(trace);
    trace.word[ReadyGpio] = silent;
    sample(index,1,Clock);
    sample(index,4,RccCr);
    chSysUnlock();
    bench_rtt::snapshot(index);
}

inline bool observed_error(unsigned index) {
    chSysLock();
    const bool seen=slot(index).word[ErrorPolls]!=0;
    chSysUnlock();
    return seen;
}

inline bool active(unsigned index) { return index < 2 && slot(index).recording; }
inline bool awaiting_event(unsigned index) { return active(index) && !slot(index).word[ErrorPolls]; }

inline void error(unsigned index, uint32_t ecr, uint32_t psr, uint32_t ir, uint32_t pending) {
    bench_rtt::error_locked(index,ecr,psr,ir,pending);
    auto &trace = slot(index);
    auto *w = trace.word;
    if (!w[ErrorPolls]++) {
        w[FirstErrorMs] = elapsed(trace);
        w[PSR] = psr;
        w[ECR] = ecr;
        w[ErrorIR] = ir;
        w[ErrorTXBRP] = pending;
    }
    w[CelTotal] += (ecr >> 16) & 255U;
}

// The native HAL fixture uses this entry point to inject the first register sample.
inline void capture(unsigned index, uint32_t ecr, uint32_t psr) {
    if (active(index)) { error(index,ecr,psr,0,0); }
}

inline void irq(unsigned index, uint32_t ir, uint32_t completed) {
    auto &ctx=bench_rtt::state().context[index];
    if(ctx.active) { if(!ctx.irq_ir) ctx.irq_us=AP_HAL::micros64(); ctx.irq_ir|=ir; }
    bench_rtt::push_locked(index,bench_rtt::HardwareIrq,ir,completed);
    auto &trace = slot(index);
    trace.word[IrSeen] |= ir;
    if ((ir & (1U << 9)) && !trace.word[TxComplete]++) {
        trace.word[TxMs] = elapsed(trace);
        trace.word[TxBTO] = completed;
    }
}

inline void fifo(unsigned index, unsigned fifo_number, uint32_t header0, uint32_t header1) {
    bench_rtt::push_locked(index,bench_rtt::FifoRx,fifo_number,header0,header1,
                           header0&(1U<<30) ? header0&0x1fffffffU : (header0>>18)&0x7ffU,(header1>>16)&15U);
    auto &trace = slot(index);
    if (!trace.word[RxCount]++) {
        trace.word[RxMs] = elapsed(trace);
        trace.word[RxFifo] = fifo_number;
        trace.word[RxHeader0] = header0;
        trace.word[RxHeader1] = header1;
    }
}

inline void tx_header(unsigned index, uint32_t header0, uint32_t header1) {
    auto *w=slot(index).word;
    if (!w[TxHeaderValid]) {
        bench_rtt::push_locked(index,bench_rtt::TxHeader,header0,header1);
        w[TxHeaderValid]=1;
        w[TxHeader0]=header0;
        w[TxHeader1]=header1;
    }
}

inline void received(unsigned index, uint32_t id, unsigned verdict, unsigned dlc=0, uint32_t nonce=0, uint32_t check=0) {
    chSysLock();
    bench_rtt::push_locked(index,bench_rtt::RxCheck,id,dlc,nonce,check,verdict);
    auto *w = slot(index).word;
    if (slot(index).recording && !w[SoftwareRx]++) {
        w[SoftwareVerdict] = verdict;
        w[SoftwareId] = id;
    }
    chSysUnlock();
}

inline void sent(unsigned index, bool writable, int16_t rc, uint32_t id, unsigned dlc, unsigned flags) {
    chSysLock();
    auto &trace = slot(index);
    if (trace.recording && !trace.word[Sends]++) {
        bench_rtt::push_locked(index,bench_rtt::Request,id,dlc,flags,writable,uint32_t(int32_t(rc)));
        trace.word[SendMs] = elapsed(trace);
        trace.word[SendId] = id;
        trace.word[SendMeta] = dlc | (unsigned(writable) << 8) | (flags << 16);
        trace.word[SendResult] = uint32_t(int32_t(rc));
        sample(index,3,SendTXFQS);
    }
    chSysUnlock();
}

inline Trace snapshot(unsigned index) {
    chSysLock();
    const Trace trace = slot(index);
    chSysUnlock();
    return trace;
}

inline Trace finish(unsigned index, bool silent) {
    chSysLock();
    auto &trace = slot(index);
    if (trace.recording) {
        trace.word[FinalMs] = elapsed(trace);
        trace.word[FinalGpio] = silent;
        if (trace.word[ReadyMs] != Missing) { sample(index,2,EndCCCR); }
        trace.recording = false;
    }
    const Trace result = trace;
    chSysUnlock();
    return result;
}

inline uint8_t byte(const Trace &trace, unsigned i) {
    return trace.word[i/4] >> (8*(i%4));
}

inline void encode(char *out, const Trace &trace) {
    unsigned n = 0;
    for (unsigned i=0; i<Words*4; i+=3) {
        const uint32_t group = (uint32_t(byte(trace,i))<<16) | (uint32_t(byte(trace,i+1))<<8) | byte(trace,i+2);
        for (int shift=18; shift>=0; shift-=6) { out[n++] = Alphabet[(group>>shift)&63U]; }
    }
    out[n] = 0;
}

inline bool decode_words(const char *text, Trace &trace) {
    if (strlen(text)!=Encoded) { return false; }
    for (unsigned i=0; i<Encoded; i+=4) {
        uint32_t group=0;
        for (unsigned n=0; n<4; n++) {
            const char *entry=strchr(Alphabet,text[i+n]);
            if (!entry || !*entry) { return false; }
            group=(group<<6) | unsigned(entry-Alphabet);
        }
        for (unsigned n=0; n<3; n++) {
            const unsigned pos=(i/4)*3+n;
            trace.word[pos/4] |= ((group>>(16-8*n))&255U) << (8*(pos%4));
        }
    }
    return trace.word[Schema]==1;
}

inline unsigned send_state(const Trace &trace) {
    if (!trace.word[Sends]) { return 0; }
    return trace.word[SendResult]==1 ? 1 : trace.word[SendResult]==0 ? 2 : 3;
}

inline void report(char *out, size_t cap, const Trace &trace, bool silent_pin) {
    const auto *w = trace.word;
    char event[127]="null";
    if (w[ErrorPolls]) {
        snprintf(event,sizeof(event),"{\"lec\":%u,\"cel\":%u,\"tec\":%u,\"rec\":%u,\"bus_off\":%s,\"psr\":%lu,\"ecr\":%lu}",
                 unsigned(w[PSR]&7U),unsigned((w[ECR]>>16)&255U),unsigned(w[ECR]&255U),
                 unsigned((w[ECR]>>8)&127U),w[PSR]&(1U<<7)?"true":"false",
                 (unsigned long)w[PSR],(unsigned long)w[ECR]);
    }
    snprintf(out,cap,"{\"event\":%s,\"sends\":%lu,\"first_tx_available\":%u,\"first_send\":%u,\"silent_pin\":%u}",
             event,(unsigned long)w[Sends],unsigned((w[SendMeta]>>8)&1U),send_state(trace),unsigned(silent_pin));
}

inline void wire(char *out, size_t cap, const Trace &trace, bool silent_pin) {
    const auto *w=trace.word;
    snprintf(out,cap,"{\"psr\":%lu,\"ecr\":%lu,\"sends\":%lu,\"first_tx_available\":%u,\"first_send\":%u,\"silent_pin\":%u}",
             (unsigned long)(w[ErrorPolls]?w[PSR]:Missing),(unsigned long)(w[ErrorPolls]?w[ECR]:Missing),
             (unsigned long)w[Sends],unsigned((w[SendMeta]>>8)&1U),send_state(trace),unsigned(silent_pin));
}

inline bool decode(const bench::Fields &fields, Trace &trace, bool &silent_pin) {
    Trace decoded;
    char packed[Encoded+1];
    if (fields.find("fdcan")) {
        if (!fields.text("fdcan",packed,sizeof(packed)) || !decode_words(packed,decoded)) { return false; }
        silent_pin=decoded.word[FinalGpio]!=0;
        trace=decoded;
        return true;
    }
    const auto *raw=fields.find("trace");
    char body[192];
    if (!raw || !raw->size || raw->size>=sizeof(body)) { return false; }
    memcpy(body,raw->value,raw->size);
    body[raw->size]=0;
    bench::Fields nested;
    uint32_t silent=0, writable=0, sent_state=0;
    auto *w=decoded.word;
    if (!nested.parse(body) || !nested.uint32("psr",w[PSR]) || !nested.uint32("ecr",w[ECR]) ||
        !nested.uint32("sends",w[Sends]) || !nested.uint32("first_tx_available",writable) ||
        !nested.uint32("first_send",sent_state) || !nested.uint32("silent_pin",silent) ||
        writable>1 || sent_state>3 || silent>1) { return false; }
    w[ErrorPolls]=w[ECR]!=Missing;
    w[SendMeta]=writable<<8;
    w[SendResult]=sent_state==1?1:sent_state==2?0:Missing;
    silent_pin=silent!=0;
    trace=decoded;
    return true;
}

} // namespace bench_can

// The driver calls these with its interrupt lock held.
#define MYBOX_CAN_TRACE_HOOKS() \
    extern "C" void mybox_can_first_snapshot(uint8_t i,uint32_t ir,uint32_t p,uint32_t e) { bench_rtt::latch_locked(i,1,ir,p,e); } \
    extern "C" bool mybox_can_active(uint8_t i) { return bench_can::active(i); } \
    extern "C" bool mybox_can_need_psr(uint8_t i,uint32_t e,uint32_t ir) { return bench_can::awaiting_event(i) || bench_rtt::needs_error_locked(i,e,ir); } \
    extern "C" void mybox_can_error(uint8_t i,uint32_t e,uint32_t p,uint32_t ir,uint32_t tx) { bench_can::error(i,e,p,ir,tx); } \
    extern "C" void mybox_can_irq(uint8_t i,uint32_t ir,uint32_t tx) { bench_can::irq(i,ir,tx); } \
    extern "C" void mybox_can_rx(uint8_t i,uint8_t fifo,uint32_t h0,uint32_t h1) { bench_can::fifo(i,fifo,h0,h1); } \
    extern "C" void mybox_can_tx(uint8_t i,uint32_t h0,uint32_t h1) { bench_can::tx_header(i,h0,h1); } \
    extern "C" bool mybox_can_open_transceiver(uint8_t i,uint32_t cccr) { \
        auto *gpio=AP_HAL::get_HAL().gpio; \
        gpio->write(70+i,0); \
        const bool silent=gpio->read(70+i); \
        bench_can::before_init_exit(i,cccr,silent); \
        return !silent; \
    }
