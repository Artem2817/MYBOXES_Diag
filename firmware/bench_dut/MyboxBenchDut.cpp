// SPDX-License-Identifier: GPL-3.0-or-later
// Diagnostic DUT agent. Never fly this firmware.
#include <AP_HAL/AP_HAL.h>
#include <hal.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>
#include <math.h>
#include "wire.h"
#include "dut_hardware.h"
#include "build_id.h"
#include "profile.h"
#include "heater_control.h"
#include "can_trace.h"

MYBOX_CAN_TRACE_HOOKS()

const AP_HAL::HAL &hal=AP_HAL::get_HAL();
void setup(); void loop();
namespace {
DutHardware hw;
AP_HAL::UARTDriver *ports[6]{};
bench::Parser parsers[6];
uint32_t sequence=0, last_link=0, streamed=0, dropped=0;
uint32_t telemetry_tx_missed=0;
uint8_t telemetry_slot=0;
uint8_t control=5;
bool connected=false;
char uid[50]{};
uint8_t encoded[bench::MAX_PAYLOAD+20];
char json[bench::MAX_PAYLOAD+1];
enum class Mode:uint8_t { Idle, UartRx, UartTx, Flow, Pwm, Can, Rcin, Stream, Selftest, SD, Heat, Manual, Stress, Safety, HeatControl };
struct Work {
    Mode mode=Mode::Idle;
    uint32_t id=0, nonce=0, started=0, deadline=0, due=0, count=0, errors=0, rc_base=0, stable=0;
    uint32_t count1=0,baro_count1=0;
    uint32_t duration=0;
    uint8_t port=0, channel=0, received=0;
    uint8_t sensor_index=0;
    bool level=false, announced=false, triggered=false, safety_initial=false, safety_changed=false;
    char test[48]{};
    uint8_t pattern[64]{};
    float baseline=0;
} work;
struct Pending { uint8_t port=0,kind=0; char body[bench::MAX_PAYLOAD+1]{}; } pending[4];
uint8_t pending_count=0;
uint32_t stop_ack_id=0;
uint8_t stop_ack_port=0;
uint32_t last_attempt=0;

bool write_frame(uint8_t port,uint8_t kind,const char *body) {
    if(port>5 || !ports[port]) return false;
    const size_t n=bench::encode(encoded,kind,sequence,AP_HAL::millis(),body);
    if(!n || ports[port]->txspace()<n) return false;
    sequence++;
    return ports[port]->write(encoded,n)==n;
}
void send(uint8_t port,uint8_t kind,const char *format,...) {
    va_list args; va_start(args,format); const int n=vsnprintf(json,sizeof(json),format,args); va_end(args);
    if(n<0 || n>bench::MAX_PAYLOAD) { dropped++; return; }
    if(!pending_count && write_frame(port,kind,json)) return;
    if(kind==4 || pending_count==4) {
        if(kind==4) { telemetry_tx_missed++; }
        dropped++;
        return;
    }
    pending[pending_count].port=port; pending[pending_count].kind=kind;
    memcpy(pending[pending_count++].body,json,n+1);
}
void ack(uint8_t port,uint32_t id,bool ok,uint16_t code=0) {
    send(port,2,"{\"id\":%lu,\"uid\":\"%s\",\"ok\":%s,\"code\":%u}",(unsigned long)id,uid,ok?"true":"false",code);
}
void restore_flow() {
    palSetPadMode(GPIOD,4,PAL_MODE_ALTERNATE(7)); palSetPadMode(GPIOD,3,PAL_MODE_ALTERNATE(7));
    palSetPadMode(GPIOE,9,PAL_MODE_ALTERNATE(8)); palSetPadMode(GPIOE,10,PAL_MODE_ALTERNATE(8));
}
void stop(const char *reason="cleanup",uint16_t code=0) {
    if (work.mode==Mode::Can) { bench_rtt::quiet_before_cleanup(work.channel-1);
        static char stopped_capture[1024]; if(connected && bench_rtt::capture_json(work.channel-1,uid,MYBOX_DUT_BUILD_ID,0,stopped_capture,sizeof(stopped_capture))) send(control,3,"%s",stopped_capture);
        bench_rtt::end(work.channel-1,code,reason); bench_can::finish(work.channel-1,hal.gpio->read(69U+work.channel)); }
    hw.stop(); hw.cancel_job(); restore_flow();
    // Only the raw measurement port can contain an incomplete protocol fragment.
    // The control parser may already hold a following STOP after resynchronization.
    if(work.port && work.port!=control) { parsers[work.port].used=0; ports[work.port]->discard_input(); }
    work=Work{};
}
void result(const char *state,uint16_t code,const char *detail,const char *expected="",const char *actual="",const char *extra="") {
    if (work.mode==Mode::Can) { bench_rtt::quiet_before_cleanup(work.channel-1);
        static char stopped_capture[1024]; if(connected && bench_rtt::capture_json(work.channel-1,uid,MYBOX_DUT_BUILD_ID,0,stopped_capture,sizeof(stopped_capture))) send(control,3,"%s",stopped_capture);
        bench_rtt::end(work.channel-1,code,detail); }
    send(control,3,"{\"event\":\"peer_result\",\"uid\":\"%s\",\"id\":%lu,\"test\":\"%s\",\"state\":\"%s\",\"code\":%u,\"detail\":\"%s\",\"expected\":\"%s\",\"actual\":\"%s\"%s}",
         uid,(unsigned long)work.id,work.test,state,code,detail,expected,actual,extra);
    if(!strcmp(state,"needs_action")) { work.announced=true; return; }
    stop();
}
void info(uint8_t port,uint32_t id) {
    send(port,2,"{\"id\":%lu,\"ok\":true,\"role\":\"dut\",\"profile\":\"%s\",\"protocol\":3,\"uid\":\"%s\",\"version\":\"0.3.13\",\"build_id\":\"%s\",\"heater_target\":true,\"attempt_sync\":true,\"can_evidence\":true,\"imu_count\":%u,\"baro_count\":%u,\"pwm_channels\":%u,\"heater_imu\":%d,\"sensors_initialized\":%s}",
         (unsigned long)id,profile::NAME,uid,MYBOX_DUT_BUILD_ID,profile::IMUS,profile::BAROS,profile::OUTPUTS,profile::HEATER?int(profile::HEAT_IMU):-1,hw.initialized?"true":"false");
}
bool fresh(const DutSample &s,uint32_t now,uint32_t age) { return s.configured && s.count && now-s.last_ms<age; }

void can_observation() {
    bench_rtt::quiet_before_cleanup(work.channel-1);
    static char capture[1024]; if(bench_rtt::capture_json(work.channel-1,uid,MYBOX_DUT_BUILD_ID,0,capture,sizeof(capture))) send(control,3,"%s",capture);
    uint32_t received=0,confirmed=0;
    hw.can_evidence(work.channel,received,confirmed);
    char trace[bench_can::Encoded+1];
    const auto sample=bench_can::finish(work.channel-1,hal.gpio->read(69U+work.channel));
    bench_can::encode(trace,sample);
    send(control,3,"{\"event\":\"can_observation\",\"uid\":\"%s\",\"id\":%lu,\"channel\":%u,\"rx_frames\":%lu,\"tx_frames\":%lu,\"fdcan\":\"%s\"}",
         uid,(unsigned long)work.id,unsigned(work.channel),(unsigned long)received,(unsigned long)confirmed,trace);
}

bool start_heater(bool manual, uint32_t duration, bool target_control=false) {
    const auto &s=hw.heat_sample();
    const uint32_t age=AP_HAL::millis()-s.last_ms;
    if(hw.heater(manual,duration,target_control)) { return true; }
    const char *reason=!s.configured || !s.count ? "Нет действительного измерения температуры" :
                       age>250 ? "Температура не обновилась за 250 мс" :
                       !isfinite(s.temperature) ? "Температура не является конечным числом" :
                       s.temperature>(target_control?60:42) ? (target_control?"Температура выше 60 C при запуске нагрева":"Температура выше 42 C при запуске нагрева") :
                       s.temperature<0 ? "Температура ниже 0 C при запуске нагрева" : "Нагрев не разрешён";
    char actual[120];
    snprintf(actual,sizeof(actual),"imu=%u; temperature_c=%.2f; age_ms=%lu; sample_count=%lu",
             profile::HEAT_IMU,(double)s.temperature,(unsigned long)age,(unsigned long)s.count);
    result("blocked",3105,reason,target_control?"configured IMU; age <=250 ms; start 0..60 C":"configured IMU; age <=250 ms; start 0..42 C",actual);
    return false;
}

void run(const bench::Command &c) {
    stop(); work.id=c.id; work.nonce=c.nonce; work.started=AP_HAL::millis(); work.deadline=work.started+6000;
    strncpy(work.test,c.test,sizeof(work.test)-1);
    if(strcmp(c.profile,profile::NAME)) { result("blocked",1001,"Профиль запроса не соответствует прошивке проверяемой платы"); return; }
    if(!profile::HEATER && !strncmp(c.test,"heater.",7)) { result("unavailable",9002,"На V1 нет штатного подогрева"); return; }
    if(!strncmp(c.test,"i2c.",4)) {
        if(strcmp(c.test,"i2c.j4") && strcmp(c.test,"i2c.j5") && strcmp(c.test,"i2c.j11")) { result("unavailable",9002,"Неизвестный разъём I2C"); return; }
        const bool gps2=!strcmp(c.test,"i2c.j11");
        I2cTrace trace;
        const uint16_t code=hw.i2c_exchange(gps2,c.nonce,trace);
        char actual[120];
        snprintf(actual,sizeof(actual),"bus=I2C%u; address=0x42; stage=%s; idle_scl=%u; idle_sda=%u",
                 gps2 && !profile::V1 ? 4U : 2U,trace.stage,unsigned(trace.scl),unsigned(trace.sda));
        result(code?"failed":"passed",code,code?"I2C: обмен с тестером не подтверждён":"I2C: ID, задание и запись/чтение подтверждены",
               "idle SCL/SDA high; header and 4 nonce bytes",actual); return;
    }
    if(!strncmp(c.test,"imu.",4) || !strncmp(c.test,"baro.",5)) {
        const bool imu=c.test[0]=='i'; const unsigned p=imu?4:5;
        if((c.test[p]!='0' && c.test[p]!='1') || c.test[p+1]!='.') { result("unavailable",9002,"Неизвестный индекс датчика"); return; }
        const uint8_t index=c.test[p]-'0';
        if(index>=(imu?profile::IMUS:profile::BAROS)) { result("unavailable",9002,"Датчик отсутствует в этом профиле"); return; }
        work.sensor_index=index; auto &s=imu?hw.imu_at(index):hw.baro_at(index);
        if(!hw.initialized) { result("blocked",1006,"Инициализация датчиков ещё выполняется"); return; }
        const char *method=strrchr(c.test,'.')+1;
        if(!strcmp(method,"identity")) {
            const bool ok=imu?hw.imu_check(index):hw.baro_check(index);
            char actual[100]; snprintf(actual,sizeof(actual),"ID=0x%02X; configured=%u; io_errors=%lu",s.id,s.configured,(unsigned long)s.errors);
            const char *expected=imu?(profile::V1?"ICM42688P 0x47":index?"ICM42670P 0x67":"ICM45686 0xE9"):profile::V1?"MS5611 PROM CRC4":"SPA06-003 0x11";
            result(ok?"passed":"failed",ok?0:(!s.present?3001:3002),"Проверены ID/CRC и чтение конфигурации",expected,actual); return;
        }
        if(!strcmp(method,"selftest") && imu) {
            if(!s.configured || !hw.start_selftest(index)) { result("blocked",3004,"IMU недоступна или рабочий поток занят"); return; }
            work.mode=Mode::Selftest; return;
        }
        if(!strcmp(method,"stream")) {
            if(!s.configured) { result("failed",3002,"Датчик не настроен"); return; }
            work.mode=Mode::Stream; work.count=s.count; work.errors=s.errors; work.due=work.started+1500; return;
        }
        result("unavailable",9002,"Неизвестная проверка датчика"); return;
    }
    if(!strcmp(c.test,"sd.rw") || !strcmp(c.test,"stress.combined")) {
        if(!hw.start_sd(c.nonce)) { result("blocked",1006,"Рабочий поток SD занят"); return; }
        work.mode=!strcmp(c.test,"sd.rw")?Mode::SD:Mode::Stress;
        work.deadline=work.started+(work.mode==Mode::SD?16000:35000); work.due=work.started+30000;
        work.count=hw.imu.count; work.errors=hw.imu.errors+hw.baro.errors; work.rc_base=hw.baro.count;
        if(profile::VIB) { work.count1=hw.imu_secondary.count; work.baro_count1=hw.baro_secondary.count; work.errors+=hw.imu_secondary.errors+hw.baro_secondary.errors; }
        return;
    }
    if(!strcmp(c.test,"flash.read")) {
        uint32_t bytes=0; const bool ok=hw.flash_check(bytes); char actual[80]; snprintf(actual,sizeof(actual),"application_bytes=%lu",(unsigned long)bytes);
        result(ok?"passed":"failed",ok?0:3701,"Проверены обе CRC приложения по загрузочному дескриптору","app_descriptor CRC1 and CRC2",actual); return;
    }
    if(!strcmp(c.test,"ram.scratch")) { const bool ok=hw.ram_check(); result(ok?"passed":"failed",ok?0:3702,"RAM: выделенный участок, адресный и бегущий битовый шаблон"); return; }
    if(!strcmp(c.test,"osd.register")) { const bool ok=hw.osd_register(); result(ok?"passed":"failed",ok?0:3201,"OSD: запись и чтение VM0 с восстановлением"); return; }
    if(!strcmp(c.test,"heater.control")) {
        if(profile::V1 || profile::VIB || !bench::heater_target_valid(c.target_centi)) {
            result("blocked",1001,"Цель ручного нагрева должна быть 40..60 C для Mini 1.2"); return;
        }
        if(!start_heater(false,225000,true)) { return; }
        hw.heat_target=float(c.target_centi)*0.01f;
        work.mode=Mode::HeatControl; work.deadline=work.started+225000;
        send(control,3,"{\"event\":\"heater_ready\",\"uid\":\"%s\",\"id\":%lu,\"nonce\":%lu,\"target_centi\":%lu}",
             uid,(unsigned long)work.id,(unsigned long)work.nonce,(unsigned long)c.target_centi);
        return;
    }
    if(!strcmp(c.test,"heater.warmup")) {
        if(!start_heater(false,225000)) { return; }
        work.mode=Mode::Heat; work.deadline=work.started+225000; work.baseline=hw.heat_sample().temperature; return;
    }
    if(!strcmp(c.test,"heater.off")) {
        const bool ok=hw.heater_is_off(); result(ok?"passed":"failed",ok?0:3106,"GPIO нагрева выключен; физическое изменение тока подтверждается отдельным ручным шагом"); return;
    }
    work.mode=Mode::Manual; work.deadline=work.started+30000;
    if(!strcmp(c.test,"osd.video")) {
        if(!hw.osd_pattern(c.nonce)) { result("failed",3201,"OSD: не удалось вывести рисунок"); return; }
    } else if(!strcmp(c.test,"heater.current")) {
        if(!start_heater(true,30000)) { return; }
    } else if(!strcmp(c.test,"pwm.14.manual") && profile::V1) {
        if(!hw.pwm(14,1500,30000)) { result("failed",2301,"Не удалось включить PWM14"); return; }
    } else if(!strcmp(c.test,"led.visual")) hw.indicator(91,30000);
    else if(!strcmp(c.test,"safety.led")) hw.indicator(93,30000);
    else if(!strcmp(c.test,"buzzer.audio")) hw.indicator(profile::BUZZER,30000);
    else if(!strcmp(c.test,"safety.button")) { work.mode=Mode::Safety; return; }
    else if(!strcmp(c.test,"usb.dut") || !strcmp(c.test,"swd.external")) { /* External observation only. */ }
    else { result("unavailable",9002,"Проверка не поддерживается этим профилем"); return; }
    result("needs_action",9002,!strcmp(c.test,"heater.current")?"30 секунд: нагрев 3 с выкл / 3 с вкл; сравните ток источника":!strcmp(c.test,"pwm.14.manual")?"PWM14: 50 Гц, 1500 мкс, окно 30 секунд; измерьте внешним прибором":"Воздействие подготовлено на 30 секунд; подтвердите наблюдение на ПК");
}

void command(uint8_t port,const bench::Command &c) {
    const uint32_t now=AP_HAL::millis();
    if(!strcmp(c.op,"info")) {
        if(!connected && port!=0) { last_attempt=0; }
        if(port!=0 && (!connected || (work.mode==Mode::Idle && (port==1 || port==5)))) { control=port; connected=true; }
        if(port==control && port!=0) { last_link=now; hw.heartbeat(); }
        info(port,c.id); return;
    }
    if(port==0) { ack(port,c.id,false,1007); return; } // USB is an identification endpoint; tester owns active commands.
    if(!connected || port!=control) { ack(port,c.id,false,1005); return; }
    last_link=now; hw.heartbeat();
    if(!strcmp(c.op,"ping")) { ack(port,c.id,true); return; }
    if(!strcmp(c.op,"can_observe")) {
        if(work.mode==Mode::Can && c.id==work.id && c.nonce==work.nonce) { can_observation(); }
        return;
    }
    if(!strcmp(c.op,"trigger")) {
        if(c.id!=c.nonce || c.nonce!=work.nonce || work.triggered ||
           (work.mode!=Mode::UartTx && work.mode!=Mode::Pwm)) { return; }
        work.triggered=true;
        if(work.mode==Mode::Pwm) {
            if(!hw.pwm(work.channel,bench::pwm_width(work.nonce,work.channel),work.duration)) {
                result("blocked",1001,"Не удалось включить выход PWM"); return;
            }
            work.deadline=now+work.duration;
        }
        return;
    }
    if(last_attempt && int32_t(c.id-last_attempt)<=0) { return; }
    last_attempt=c.id;
    if(!strcmp(c.op,"stop")) {
        stop("STOP command");
        stop_ack_id=c.id;
        stop_ack_port=port;
        return;
    }
    if(!strcmp(c.op,"heater_target")) {
        const auto &s=hw.heat_sample();
        if(work.mode!=Mode::HeatControl || c.nonce!=work.nonce || strcmp(c.profile,profile::NAME) ||
           !bench::heater_target_valid(c.target_centi) || !hw.heater_active() || hw.heat_fault ||
           !fresh(s,now,250) || !isfinite(s.temperature) || s.temperature<0 || s.temperature>=65) {
            ack(port,c.id,false,3105); return;
        }
        hw.heat_target=float(c.target_centi)*0.01f; // do not restart/extend the bounded action
        ack(port,c.id,true); return;
    }
    if(!strcmp(c.op,"set_control")) {
        if(c.port!=1 && c.port!=5) { ack(port,c.id,false,1001); return; }
        stop(); ack(port,c.id,true); control=c.port; return;
    }
    if(!c.nonce || c.id!=c.nonce) { ack(port,c.id,false,1007); return; }
    if(hw.job_busy()) { ack(port,c.id,false,1006); return; }
    if(!strcmp(c.op,"run")) {
        if(!strcmp(c.test,"heater.control") && (work.mode!=Mode::Idle || strcmp(c.profile,profile::NAME))) {
            ack(port,c.id,false,1006); return;
        }
        ack(port,c.id,true); run(c); return;
    }
    stop(); work.id=c.id; work.nonce=c.nonce; work.started=now; work.deadline=now+5000;
    strncpy(work.test,c.test,sizeof(work.test)-1);
    if(!strcmp(c.op,"uart_send") || !strcmp(c.op,"uart_receive") || !strcmp(c.op,"flow_step")) {
        if(c.port<1 || c.port>5 || c.port==control || c.baud!=115200) { ack(port,c.id,false,1001); stop(); return; }
        // setup() already configured this baud rate. This port may later carry the service link.
        work.port=c.port;
        ports[c.port]->discard_input();
        parsers[c.port].used=0;
        if(!strcmp(c.op,"flow_step")) {
            if((c.port!=1 && c.port!=2) || c.channel>1) { ack(port,c.id,false,1001); stop(); return; }
            const auto gpio=c.port==1?GPIOD:GPIOE; const unsigned rts=c.port==1?4:9,cts=c.port==1?3:10;
            palSetPadMode(gpio,rts,PAL_MODE_OUTPUT_PUSHPULL); palWritePad(gpio,rts,c.channel); palSetPadMode(gpio,cts,PAL_MODE_INPUT);
            work.level=c.channel; work.mode=Mode::Flow; work.due=now+30;
        } else {
            const bool tx=!strcmp(c.op,"uart_send"); bench::uart_pattern(work.pattern,c.nonce,c.port,tx?0xd0:0xa0);
            work.mode=tx?Mode::UartTx:Mode::UartRx; work.due=now+30;
        }
    } else if(!strcmp(c.op,"prepare_pwm")) {
        if(c.channel<1 || c.channel>profile::OUTPUTS || c.duration_ms<300 || c.duration_ms>2000) { ack(port,c.id,false,1001); stop(); return; }
        work.channel=c.channel; work.mode=Mode::Pwm; work.duration=c.duration_ms;
    } else if(!strcmp(c.op,"prepare_can")) {
        if(c.channel<1 || c.channel>2 || c.baud!=500000) { ack(port,c.id,false,2101); stop(); return; }
        bench_rtt::begin(c.channel-1,c.nonce);
        bench_rtt::snapshot(c.channel-1,"baseline");
        if(!hw.can_prepare(c.channel,c.baud)) {
            bench_rtt::end(c.channel-1,2101,"CAN prepare failed");
            ack(port,c.id,false,2101); stop(); return;
        }
        work.channel=c.channel; work.mode=Mode::Can; snprintf(work.test,sizeof(work.test),"can.%u",unsigned(c.channel));
    } else if(!strcmp(c.op,"prepare_rcin")) {
        if(strcmp(c.test,"rcin.ppm") && strcmp(c.test,"rcin.loss")) { ack(port,c.id,false,9002); stop(); return; }
        work.mode=Mode::Rcin; work.rc_base=hw.rc_frames;
    } else { ack(port,c.id,false,9002); stop(); return; }
    ack(port,c.id,true);
}

void advance() {
    const uint32_t now=AP_HAL::millis();
    if(work.mode==Mode::Idle) return;
    if(work.mode==Mode::HeatControl) {
        const auto &feedback=hw.heat_sample();
        if(hw.heat_fault) { result("failed",hw.heat_fault,"Ручной нагрев отключён защитой"); return; }
        if(!fresh(feedback,now,250)) { result("failed",3105,"Устарела обратная связь ручного нагрева"); return; }
        if(int32_t(now-work.deadline)>=0) { result("passed",0,"Окно регулирования 225 секунд завершено; нагрев отключён"); }
        return;
    }
    if(int32_t(now-work.deadline)>=0) {
        if(work.mode==Mode::Manual && work.announced) { result("blocked",9002,"30-секундное окно наблюдения истекло; повторите проверку"); return; }
        if(work.mode==Mode::Rcin) { result("failed",hw.rc_frames==work.rc_base?2401:2402,"RCIN: заданные кадры не получены за время проверки"); return; }
        if(work.mode==Mode::UartRx) {
            char extra[32]; snprintf(extra,sizeof(extra),",\"bytes\":%u",unsigned(work.received));
            result("failed",2001,"UART: не получены все 64 байта задания","64 challenge bytes","",extra); return;
        }
        if(work.mode==Mode::Safety) { result("failed",3503,work.channel==0?"Safety: вход не перешёл в отпущенное состояние":work.channel==1?"Safety: нажатие не зарегистрировано":"Safety: отпускание не зарегистрировано"); return; }
        result(work.mode==Mode::Heat?"failed":"blocked",work.mode==Mode::Heat?3104:1006,"Истёк срок проверки или воздействия"); return;
    }
    if(work.mode==Mode::UartRx) {
        if(work.received==64) {
            if(ports[work.port]->available()) { result("failed",2002,"UART: после 64 байт получены лишние данные"); return; }
            if(int32_t(now-work.due)>=0) {
                char extra[100]; snprintf(extra,sizeof(extra),",\"bytes\":64,\"crc\":%lu",(unsigned long)bench::crc32(work.pattern,60));
                result("passed",0,"UART: ровно 64 байта и 20 мс без лишних данных","64 challenge bytes; 20 ms quiet","64 matching bytes",extra);
            }
            return;
        }
        for(unsigned i=0;i<128 && ports[work.port]->available();i++) {
            const int16_t b=ports[work.port]->read(); if(b<0) break;
            if(uint8_t(b)!=work.pattern[work.received]) {
                char actual[80],extra[32];
                snprintf(actual,sizeof(actual),"index=%u; expected=0x%02X; actual=0x%02X",
                         unsigned(work.received),unsigned(work.pattern[work.received]),unsigned(b));
                snprintf(extra,sizeof(extra),",\"bytes\":%u",unsigned(work.received)+1U);
                result("failed",2002,"UART: неверный байт текущего задания","64 challenge bytes",actual,extra); return;
            }
            if(++work.received==64) {
                work.due=now+20; return;
            }
        }
    } else if(work.mode==Mode::UartTx && !work.announced) {
        if(!work.triggered || pending_count || ports[control]->tx_pending()) return;
        work.announced=true; work.due=now+30;
    } else if(work.mode==Mode::UartTx && int32_t(now-work.due)>=0) {
        if(ports[work.port]->txspace()<64) return;
        if(ports[work.port]->write(work.pattern,64)!=64) { result("failed",2001,"UART: передача не завершена"); return; }
        // Keep the raw port reserved until tester stop; no framed data on a measured port.
        work.mode=Mode::Pwm;
    } else if(work.mode==Mode::Flow && int32_t(now-work.due)>=0) {
        const bool level=work.port==1?palReadPad(GPIOD,3):palReadPad(GPIOE,10);
        if(level!=work.level) { result("failed",2004,"CTS проверяемой платы не соответствует RTS тестера"); return; }
        send(control,3,"{\"event\":\"flow_result\",\"uid\":\"%s\",\"id\":%lu,\"level\":%u}",uid,(unsigned long)work.id,level?1:0);
        work.mode=Mode::Pwm;
    } else if(work.mode==Mode::Can) {
        const uint16_t code=hw.can_echo(work.channel,work.nonce);
        if(code) {
            can_observation();
            result("failed",code,"CAN: ошибка при обмене");
            return;
        }
        uint32_t received=0,confirmed=0;
        if(hw.can_evidence(work.channel,received,confirmed)) {
            if(!work.stable) work.stable=now;
            if(!work.announced && now-work.stable>=100) {
                can_observation();
                send(control,3,"{\"event\":\"can_result\",\"uid\":\"%s\",\"id\":%lu,\"channel\":%u,\"rx_frames\":%lu,\"tx_frames\":%lu,\"errors\":0}",uid,(unsigned long)work.id,work.channel,(unsigned long)received,(unsigned long)confirmed);
                work.announced=true;
            }
        }
    } else if(work.mode==Mode::Rcin && hw.rc_frames-work.rc_base>=5) {
        bool matching=hw.rc_channels==8;
        for(unsigned i=0;i<8;i++) { const auto t=bench::ppm_channel(work.nonce,i); matching=matching && hw.rc[i]>=t-25 && hw.rc[i]<=t+25; }
        const uint32_t silence=now-hw.rc_last_ms;
        if(!matching) { result("failed",2403,"RCIN: каналы не совпали с текущим заданием"); return; }
        const bool loss=!strcmp(work.test,"rcin.loss");
        if(!loss && silence>100) { result("failed",2402,"RCIN: нет свежих кадров"); return; }
        if(loss && (now-work.started<600 || silence<100)) return;
        char extra[300]; snprintf(extra,sizeof(extra),",\"frames\":%lu,\"channels\":8,\"lost\":%s,\"silence_ms\":%lu,\"ch1\":%u,\"ch2\":%u,\"ch3\":%u,\"ch4\":%u,\"ch5\":%u,\"ch6\":%u,\"ch7\":%u,\"ch8\":%u",(unsigned long)(hw.rc_frames-work.rc_base),loss?"true":"false",(unsigned long)silence,hw.rc[0],hw.rc[1],hw.rc[2],hw.rc[3],hw.rc[4],hw.rc[5],hw.rc[6],hw.rc[7]);
        result("passed",0,loss?"RCIN: подтверждена потеря ранее принятого PPM":"RCIN: приняты восемь заданных каналов","8 channels +/-25 us","decoded challenge",extra);
    } else if(work.mode==Mode::Stream && int32_t(now-work.due)>=0) {
        const bool imu=work.test[0]=='i'; const auto &s=imu?hw.imu_at(work.sensor_index):hw.baro_at(work.sensor_index);
        const uint32_t count=s.count-work.count; const bool ok=fresh(s,now,imu?250:500) && count>=(imu?100U:15U) && s.errors==work.errors;
        char actual[120]; snprintf(actual,sizeof(actual),"new_samples=%lu; io_errors=%lu; age_ms=%lu",(unsigned long)count,(unsigned long)(s.errors-work.errors),(unsigned long)(now-s.last_ms));
        result(ok?"passed":"failed",ok?0:(!s.configured?3002:s.errors!=work.errors?3004:3003),"Проверены новые измерения, свежесть и ошибки обмена","new DRDY samples; no I/O errors",actual);
    } else if(work.mode==Mode::Selftest || work.mode==Mode::SD || work.mode==Mode::Stress) {
        uint16_t code=0; uint32_t evidence=0;
        if(hw.job_result(code,evidence)) {
            if(!code && work.mode==Mode::Selftest && evidence) code=3005;
            if(!code && work.mode!=Mode::Selftest && evidence!=32768) code=3304;
            if(code) {
                char actual[120]; snprintf(actual,sizeof(actual),work.mode==Mode::Selftest?"selftest_failure_bits=0x%02lX (AX AY AZ GX GY GZ global)":"verified_sd_bytes=%lu",(unsigned long)evidence);
                result(code==3302?"blocked":"failed",code,work.mode==Mode::Selftest?"Встроенный self-test IMU завершился ошибкой":"SD: ошибка записи, чтения или завершения операции","successful selftest / verified 32768 SD bytes",actual); return;
            }
            if(work.mode!=Mode::Stress) {
                char actual[100]; snprintf(actual,sizeof(actual),"%s=%lu",work.mode==Mode::Selftest?"selftest_status_bits":"verified_sd_bytes",(unsigned long)evidence);
                result("passed",0,work.mode==Mode::Selftest?"Self-test: шесть осей исправны; конфигурация восстановлена":"SD: запись, fsync, закрытие, повторное открытие и полное сравнение","no mismatch",actual); return;
            }
            work.announced=true;
        }
        if(work.mode==Mode::Stress && int32_t(now-work.due)>=0) {
            if(!work.announced) { result("blocked",1006,"SD не завершила обмен за время общего прогона"); return; }
            uint32_t errors=hw.imu.errors+hw.baro.errors;
            bool secondary=true;
            if(profile::VIB) { errors+=hw.imu_secondary.errors+hw.baro_secondary.errors; secondary=fresh(hw.imu_secondary,now,250) && fresh(hw.baro_secondary,now,500) && hw.imu_secondary.count-work.count1>3000 && hw.baro_secondary.count-work.baro_count1>300; }
            const bool ok=work.announced && secondary && fresh(hw.imu,now,250) && fresh(hw.baro,now,500) && hw.imu.count-work.count>3000 && hw.baro.count-work.rc_base>300 && errors==work.errors;
            char actual[155]; snprintf(actual,sizeof(actual),"imu0=%lu; imu1=%lu; baro0=%lu; baro1=%lu; new_io_errors=%lu; secondary_fresh=%u",(unsigned long)(hw.imu.count-work.count),(unsigned long)(profile::VIB?hw.imu_secondary.count-work.count1:0),(unsigned long)(hw.baro.count-work.rc_base),(unsigned long)(profile::VIB?hw.baro_secondary.count-work.baro_count1:0),(unsigned long)(errors-work.errors),secondary?1:0);
            result(ok?"passed":"failed",ok?0:3003,"30 секунд: новые данные всех IMU/барометров, SD и служебная связь","each IMU>3000; each baro>300; no new errors; SD verified",actual);
        }
    } else if(work.mode==Mode::Heat) {
        if(hw.heat_fault) { result("failed",hw.heat_fault,"Подогрев отключён защитой"); return; }
        const auto &feedback=hw.heat_sample();
        if(!fresh(feedback,now,250)) { result("failed",3105,"Устарела обратная связь температуры"); return; }
        if(now-work.started>60000 && feedback.temperature-work.baseline<2) { result("failed",3102,"Нет подъёма температуры на 2 C за 60 секунд"); return; }
        if(fabsf(feedback.temperature-hw.heat_target)<=1.5f && feedback.temperature-work.baseline>=2) {
            if(!work.stable) work.stable=now;
            if(now-work.stable>=5000) {
                char actual[120]; snprintf(actual,sizeof(actual),"imu=%u; start_c=%.2f; final_c=%.2f; target_c=%.2f; stable_ms=%lu",profile::HEAT_IMU,(double)work.baseline,(double)feedback.temperature,(double)hw.heat_target,(unsigned long)(now-work.stable));
                result("passed",0,"Температура выросла и удерживается у цели 5 секунд; нагрев отключён","rise >=2 C; target +/-1.5 C for 5 s",actual);
            }
        } else work.stable=0;
    } else if(work.mode==Mode::Manual && !strcmp(work.test,"heater.current") && hw.heat_fault) {
        result("failed",hw.heat_fault,"Проверка тока нагрева прервана температурной защитой");
    } else if(work.mode==Mode::Manual && !strcmp(work.test,"osd.video") && hw.osd_fault) {
        result("failed",hw.osd_fault,"OSD: потерян обмен при обновлении живого рисунка");
    } else if(work.mode==Mode::Safety) {
        const bool expected=work.channel==1;
        if(hw.safety_pressed()!=expected) work.due=0;
        else {
            if(!work.due) work.due=now;
            if(now-work.due>=50) {
                work.due=0;
                if(++work.channel==3) result("passed",0,"Safety: подтверждены отпускание, нажатие и отпускание с фильтром 50 мс");
            }
        }
    }
}

void telemetry(uint32_t now) {
    constexpr unsigned before_adc=profile::IMUS+profile::BAROS+unsigned(profile::HEATER);
    const unsigned slot=telemetry_slot;
    telemetry_slot=(telemetry_slot+1U)%(before_adc+4U);
    if(slot<profile::IMUS) {
        const unsigned i=slot;
        const auto &s=hw.imu_at(i);
        send(control,4,"{\"uid\":\"%s\",\"sensor\":\"imu%u\",\"sample_ms\":%lu,\"sample_count\":%lu,\"io_errors\":%lu,\"fresh\":%s,\"accel_m_s2\":[%.5f,%.5f,%.5f],\"gyro_deg_s\":[%.5f,%.5f,%.5f],\"temperature_c\":%.3f}",uid,i,(unsigned long)s.last_ms,(unsigned long)s.count,(unsigned long)s.errors,fresh(s,now,250)?"true":"false",(double)s.accel[0],(double)s.accel[1],(double)s.accel[2],(double)s.gyro[0],(double)s.gyro[1],(double)s.gyro[2],(double)s.temperature);
    } else if(slot<profile::IMUS+profile::BAROS) {
        const unsigned i=slot-profile::IMUS;
        const auto &b=hw.baro_at(i);
        send(control,4,"{\"uid\":\"%s\",\"sensor\":\"baro%u\",\"sample_ms\":%lu,\"sample_count\":%lu,\"io_errors\":%lu,\"fresh\":%s,\"pressure_pa\":%.3f,\"temperature_c\":%.3f}",uid,i,(unsigned long)b.last_ms,(unsigned long)b.count,(unsigned long)b.errors,fresh(b,now,500)?"true":"false",(double)b.pressure,(double)b.temperature);
    } else if(slot<before_adc) {
        const auto &s=hw.heat_sample();
        const bool active=hw.heater_active();
        send(control,4,"{\"uid\":\"%s\",\"sensor\":\"heater\",\"imu_instance\":%u,\"sample_ms\":%lu,\"sample_count\":%lu,\"fresh\":%s,\"command_ms\":%lu,\"heater_active\":%s,\"control_mode\":\"%s\",\"duty_limit_percent\":%u,\"target_c\":%.2f,\"temperature_c\":%.3f,\"output_percent\":%.1f,\"fault\":%u}",uid,profile::HEAT_IMU,(unsigned long)s.last_ms,(unsigned long)s.count,fresh(s,now,250)?"true":"false",(unsigned long)now,active?"true":"false",hw.heater_target_control()?"target":"automatic",hw.heater_target_control()?100U:65U,(double)hw.heat_target,(double)s.temperature,active?(double)hw.heat_output:0.0,hw.heat_fault);
    } else {
        const unsigned i=slot-before_adc;
        const char *names[]={"voltage","current","pressure","rssi"};
        char volts[26]="null",raw[26]="null";
        if(hw.adc_count && isfinite(hw.adc[i])) { snprintf(volts,sizeof(volts),"%.5f",(double)hw.adc[i]); }
        if(hw.adc_count && isfinite(hw.adc_raw[i])) { snprintf(raw,sizeof(raw),"%.2f",(double)hw.adc_raw[i]); }
        send(control,4,"{\"uid\":\"%s\",\"sensor\":\"adc.%s\",\"sample_ms\":%lu,\"sample_count\":%lu,\"fresh\":%s,\"adc_voltage_v\":%s,\"adc_raw_count\":%s,\"timestamp_source\":\"hal_readout\",\"control_uart\":%u,\"telemetry_tx_missed\":%lu}",uid,names[i],(unsigned long)hw.adc_ms,(unsigned long)hw.adc_count,hw.adc_count && now-hw.adc_ms<500?"true":"false",volts,raw,unsigned(control),(unsigned long)telemetry_tx_missed);
    }
}
struct Guard { void tick() { hw.guard(); } } guard;
}

