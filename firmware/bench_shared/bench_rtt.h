// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <AP_HAL/AP_HAL.h>
#include <hal.h>
#include <stdio.h>
#include <string.h>

extern "C" bool mybox_rtt_initialize() __attribute__((weak));
extern "C" unsigned mybox_rtt_write(const char *, unsigned) __attribute__((weak));
extern "C" bool mybox_rtt_gpio(uint32_t *) __attribute__((weak));
extern "C" bool mybox_can_capture(uint8_t,bool,uint32_t *) __attribute__((weak));
extern "C" bool mybox_can_sample(uint8_t,uint8_t,uint32_t *) __attribute__((weak));

namespace bench_rtt {

enum Kind : uint8_t {
    Prepare, GpioB, GpioD, GpioA, Clock, Config0, Config1, InitExit, Request, TxHeader,
    HardwareIrq, TxState, FifoRx, RxCheck, Error, Phase, Unavailable, Fault, End, Count
};
struct Descriptor { const char *name; const char *fields[8]; };
constexpr Descriptor descriptions[Count] = {
    {"PREP",{"channel",nullptr}},
    {"GPIO_B",{"MODER","AFRL","IDR","PB5_AF","PB6_AF",nullptr}},
    {"GPIO_D",{"MODER","ODR","AFRL","IDR","PD7_MODE","PD7_SILENT",nullptr}},
    {"GPIO_A",{"MODER","ODR","IDR","PA8_MODE","PA8_SILENT",nullptr}},
    {"CLOCK",{"RCC_CR","RCC_D2CCIP1R","CCU_CCFG",nullptr}},
    {"CONFIG0",{"CCCR","NBTP","GFC","RXF0C","TXBC",nullptr}},
    {"CONFIG1",{"TEST","DBTP","SIDFC","XIDFC","IE",nullptr}},
    {"INIT_EXIT",{"CCCR","SILENT",nullptr}},
    {"TX_REQUEST",{"ID","DLC","HAL_flags","writable","send_result",nullptr}},
    {"TX_HEADER",{"H0","H1",nullptr}},
    {"HW_IRQ",{"IR","TXBTO",nullptr}},
    {"TX_STATE",{"IR","TXBTO","TXBCF","TXBRP",nullptr}},
    {"FIFO_RX",{"fifo","H0","H1","ID","DLC",nullptr}},
    {"RX_CHECK",{"ID","DLC","rx_nonce","rx_check","verdict",nullptr}},
    {"ERROR",{"IR","PSR","ECR","TXBRP",nullptr}},
    {"PHASE",{"code",nullptr}},
    {"NO_CAPTURE",{"code",nullptr}},
    {"FAULT",{"code",nullptr}},
    {"END",{"code",nullptr}},
};
struct Event {
    uint64_t us=0;
    uint32_t sequence=0, nonce=0, value[8]{};
    uint8_t channel=0;
    Kind kind=Prepare;
    char reason[64]{};
};
struct Context {
    bool active=false, error_seen=false, saw_frames=false;
    uint32_t irq_ir=0; uint64_t irq_us=0;
    uint32_t nonce=0, previous_ecr=0, previous_ir=0, txbto=0, txbcf=0;
};
constexpr unsigned Capacity=48;
struct Capture { bool valid=false; uint32_t nonce=0,source=0; uint64_t us=0; uint32_t irq_ir=0; uint64_t irq_us=0; uint32_t value[32]{}; unsigned emitted=0; };
struct State {
    Capture capture[2]{};
    Event ring[Capacity]{}, first_error[2]{};
    bool first_pending[2]{};
    Context context[2]{};
    unsigned head=0, used=0;
    uint32_t sequence=0, dropped=0, output_busy=0;
    const char *role="?";
};
inline State &state() { static State s; return s; }

// Fixed first snapshot: driver mirrors its own destructive reads; quiet DUT reads once at teardown.
inline void latch_locked(unsigned i,unsigned source,uint32_t ir=UINT32_MAX,uint32_t psr=UINT32_MAX,uint32_t ecr=UINT32_MAX) {
    auto &s=state(); if(i>=2 || !s.context[i].active || s.capture[i].valid || !mybox_can_capture) return;
    auto &c=s.capture[i]; c.value[0]=ir; c.value[1]=psr; c.value[2]=ecr;
    if(!mybox_can_capture(i,source==2,c.value)) return;
    c.irq_ir=s.context[i].irq_ir; c.irq_us=s.context[i].irq_us;
    c.nonce=s.context[i].nonce; c.us=AP_HAL::micros64(); c.source=source; c.valid=true;
}
inline void quiet_before_cleanup(unsigned i) { chSysLock(); latch_locked(i,state().context[i].saw_frames?4:2); chSysUnlock(); }
inline unsigned capture_json(unsigned i,const char *uid,const char *build,uint32_t pc_request,char *out,unsigned cap) {
    Capture c; chSysLock(); c=state().capture[i]; chSysUnlock(); if(!c.valid) return 0;
    int n=snprintf(out,cap,"{\"event\":\"can_snapshot\",\"role\":\"%s\",\"uid\":\"%s\",\"build\":\"%s\",\"id\":%lu,\"peer_request_id\":%lu,\"pc_request_id\":%lu,\"phase\":\"%s\",\"nonce\":%lu,\"channel\":%u,\"source\":%lu,\"time_us\":%llu,\"irq_ir_before_clear\":%lu,\"irq_time_us\":%llu,\"values\":[",state().role,uid,build,(unsigned long)c.nonce,(unsigned long)c.nonce,(unsigned long)pc_request,(c.source==2 || c.source==4)?"before_cleanup":"first_fault",(unsigned long)c.nonce,i+1,(unsigned long)c.source,(unsigned long long)c.us,(unsigned long)c.irq_ir,(unsigned long long)c.irq_us);
    if(n<0 || unsigned(n)>=cap) { return 0; }
    unsigned used=n;
    for(unsigned k=0;k<32;k++) { n=snprintf(out+used,cap-used,"%s%lu",k?",":"",(unsigned long)c.value[k]); if(n<0 || unsigned(n)>=cap-used) return 0; used+=n; }
    if(used+3>cap) { return 0; }
    strcpy(out+used,"]}"); return used+2;
}
// The caller owns the ChibiOS interrupt lock. This path copies bounded data only.
inline void push_locked(unsigned index, Kind kind, uint32_t a=0, uint32_t b=0,uint32_t c=0,
                        uint32_t d=0,uint32_t e=0,uint32_t f=0,const char *reason=nullptr) {
    auto &s=state();
    if(index>=2 || !s.context[index].active) { return; }
    if(kind==FifoRx || kind==TxHeader || kind==Request) s.context[index].saw_frames=true;
    Event event;
    event.us=AP_HAL::micros64();
    event.sequence=++s.sequence;
    event.nonce=s.context[index].nonce;
    event.channel=index+1;
    event.kind=kind;
    event.value[0]=a; event.value[1]=b; event.value[2]=c;
    event.value[3]=d; event.value[4]=e; event.value[5]=f;
    if(reason) {
        strncpy(event.reason,reason,sizeof(event.reason)-1);
        for(char &ch:event.reason) { if(ch=='\r' || ch=='\n') { ch=' '; } }
    }
    if(kind==Error && !s.context[index].error_seen) {
        if(s.first_pending[index]) { s.dropped++; }
        s.first_error[index]=event;
        s.first_pending[index]=true;
        s.context[index].error_seen=true;
        return;
    }
    if(s.used==Capacity) { s.dropped++; return; }
    s.ring[(s.head+s.used)%Capacity]=event;
    s.used++;
}

inline void push(unsigned index,Kind kind,uint32_t a=0,uint32_t b=0,uint32_t c=0,uint32_t d=0,
                 uint32_t e=0,uint32_t f=0,const char *reason=nullptr) {
    chSysLock();
    push_locked(index,kind,a,b,c,d,e,f,reason);
    chSysUnlock();
}

inline void initialize(const char *role,const char *version,const char *uid,const char *profile="",const char *build="") {
    auto &s=state();
    s.role=role;
    if(!mybox_rtt_initialize || !mybox_rtt_initialize() || !mybox_rtt_write) { return; }
    char text[224];
    const int size=snprintf(text,sizeof(text),"CAN_BOOT role=%s version=%s uid=%s profile=%s build=%s t_us=%llu\n",
                            role,version,uid,profile,build,(unsigned long long)AP_HAL::micros64());
    if(size>0 && unsigned(size)<sizeof(text) && mybox_rtt_write(text,unsigned(size))!=unsigned(size)) {
        s.dropped++;
    }
}

inline void begin(unsigned index,uint32_t nonce) {
    if(index>=2) { return; }
    chSysLock();
    auto &s=state();
    s.context[index]=Context{};
    s.capture[index]=Capture{};
    s.context[index].active=true;
    s.context[index].nonce=nonce;
    push_locked(index,Prepare,index+1);
    chSysUnlock();
}

inline void snapshot(unsigned index,const char *phase="ready") {
    if(index>=2 || !state().context[index].active) { return; }
    push(index,Phase,0,0,0,0,0,0,phase);
    uint32_t gpio[13]{};
    if(mybox_rtt_gpio && mybox_rtt_gpio(gpio)) {
        push(index,GpioB,gpio[0],gpio[1],gpio[2],(gpio[1]>>20)&15U,(gpio[1]>>24)&15U);
        push(index,GpioD,gpio[3],gpio[4],gpio[5],gpio[6],(gpio[3]>>14)&3U,(gpio[6]>>7)&1U);
        push(index,GpioA,gpio[7],gpio[8],gpio[9],(gpio[7]>>16)&3U,(gpio[9]>>8)&1U);
        push(index,Clock,gpio[10],gpio[11],gpio[12]);
    }
    uint32_t config[13]{};
    if(mybox_can_sample && mybox_can_sample(index,1,config)) {
        push(index,Config0,config[1],config[3],config[5],config[10],config[12]);
        push(index,Config1,config[2],config[4],config[6],config[7],config[9]);
    } else {
        push(index,Unavailable,0,0,0,0,0,0,"FDCAN not initialized");
    }
}

inline bool needs_error_locked(unsigned index,uint32_t ecr,uint32_t ir) {
    if(index>=2 || !state().context[index].active) { return false; }
    const auto &ctx=state().context[index];
    return !ctx.error_seen || (ecr&0xffffU)!=(ctx.previous_ecr&0xffffU) || ir!=ctx.previous_ir;
}

inline void error_locked(unsigned index,uint32_t ecr,uint32_t psr,uint32_t ir,uint32_t pending) {
    if(index>=2 || !state().context[index].active || psr==UINT32_MAX) { return; }
    latch_locked(index,1,ir,psr,ecr);
    auto &ctx=state().context[index];
    push_locked(index,Error,ir,psr,ecr,pending);
    ctx.previous_ecr=ecr;
    ctx.previous_ir=ir;
}

inline void poll_tx(unsigned index) {
    auto &ctx=state().context[index];
    if(!ctx.active || !mybox_can_sample) { return; }
    uint32_t values[4]{};
    if(mybox_can_sample(index,5,values) && (values[1]!=ctx.txbto || values[2]!=ctx.txbcf)) {
        push(index,TxState,values[0],values[1],values[2],values[3]);
        ctx.txbto=values[1];
        ctx.txbcf=values[2];
    }
}

inline void end(unsigned index,uint32_t code,const char *reason) {
    if(index>=2 || !state().context[index].active) { return; }
    poll_tx(index);
    snapshot(index,"final before cleanup");
    chSysLock();
    push_locked(index,End,code,0,0,0,0,0,reason);
    state().context[index].active=false;
    chSysUnlock();
}

inline bool next(Event &event,int &reserved) {
    auto &s=state();
    chSysLock();
    reserved=-1;
    bool found=s.used!=0;
    if(found) { event=s.ring[s.head]; }
    for(unsigned i=0;i<2;i++) {
        if(s.first_pending[i] && (!found || s.first_error[i].sequence<event.sequence)) {
            event=s.first_error[i];
            reserved=int(i);
            found=true;
        }
    }
    chSysUnlock();
    return found;
}

inline unsigned format(char *text,unsigned cap,const Event &event) {
    auto &s=state();
    const auto &description=descriptions[event.kind];
    chSysLock();
    const uint32_t dropped=s.dropped, busy=s.output_busy;
    chSysUnlock();
    int size=snprintf(text,cap,"CAN role=%s t_us=%llu seq=%lu nonce=%lu ch=%u event=%s lost=%lu busy=%lu",
                      s.role,(unsigned long long)event.us,(unsigned long)event.sequence,(unsigned long)event.nonce,
                      unsigned(event.channel),description.name,(unsigned long)dropped,(unsigned long)busy);
    if(size<0 || unsigned(size)>=cap) { return 0; }
    unsigned used=unsigned(size);
    for(unsigned i=0;i<8 && description.fields[i];i++) {
        const bool missing=(event.kind==Clock && i==2 && event.value[i]==UINT32_MAX) ||
                           (event.kind==RxCheck && ((i==2 && event.value[1]<4) || (i==3 && event.value[1]<8)));
        if(missing) { size=snprintf(text+used,cap-used," %s=not_captured",description.fields[i]); }
        else { size=snprintf(text+used,cap-used," %s=0x%08lX",description.fields[i],(unsigned long)event.value[i]); }
        if(size<0 || unsigned(size)>=cap-used) { return 0; }
        used+=unsigned(size);
    }
    if(event.kind==Error) {
        const uint32_t psr=event.value[1], ecr=event.value[2];
        size=snprintf(text+used,cap-used," LEC=%u DLEC=%u TEC=%u REC=%u BO=%u EP=%u EW=%u CEL=%u",
                      unsigned(psr&7U),unsigned((psr>>8)&7U),unsigned(ecr&255U),unsigned((ecr>>8)&127U),
                      unsigned((psr>>7)&1U),unsigned((psr>>5)&1U),unsigned((psr>>6)&1U),unsigned((ecr>>16)&255U));
        if(size<0 || unsigned(size)>=cap-used) { return 0; }
        used+=unsigned(size);
    }
    size=snprintf(text+used,cap-used,"%s%s\n",event.reason[0]?" reason=":"",event.reason);
    if(size<0 || unsigned(size)>=cap-used) { return 0; }
    return used+unsigned(size);
}

// Called only from the main loop, after protocol and safety handling.
inline void drain() {
    if(!mybox_rtt_write) { return; }
    for(unsigned i=0;i<2;i++) { poll_tx(i); }
    for(unsigned i=0;i<2;i++) {
        Capture c; chSysLock(); c=state().capture[i]; chSysUnlock();
        if(!c.valid || c.emitted>=6) continue;
        char text[320]; unsigned at=c.emitted*6;
        int n=snprintf(text,sizeof(text),"CAN_CAPTURE role=%s nonce=%lu ch=%u source=%lu t_us=%llu offset=%u",state().role,(unsigned long)c.nonce,i+1,(unsigned long)c.source,(unsigned long long)c.us,at);
        for(unsigned k=at;k<32 && k<at+6;k++) n+=snprintf(text+n,sizeof(text)-n," w%u=%08lX",k,(unsigned long)c.value[k]);
        text[n++]='\n'; if(mybox_rtt_write(text,n)==unsigned(n)) { chSysLock(); state().capture[i].emitted++; chSysUnlock(); }
        break;
    }
    const uint64_t start=AP_HAL::micros64();
    for(unsigned budget=0;budget<2 && AP_HAL::micros64()-start<250;budget++) {
        Event event;
        int reserved;
        if(!next(event,reserved)) { return; }
        char text[416];
        const unsigned size=format(text,sizeof(text),event);
        if(size && mybox_rtt_write(text,size)!=size) { state().output_busy++; return; }
        chSysLock();
        auto &s=state();
        if(reserved>=0) {
            if(s.first_error[reserved].sequence==event.sequence) { s.first_pending[reserved]=false; }
        } else {
            s.head=(s.head+1)%Capacity;
            s.used--;
        }
        if(!size) { s.dropped++; }
        chSysUnlock();
    }
}

} // namespace bench_rtt