void setup() {
    hal.util->set_soft_armed(false);
    for(unsigned i=0;i<6;i++) { ports[i]=hal.serial(profile::serial(i)); ports[i]->begin(115200,i?1024:4096,i?4096:4096); ports[i]->set_flow_control(AP_HAL::UARTDriver::FLOW_CONTROL_DISABLE); }
    uint8_t bytes[24]{}; uint8_t n=sizeof(bytes);
    if(hal.util->get_system_id_unformatted(bytes,n)) for(unsigned i=0;i<n && i<24;i++) snprintf(uid+2*i,sizeof(uid)-2*i,"%02X",bytes[i]);
    else strcpy(uid,"UID-unavailable");
    bench_rtt::initialize("dut","0.3.13",uid,profile::NAME,MYBOX_DUT_BUILD_ID);
    hw.begin(); hw.stop();
    hal.scheduler->register_timer_process(FUNCTOR_BIND(&guard,&Guard::tick,void));
}
void loop() {
    uint32_t now=AP_HAL::millis();
    if(hw.take_guard_trip()) {
        if(work.mode!=Mode::Idle) result("blocked",1005,"Воздействие остановлено независимой защитой связи");
        stop(); connected=false; control=5;
    }
    if(connected && now-last_link>750) { stop("control lease expired",1005); connected=false; control=5; }
    for(unsigned p=0;p<6;p++) {
        if(work.mode==Mode::UartRx && p==work.port) continue;
        for(unsigned budget=0;budget<512 && ports[p]->available();budget++) {
            const int16_t b=ports[p]->read(); if(b<0) break;
            if(parsers[p].feed(b,now)) do {
                if(parsers[p].kind()==1) { bench::Command c; if(c.parse(parsers[p].payload())) command(p,c); }
            } while(parsers[p].consume());
        }
    }
    hw.poll(); advance(); now=AP_HAL::millis();
    if(stop_ack_id && !hw.job_busy()) {
        if(connected && control==stop_ack_port) { ack(stop_ack_port,stop_ack_id,true); }
        stop_ack_id=0;
    }
    if(pending_count && write_frame(pending[0].port,pending[0].kind,pending[0].body)) {
        pending_count--; for(unsigned i=0;i<pending_count;i++) pending[i]=pending[i+1];
    }
    // At most one sample frame per slot; acknowledgements and results always go first.
    if(connected && work.mode!=Mode::UartTx && now-streamed>=25) { streamed=now; telemetry(now); }
    if(work.mode!=Mode::Manual) hal.gpio->write(91,(now/400)&1U);
    bench_rtt::drain();
    hal.scheduler->delay_microseconds(500);
}
AP_HAL_MAIN();
