// SPDX-License-Identifier: GPL-3.0-or-later
// AI-assisted standalone V2 tester. Never use as a flight application.
#include <AP_HAL/AP_HAL.h>
#include <hal.h>
#include <AP_HAL_ChibiOS/CANIface.h>
#include <stdio.h>
#include <stdarg.h>
#include <string.h>
#include "wire.h"
#include "heater_control.h"
#include "fields.h"
#include "hardware.h"
#include "build_id.h"
#include "can_trace.h"

MYBOX_CAN_TRACE_HOOKS()

const AP_HAL::HAL &hal = AP_HAL::get_HAL();
void setup();
void loop();

namespace {
AP_HAL::UARTDriver *usb;
AP_HAL::UARTDriver *ports[6]{};
bench::Parser usb_parser, peer_parser[6];
PwmInput pwm;
ChibiOS::CANIface *can[2]{};
uint8_t encoded[bench::MAX_PAYLOAD + 20];
char message[bench::MAX_PAYLOAD + 1];
char uid[50]{}, dut_uid[50]{}, dut_profile[16]{};
uint32_t seq = 0, peer_seq = 0, id_counter = 1, last_pc = 0, last_peer = 0, last_ping = 0, last_status = 0;
uint32_t dropped_tx = 0, discovery_id = 0, discovery_started = 0;
uint32_t last_peer_uptime = 0;
uint8_t control_port = 5, discovery_port = 5;
bool dut_connected = false;
bool dut_can_evidence = false;
bool dut_attempt_sync = false;
bool dut_heater_target = false;
uint32_t heater_update_peer=0,heater_update_pc=0,heater_update_started=0;
uint32_t last_pc_run = 0, pc_session = 0;
bool manual_pending = false;
struct Cleanup {
    bool required = false, waiting = false;
    uint32_t peer_id = 0, pc_id = 0, started = 0;
    bench::Command next{};
} cleanup;
volatile bool pc_lease_expired = false;
uint8_t uart_good[6]{}; // bit 0 TX, bit 1 RX; handoff requires both.

struct Deferred { uint8_t kind = 0; char body[bench::MAX_PAYLOAD + 1]{}; };
Deferred deferred[4];
uint8_t deferred_count = 0;

enum class Phase : uint8_t { Idle, Identity, Ready, UartReceive, PeerResult, PwmGuard, PwmMeasure, CanEcho, Switch, CanObserve };
struct Active {
    Phase phase = Phase::Idle;
    char test[48]{}, profile[16]{};
    uint32_t target_centi = UINT32_MAX;
    uint32_t pc_id = 0, nonce = 0, started = 0, deadline = 0, guard_until = 0, next_can = 0;
    uint8_t port = 0, channel = 0, pwm_step = 0, old_control = 0;
    uint32_t pwm_first = 0, uart_bytes = 0;
    uint32_t can_errors = 0, ppm_stopped_at = 0;
    bool peer_ready = false;
    uint32_t can_replies = 0;
    uint32_t can_peer_rx = 0, can_peer_tx = 0;
    bool can_peer_clean = false;
    bool can_peer_observed = false, can_peer_has_trace = false;
    bool can_local_snapshotted = false, can_silent = false, can_peer_silent = false;
    bench_can::Trace can_local_trace{}, can_peer_trace{};
    uint32_t can_fault_at = 0, can_fault_errors = 0;
    uint16_t can_fault_code = 0;
    const char *can_fault_detail = nullptr;
    uint8_t pattern[64]{};
    uint8_t matched = 0;
    uint8_t can_payload[8]{};
    bool flow_level = false;
} active;

bool write_frame(AP_HAL::UARTDriver *port, uint8_t kind, const char *json, uint32_t &sequence) {
    if (!port) { return false; }
    const size_t size = bench::encode(encoded, kind, sequence, AP_HAL::millis(), json);
    if (!size || port->txspace() < size) { return false; }
    sequence++;
    return port->write(encoded, size) == size;
}

void queue_usb(uint8_t kind, const char *json) {
    if (!deferred_count && write_frame(usb, kind, json, seq)) { return; }
    if (kind == 4 || deferred_count == 4) { dropped_tx++; return; }
    deferred[deferred_count].kind = kind;
    strncpy(deferred[deferred_count].body, json, bench::MAX_PAYLOAD);
    deferred[deferred_count++].body[bench::MAX_PAYLOAD] = 0;
}

void send_usb(uint8_t kind, const char *format, ...) {
    va_list args; va_start(args, format);
    const int size = vsnprintf(message, sizeof(message), format, args);
    va_end(args);
    if (size < 0 || size > bench::MAX_PAYLOAD) { dropped_tx++; return; }
    queue_usb(kind, message);
}

bool send_peer_at(uint8_t port, const char *format, ...) {
    va_list args; va_start(args, format);
    const int size = vsnprintf(message, sizeof(message), format, args);
    va_end(args);
    return size >= 0 && size <= bench::MAX_PAYLOAD && write_frame(ports[port], 1, message, peer_seq);
}

uint32_t next_id() { if (!++id_counter) { ++id_counter; } return id_counter; }

void reply(uint32_t id, bool ok, uint16_t code = 0, const char *detail = "") {
    send_usb(2, "{\"id\":%lu,\"ok\":%s,\"code\":%u,\"detail\":\"%s\"}",
             (unsigned long)id, ok ? "true" : "false", code, detail);
}

uint8_t uart_port(const char *test) {
    if (strstr(test, ".j13.")) { return 1; }
    if (strstr(test, ".j7.")) { return 2; }
    if (strstr(test, ".j4.")) { return 3; }
    if (strstr(test, ".j11.")) { return 4; }
    if (strstr(test, ".j14.")) { return 5; }
    return 0;
}

void restore_flow(uint8_t port) {
    if (port == 1) {
        palSetPadMode(GPIOD, 4, PAL_MODE_ALTERNATE(7));
        palSetPadMode(GPIOD, 3, PAL_MODE_ALTERNATE(7));
    } else if (port == 2) {
        palSetPadMode(GPIOE, 9, PAL_MODE_ALTERNATE(8));
        palSetPadMode(GPIOE, 10, PAL_MODE_ALTERNATE(8));
    }
}

void flow_output(uint8_t port, bool level) {
    if (port == 1) {
        palSetPadMode(GPIOD, 4, PAL_MODE_OUTPUT_PUSHPULL); palWritePad(GPIOD, 4, level);
        palSetPadMode(GPIOD, 3, PAL_MODE_INPUT);
    } else {
        palSetPadMode(GPIOE, 9, PAL_MODE_OUTPUT_PUSHPULL); palWritePad(GPIOE, 9, level);
        palSetPadMode(GPIOE, 10, PAL_MODE_INPUT);
    }
}

bool flow_input(uint8_t port) { return port == 1 ? palReadPad(GPIOD, 3) : palReadPad(GPIOE, 10); }

void stop_hardware() {
    pwm.stop(); bench_ppm_stop();
    hal.gpio->write(70, 1); hal.gpio->write(71, 1);
    hal.gpio->write(80, 0); hal.gpio->write(77, 0);
    restore_flow(1); restore_flow(2);
}

void safety_tick() {
    if (uint32_t(AP_HAL::millis() - last_pc) > 750) {
        pc_lease_expired = true;
        bench_ppm_stop();
        hal.gpio->write(70, 1); hal.gpio->write(71, 1);
        hal.gpio->write(80, 0); hal.gpio->write(77, 0);
    }
}
struct SafetyTimer {
    void tick() { safety_tick(); }
} safety_timer;

void discover();
void run(const bench::Command &command);

void send_cleanup() {
    if (!dut_connected || cleanup.peer_id) { return; }
    const uint32_t id = next_id();
    if (send_peer_at(control_port, "{\"id\":%lu,\"op\":\"stop\"}", (unsigned long)id)) {
        cleanup.peer_id = id;
    }
}

void start_cleanup(uint32_t pc_id = 0) {
    cleanup.required = true;
    if (pc_id) { cleanup.pc_id = pc_id; }
    if (!cleanup.waiting) {
        cleanup.waiting = true;
        cleanup.started = AP_HAL::millis();
        if (!dut_connected) { discover(); }
    }
    send_cleanup();
}

void cleanup_complete() {
    const auto next = cleanup.next;
    const uint32_t pc_id = cleanup.pc_id;
    cleanup = Cleanup{};
    send_usb(3, "{\"event\":\"dut_ready\",\"stage\":\"stop_confirmation\",\"control_uart\":%u}", control_port);
    if (pc_id) { reply(pc_id, true); }
    if (next.id) { run(next); }
}

void cleanup_timeout() {
    const char *detail = "Проверяемая плата не подтвердила остановку. Повторите остановку перед запуском";
    if (cleanup.pc_id) { reply(cleanup.pc_id, false, 1005, detail); }
    if (cleanup.next.id) { reply(cleanup.next.id, false, 1005, detail); }
    cleanup = Cleanup{};
    cleanup.required = true;
    send_usb(3, "{\"event\":\"stop_unconfirmed\",\"code\":1005}");
}

void finish(const char *state, uint16_t code, const char *detail,
            const char *expected = "", const char *actual = "", const char *origin = "tester") {
    if (active.phase == Phase::Idle && !manual_pending) { return; }
    if (active.phase == Phase::Idle) { active.phase=Phase::PeerResult; }
    const bool interrupted_handoff = active.phase == Phase::Switch;
    const uint32_t elapsed = (active.can_fault_code ? active.can_fault_at : AP_HAL::millis()) - active.started;
    const bool is_can = !strncmp(active.test,"can.",4);
    const auto *controller = is_can && active.channel>=1 && active.channel<=2 ? can[active.channel-1] : nullptr;
    const uint32_t can_after = active.can_fault_code ? active.can_fault_errors :
                               controller ? can[active.channel-1]->getErrorCount() : 0;
    const uint32_t can_delta = controller ? can_after-active.can_errors : 0;
    char tester_trace[224]="null",dut_trace[224]="null",dut_rx[18]="null",dut_tx[18]="null";
    // Formatting is owned by the main loop, outside interrupt handlers.
    static char tester_log[bench_can::Encoded+1],dut_log[bench_can::Encoded+1];
    tester_log[0]=dut_log[0]=0;
    if (controller) {
        static char capture[1024]; if(bench_rtt::capture_json(active.channel-1,uid,MYBOX_BENCH_BUILD_ID,active.pc_id,capture,sizeof(capture))) send_usb(3,"%s",capture);
        const bool silent=active.can_local_snapshotted ? active.can_silent : hal.gpio->read(69U+active.channel);
        const auto trace=active.can_local_snapshotted ? active.can_local_trace : bench_can::finish(active.channel-1,silent);
        bench_can::report(tester_trace,sizeof(tester_trace),trace,silent);
        if (trace.word[bench_can::Schema]) { bench_can::encode(tester_log,trace); }
    }
    if (active.can_peer_observed) {
        snprintf(dut_rx,sizeof(dut_rx),"%lu",(unsigned long)active.can_peer_rx);
        snprintf(dut_tx,sizeof(dut_tx),"%lu",(unsigned long)active.can_peer_tx);
        if (active.can_peer_has_trace) {
            bench_can::report(dut_trace,sizeof(dut_trace),active.can_peer_trace,active.can_peer_silent);
            if (active.can_peer_trace.word[bench_can::Schema]) { bench_can::encode(dut_log,active.can_peer_trace); }
        }
    }
    if (is_can && active.channel>=1 && active.channel<=2) { bench_rtt::end(active.channel-1,code,detail); }
    stop_hardware();
    if (active.port && active.port!=control_port && !strncmp(active.test,"uart.",5)) {
        ports[active.port]->discard_input(); peer_parser[active.port].used=0;
    }
    manual_pending = !strcmp(state, "needs_action");
    const char *stages[] = {"idle","identity","prepare","uart_receive","peer_result","pwm_guard","pwm_measure","can_echo","control_handoff","can_echo"};
    const char *direction = strstr(active.test, ".tx") ? "tester_to_dut" : strstr(active.test, ".rx") ? "dut_to_tester" :
                            !strncmp(active.test, "pwm.", 4) ? "dut_to_tester" : !strncmp(active.test, "rcin.", 5) ? "tester_to_dut" : "bidirectional";
    const Slave &slave = !strcmp(active.test, "i2c.j11") ? bench_i2c4 : bench_i2c2;
    const bool is_pwm = !strncmp(active.test, "pwm.", 4);
    const bool is_i2c = !strncmp(active.test, "i2c.", 4);
    const char *stage = !strcmp(active.test, "tester.usb") ? "usb_roundtrip" : stages[unsigned(active.phase)];
    send_usb(3, "{\"event\":\"result\",\"test\":\"%s\",\"request_id\":%lu,\"state\":\"%s\",\"code\":%u,\"detail\":\"%s\",\"expected\":\"%s\",\"actual\":\"%s\",\"origin\":\"%s\",\"duration_ms\":%lu,\"stage\":\"%s\",\"direction\":\"%s\",\"evidence\":{\"nonce\":%lu,\"port\":%u,\"channel\":%u,\"control_uart\":%u,\"uart_bytes\":%lu,\"peer_ready\":%s,\"pwm_edges\":%lu,\"pwm_pulses\":%lu,\"i2c_addressed\":%lu,\"i2c_errors\":%lu,\"can_replies\":%lu,\"can_errors\":%lu,\"can_errors_before\":%lu,\"can_errors_after\":%lu,\"can_dut_rx\":%s,\"can_dut_tx\":%s,\"can_dut_observed\":%s,\"can_tester_trace\":%s,\"can_dut_trace\":%s,\"can_tester_log\":\"%s\",\"can_dut_log\":\"%s\"}}",
             active.test, (unsigned long)active.pc_id, state, code, detail, expected, actual, origin, (unsigned long)elapsed,
             stage, direction, (unsigned long)active.nonce, active.port, active.channel, control_port,
             (unsigned long)active.uart_bytes, active.peer_ready ? "true" : "false", (unsigned long)(is_pwm ? pwm.edges : 0), (unsigned long)(is_pwm ? pwm.pulses : 0),
             (unsigned long)(is_i2c ? slave.addressed : 0), (unsigned long)(is_i2c ? slave.errors : 0),
             (unsigned long)active.can_replies,(unsigned long)can_delta,(unsigned long)active.can_errors,(unsigned long)can_after,
             dut_rx,dut_tx,active.can_peer_observed?"true":"false",tester_trace,dut_trace,tester_log,dut_log);
    if(heater_update_pc) { reply(heater_update_pc,false,1005,"Нагрев завершён до подтверждения цели"); }
    heater_update_pc=heater_update_peer=0;
    active.phase = Phase::Idle;
    if (interrupted_handoff) {
        // The DUT may already have moved, even if its acknowledgement never arrived.
        // Find the actual port before requiring confirmation of STOP.
        dut_connected = false;
        memset(uart_good, 0, sizeof(uart_good));
    }
    if (!manual_pending && (active.nonce || interrupted_handoff)) { start_cleanup(); }
}

void can_fault(uint16_t code,const char *detail) {
    chSysLock(); bench_rtt::latch_locked(active.channel-1,3); chSysUnlock();
    bench_rtt::push(active.channel-1,bench_rtt::Fault,code,0,0,0,0,0,detail);
    bench_rtt::poll_tx(active.channel-1);
    bench_rtt::snapshot(active.channel-1,"fault before safety stop");
    active.can_silent=hal.gpio->read(69U+active.channel);
    active.can_local_trace=bench_can::finish(active.channel-1,active.can_silent);
    active.can_local_snapshotted=true;
    active.can_fault_errors=can[active.channel-1]->getErrorCount();
    active.can_fault_at=AP_HAL::millis();
    active.can_fault_code=code;
    active.can_fault_detail=detail;
    stop_hardware();
    active.phase=Phase::CanObserve;
    send_peer_at(control_port,"{\"id\":%lu,\"op\":\"can_observe\",\"nonce\":%lu}",
                 (unsigned long)active.nonce,(unsigned long)active.nonce);
}

void discover() {
    discovery_id = next_id();
    discovery_port = dut_connected ? control_port : 5;
    discovery_started = AP_HAL::millis();
    send_peer_at(discovery_port, "{\"id\":%lu,\"op\":\"info\"}", (unsigned long)discovery_id);
}

uint16_t pwm_width() { return bench::pwm_width(active.nonce, active.channel); }

void begin_target();

void prepare_uart() {
    active.port = uart_port(active.test);
    if (!active.port) { finish("blocked", 1001, "Неизвестный UART"); return; }
    if (active.port == control_port) {
        const uint8_t target = control_port == 1 ? 5 : 1;
        if (uart_good[target] != 3) { finish("blocked", 1005, "Сначала проверьте оба направления другого служебного UART"); return; }
        active.old_control = control_port;
        active.phase = Phase::Switch;
        discovery_id = next_id(); discovery_port = target; discovery_started = AP_HAL::millis();
        send_usb(3, "{\"event\":\"control_handoff\",\"stage\":\"requested\",\"from\":%u,\"to\":%u}", control_port, target);
        send_peer_at(control_port, "{\"id\":%lu,\"op\":\"set_control\",\"port\":%u}",
                     (unsigned long)discovery_id, target);
        return;
    }
    ports[active.port]->begin(115200, 512, 512);
    ports[active.port]->set_flow_control(AP_HAL::UARTDriver::FLOW_CONTROL_DISABLE);
    ports[active.port]->discard_input();
    if (!strstr(active.test, ".flow")) { uart_good[active.port] &= strstr(active.test, ".rx") ? ~2U : ~1U; }
    active.nonce = next_id();
    active.phase = Phase::Ready;
    const char *operation = strstr(active.test, ".flow") ? "flow_step" : strstr(active.test, ".rx") ? "uart_send" : "uart_receive";
    if (strstr(active.test, ".flow")) { flow_output(active.port, active.flow_level); }
    send_peer_at(control_port, "{\"id\":%lu,\"op\":\"%s\",\"test\":\"%s\",\"port\":%u,\"nonce\":%lu,\"baud\":115200,\"channel\":%u}",
                 (unsigned long)active.nonce, operation, active.test, active.port, (unsigned long)active.nonce, active.flow_level ? 1U : 0U);
}

void prepare_pwm() {
    const uint16_t previous = pwm_width();
    active.nonce = next_id();
    while (active.pwm_step && pwm_width() == previous) { active.nonce = next_id(); }
    active.phase = Phase::Ready;
    send_peer_at(control_port, "{\"id\":%lu,\"op\":\"prepare_pwm\",\"test\":\"%s\",\"channel\":%u,\"nonce\":%lu,\"duration_ms\":2000}",
                 (unsigned long)active.nonce, active.test, active.channel, (unsigned long)active.nonce);
}

void begin_target() {
    if (!strncmp(active.test, "uart.", 5)) { prepare_uart(); return; }
    if (!strncmp(active.test, "pwm.", 4) && !strstr(active.test, "manual")) {
        active.channel = atoi(active.test + 4);
        if (active.channel < 1 || active.channel > 13) { finish("blocked", 1001, "Неизвестный PWM"); return; }
        prepare_pwm(); return;
    }
    if (!strncmp(active.test, "can.", 4)) {
        if (!dut_can_evidence) { finish("unavailable",9002,"Нужна прошивка DUT 0.3.3 с подтверждением физической передачи CAN"); return; }
        active.channel = atoi(active.test + 4);
        if (active.channel < 1 || active.channel > 2) { finish("blocked", 1001, "Неизвестный CAN"); return; }
        const unsigned i = active.channel - 1;
        active.nonce = next_id();
        bench_rtt::begin(i,active.nonce);
        bench_rtt::snapshot(i,"baseline");
        bench_can::arm(i,can[i] && can[i]->is_initialized(),hal.gpio->read(70+i));
        if (!can[i]) { can[i] = new ChibiOS::CANIface(i); }
        if (!can[i] || ((!can[i]->is_initialized() || can[i]->is_busoff()) && !can[i]->init(500000))) {
            finish("failed", 2101, "Контроллер CAN тестера не инициализирован"); return;
        }
        can[i]->clear_rx();
        hal.gpio->write(70 + i, 0);
        bench_can::ready(i,hal.gpio->read(70+i));
        active.can_errors = can[i]->getErrorCount();
        bench::put32(active.can_payload, active.nonce);
        bench::put32(active.can_payload + 4, active.nonce ^ 0xa55a3cc3U);
        active.phase = Phase::Ready;
        send_peer_at(control_port, "{\"id\":%lu,\"op\":\"prepare_can\",\"channel\":%u,\"nonce\":%lu,\"baud\":500000}",
                     (unsigned long)active.nonce, active.channel, (unsigned long)active.nonce);
        return;
    }
    if (!strncmp(active.test, "rcin.", 5)) {
        active.nonce = next_id(); active.phase = Phase::Ready;
        send_peer_at(control_port, "{\"id\":%lu,\"op\":\"prepare_rcin\",\"test\":\"%s\",\"nonce\":%lu}",
                     (unsigned long)active.nonce, active.test, (unsigned long)active.nonce);
        return;
    }
    active.nonce = next_id(); active.phase = Phase::PeerResult;
    if(!strcmp(active.test,"heater.control")) {
        send_peer_at(control_port,"{\"id\":%lu,\"op\":\"run\",\"test\":\"heater.control\",\"profile\":\"v2\",\"nonce\":%lu,\"target_centi\":%lu}",
                     (unsigned long)active.nonce,(unsigned long)active.nonce,(unsigned long)active.target_centi);
        return;
    }
    if (!strncmp(active.test, "i2c.", 4)) {
        Slave &slave = !strcmp(active.test, "i2c.j11") ? bench_i2c4 : bench_i2c2;
        slave.reset(active.nonce);
    }
    send_peer_at(control_port, "{\"id\":%lu,\"op\":\"run\",\"test\":\"%s\",\"profile\":\"%s\",\"nonce\":%lu}",
                 (unsigned long)active.nonce, active.test, active.profile, (unsigned long)active.nonce);
}

void ready() {
    active.peer_ready = true;
    if (!strncmp(active.test, "uart.", 5)) {
        if (strstr(active.test, ".flow")) { active.phase = Phase::PeerResult; return; }
        const bool receive = strstr(active.test, ".rx");
        bench::uart_pattern(active.pattern, active.nonce, active.port, receive ? 0xd0 : 0xa0);
        if (receive) {
            active.phase = Phase::UartReceive;
            send_peer_at(control_port, "{\"id\":%lu,\"op\":\"trigger\",\"nonce\":%lu}",
                         (unsigned long)active.nonce, (unsigned long)active.nonce);
        }
        else {
            if (ports[active.port]->write(active.pattern, 64) != 64) { finish("failed", 2001, "Не удалось передать тестовый пакет"); return; }
            active.phase = Phase::PeerResult;
        }
    } else if (!strncmp(active.test, "pwm.", 4)) {
        active.phase = Phase::PwmGuard; active.guard_until = AP_HAL::millis() + 100;
    } else if (!strncmp(active.test, "can.", 4)) {
        active.phase = Phase::CanEcho; active.next_can = 0;
    } else if (!strncmp(active.test, "rcin.", 5)) {
        bench_ppm_start(active.nonce); active.guard_until = AP_HAL::millis() + 500;
        active.phase = Phase::PeerResult;
    }
}

void peer_frame(uint8_t port, bench::Parser &parser) {
    const char *json = parser.payload();
    bench::Fields fields;
    if (!fields.parse(json)) { return; }
    char role[16]{}, event[24]{};
    fields.text("role", role, sizeof(role)); fields.text("event", event, sizeof(event));
    const uint32_t id = fields.number("id");
    if (parser.kind() == 2 && !strcmp(role, "dut") && port == discovery_port && discovery_id && id == discovery_id) {
        char new_uid[50]{}, profile[16]{};
        if (fields.number("protocol") != 3 || !fields.text("uid", new_uid, sizeof(new_uid)) || !fields.text("profile", profile, sizeof(profile)) || !*new_uid) { return; }
        if (dut_connected && strcmp(new_uid, dut_uid) && active.phase != Phase::Idle) {
            finish("blocked", 1008, "UID платы изменился при идентификации или переключении UART");
            dut_connected = false; discovery_id = 0; memset(uart_good, 0, sizeof(uart_good));
            send_usb(3, "{\"event\":\"dut_link\",\"connected\":false,\"code\":1008}"); return;
        }
        const uint32_t uptime = bench::get32(parser.data + 12);
        if (dut_connected && last_peer_uptime && uint32_t(uptime-last_peer_uptime) > 0x80000000U) {
            memset(uart_good, 0, sizeof(uart_good));
            finish("blocked", 1004, "Плата перезапустилась при идентификации");
            stop_hardware();
            send_usb(3, "{\"event\":\"dut_link\",\"connected\":false,\"code\":1004}");
        }
        if (strcmp(new_uid, dut_uid)) { memset(uart_good, 0, sizeof(uart_good)); }
        strncpy(dut_uid, new_uid, sizeof(dut_uid)-1); strncpy(dut_profile, profile, sizeof(dut_profile)-1);
        dut_connected = true; control_port = port; last_peer = AP_HAL::millis();
        dut_can_evidence = fields.truth("can_evidence");
        dut_attempt_sync = fields.truth("attempt_sync");
        dut_heater_target = fields.truth("heater_target") && !strcmp(profile,"v2");
        last_peer_uptime = bench::get32(parser.data + 12);
        discovery_id = 0;
        send_usb(3, "{\"event\":\"dut_info\",\"control_uart\":%u,\"info\":%s}", port, json);
        if (cleanup.waiting) { send_cleanup(); }
        if (active.phase == Phase::Identity) {
            finish(!strcmp(active.profile, dut_profile) ? "passed" : "blocked", !strcmp(active.profile, dut_profile) ? 0 : 1001,
                   !strcmp(active.profile, dut_profile) ? "Получены UID, роль и профиль платы" : "Профиль прошивки не соответствует выбранной плате");
        } else if (active.phase == Phase::Switch) {
            send_usb(3, "{\"event\":\"control_handoff\",\"stage\":\"confirmed\",\"control_uart\":%u}", port);
            begin_target();
        }
        return;
    }
    if (!dut_connected || port != control_port) { return; }
    char frame_uid[50]{};
    if (!fields.text("uid", frame_uid, sizeof(frame_uid))) { return; }
    if (strcmp(frame_uid, dut_uid)) {
        finish("blocked", 1008, "UID проверяемой платы изменился во время проверки");
        dut_connected = false; discovery_id = 0; stop_hardware();
        send_usb(3, "{\"event\":\"dut_link\",\"connected\":false,\"code\":1008}"); return;
    }
    const uint32_t peer_uptime = bench::get32(parser.data + 12);
    if (last_peer_uptime && uint32_t(peer_uptime - last_peer_uptime) > 0x80000000U) {
        finish("blocked", 1004, "Проверяемая плата перезапустилась");
        dut_connected = false; discovery_id = 0; last_peer_uptime = 0; stop_hardware();
        send_usb(3, "{\"event\":\"dut_link\",\"connected\":false,\"code\":1004}"); return;
    }
    last_peer_uptime = peer_uptime;
    last_peer = AP_HAL::millis();
    if(heater_update_peer && parser.kind()==2 && id==heater_update_peer) {
        reply(heater_update_pc,fields.truth("ok"),fields.number("code"));
        heater_update_pc=heater_update_peer=0;
        return;
    }
    if(!strcmp(event,"heater_ready") && id==active.nonce && !strcmp(active.test,"heater.control") && active.phase==Phase::PeerResult) {
        active.peer_ready=true;
        send_usb(3,"{\"event\":\"heater_ready\",\"request_id\":%lu,\"nonce\":%lu,\"dut_uid\":\"%s\",\"target_centi\":%lu}",
                 (unsigned long)active.pc_id,(unsigned long)active.nonce,dut_uid,(unsigned long)fields.number("target_centi"));
        return;
    }
    if (cleanup.peer_id && parser.kind() == 2 && id == cleanup.peer_id) {
        if (fields.truth("ok")) { cleanup_complete(); }
        else { cleanup_timeout(); }
        return;
    }
    if (parser.kind()==3 && !strcmp(event,"can_snapshot") && id==active.nonce) { send_usb(3,"{\"tester_request_id\":%lu,%s",(unsigned long)active.pc_id,json+1); return; }
    if (parser.kind() == 4 && !fields.find("source") && !fields.find("dut_uid") && fields.find("sensor")) {
        const size_t size = strlen(json);
        if (size > 1 && size < 1850) {
            send_usb(4, "{\"source\":\"dut\",\"dut_uid\":\"%s\",%s", dut_uid, json+1);
        }
        return;
    }
    if (active.phase == Phase::Idle && manual_pending && parser.kind()==3 && id == active.nonce && !strcmp(event,"peer_result")) {
        char test[48]{}, state[20]{}, detail[256]{};
        fields.text("test",test,sizeof(test)); fields.text("state",state,sizeof(state)); fields.text("detail",detail,sizeof(detail));
        const uint32_t code=fields.number("code",UINT32_MAX);
        if (!strcmp(test,active.test) && (!strcmp(state,"failed") || !strcmp(state,"blocked")) && code>0 && code<=9999) {
            active.phase=Phase::PeerResult;
            finish(state,code,*detail?detail:"Воздействие прервано проверяемой платой","","","dut");
        }
        return;
    }
    if (active.phase == Phase::Idle) { return; }
    if (active.phase == Phase::Switch && parser.kind() == 2 && id == discovery_id && fields.truth("ok")) {
        send_peer_at(discovery_port, "{\"id\":%lu,\"op\":\"info\"}", (unsigned long)discovery_id);
        return;
    }
    if (id != active.nonce) { return; }
    if (parser.kind() == 2 && !fields.truth("ok")) {
        finish("blocked", fields.number("code", 1006), "Проверяемая плата отклонила команду"); return;
    }
    if (parser.kind() == 2 && fields.truth("ok")) {
        active.peer_ready = true;
        if (active.phase == Phase::Ready) { ready(); }
        return;
    }
    if (parser.kind() != 3) { return; }
    if (!strcmp(event,"can_observation") &&
        (active.phase==Phase::CanEcho || active.phase==Phase::CanObserve) && fields.number("channel")==active.channel) {
        uint32_t received=0,confirmed=0;
        if(!fields.uint32("rx_frames",received) || !fields.uint32("tx_frames",confirmed) ||
           !bench_can::decode(fields,active.can_peer_trace,active.can_peer_silent)) { return; }
        const auto *words=active.can_peer_trace.word;
        if (words[bench_can::Schema] && words[bench_can::Logical]!=active.channel) { return; }
        active.can_peer_rx=received;
        active.can_peer_tx=confirmed;
        active.can_peer_observed=active.can_peer_has_trace=true;
        if(active.phase==Phase::CanObserve) { finish("failed",active.can_fault_code,active.can_fault_detail); }
        return;
    }
    if (!strcmp(event,"can_result") && active.phase==Phase::CanEcho && fields.number("channel")==active.channel) {
        uint32_t received=0,confirmed=0,errors=0;
        if (!fields.uint32("rx_frames",received) || !fields.uint32("tx_frames",confirmed) || !fields.uint32("errors",errors)) return;
        if (errors) { finish("failed",2105,"Проверяемая плата сообщила об ошибках CAN"); return; }
        if (received>=3 && confirmed>=3) {
            active.can_peer_clean=active.can_peer_observed=true;
            active.can_peer_rx=received; active.can_peer_tx=confirmed;
        }
        return;
    }
    if (!strcmp(event, "flow_result") && strstr(active.test, ".flow") && active.phase == Phase::PeerResult) {
        if (flow_input(active.port) != active.flow_level || fields.number("level", 2) != unsigned(active.flow_level)) {
            finish("failed", 2004, "Состояния RTS/CTS не совпадают с заданными"); return;
        }
        if (!active.flow_level) { active.flow_level = true; prepare_uart(); }
        else { finish("passed", 0, "RTS и CTS проверены в обоих логических состояниях"); }
        return;
    }
    if (strcmp(event, "peer_result")) { return; }
    char test[48]{}, state[20]{}, detail[256]{}, expected[120]{}, actual_text[160]{};
    fields.text("test", test, sizeof(test)); fields.text("state", state, sizeof(state));
    fields.text("detail", detail, sizeof(detail)); fields.text("expected", expected, sizeof(expected)); fields.text("actual", actual_text, sizeof(actual_text));
    if (strcmp(test, active.test)) { return; }
    if (strcmp(state, "passed") && strcmp(state, "failed") && strcmp(state, "blocked") && strcmp(state, "needs_action") && strcmp(state, "unavailable")) { return; }
    const uint32_t result_code = fields.number("code", UINT32_MAX);
    if (result_code > 9999 || (!strcmp(state, "passed") && result_code != 0)) { return; }
    if (!strncmp(active.test, "uart.", 5) && strstr(active.test, ".tx")) {
        active.uart_bytes = fields.number("bytes");
    }
    if (!strcmp(state, "passed") && active.phase != Phase::PeerResult) { return; }
    // Peer acknowledgements cannot replace the tester's independent measurements.
    if (!strcmp(state, "passed") && (!strncmp(active.test, "can.", 4) ||
        (!strncmp(active.test, "pwm.", 4) && !strstr(active.test, "manual")) ||
        (!strncmp(active.test, "uart.", 5) && (strstr(active.test, ".rx") || strstr(active.test, ".flow"))))) { return; }
    if (!strncmp(active.test, "uart.", 5) && strstr(active.test, ".tx") && !strcmp(state, "passed")) {
        if (active.phase != Phase::PeerResult) { return; }
        uint32_t crc = 0;
        if (fields.number("bytes") != 64 || !fields.uint32("crc", crc) || crc != bench::get32(active.pattern+60)) {
            finish("failed", 2002, "Плата не подтвердила содержимое переданных 64 байт"); return;
        }
        uart_good[active.port] |= 1;
    }
    if (!strncmp(active.test, "rcin.", 5) && !strcmp(state, "passed")) {
        // An ACK or an early declaration cannot prove that RCIN decoded the generated challenge.
        if (bench_ppm_frames() < 3 || fields.number("frames") < 3) { return; }
        bool values_match = fields.number("channels") == 8;
        for (unsigned i = 0; i < 8; i++) {
            char key[5]; snprintf(key, sizeof(key), "ch%u", i+1);
            uint32_t value = 0; const uint32_t target = bench::ppm_channel(active.nonce, i);
            values_match = fields.uint32(key, value) && value >= target-25 && value <= target+25 && values_match;
        }
        if (!values_match) {
            finish("failed", 2403, "RCIN: значения каналов не совпали с заданием"); return;
        }
        if (!strcmp(active.test, "rcin.loss") &&
            (bench_ppm_running() || !active.ppm_stopped_at || uint32_t(AP_HAL::millis()-active.ppm_stopped_at) < 100)) { return; }
        if (!strcmp(active.test, "rcin.loss") && (!fields.truth("lost") || fields.number("silence_ms") < 100)) {
            finish("failed", 2404, "RCIN: потеря сигнала после остановки генератора не подтверждена"); return;
        }
    }
    if (!strncmp(active.test, "i2c.", 4) && !strcmp(state, "passed")) {
        Slave &slave = !strcmp(active.test, "i2c.j11") ? bench_i2c4 : bench_i2c2;
        uint32_t echoed = 0;
        for (unsigned i = 0; i < 4; i++) { echoed |= uint32_t(slave.memory[16+i]) << (8*i); }
        if (!slave.addressed || !slave.received || !slave.transmitted || echoed != active.nonce || slave.errors) {
            finish("failed", 2203, "Тестер не подтвердил полный обмен и запись текущего задания I2C"); return;
        }
    }
    finish(state, fields.number("code"), *detail ? detail : "Результат проверяемой платы", expected, actual_text, "dut");
}

void run(const bench::Command &command) {
    if(!strcmp(command.test,"heater.control")) {
        if(manual_pending || cleanup.required) {
            reply(command.id,false,1006,"Дождитесь завершения проверки и подтверждения STOP"); return;
        }
        if(strcmp(command.profile,"v2") || !dut_connected || strcmp(dut_profile,"v2") ||
           !dut_heater_target || !bench::heater_target_valid(command.target_centi)) {
            reply(command.id,false,1001,"Ручная цель требует Mini 1.2 и поддержки heater_target; диапазон 40..60 C"); return;
        }
        if(active.phase!=Phase::Idle && !strcmp(active.test,"heater.control") && active.phase==Phase::PeerResult && active.peer_ready && !heater_update_pc) {
            heater_update_peer=next_id(); heater_update_pc=command.id; heater_update_started=AP_HAL::millis();
            send_peer_at(control_port,"{\"id\":%lu,\"op\":\"heater_target\",\"profile\":\"v2\",\"nonce\":%lu,\"target_centi\":%lu}",
                         (unsigned long)heater_update_peer,(unsigned long)active.nonce,(unsigned long)command.target_centi);
            return;
        }
    }
    if (active.phase != Phase::Idle) { reply(command.id, false, 1006, "Проверка уже выполняется"); return; }
    if (strcmp(command.profile, "v1") && strcmp(command.profile, "v2") && strcmp(command.profile, "v2_vib")) {
        reply(command.id, false, 1001, "Выберите ревизию платы"); return;
    }
    if (manual_pending) {
        manual_pending = false;
        start_cleanup();
    }
    if (cleanup.required) {
        if (cleanup.waiting && !cleanup.next.id) { cleanup.next = command; }
        else { reply(command.id, false, 1005, "Остановка проверяемой платы ещё не подтверждена"); }
        return;
    }
    active = Active{};
    strncpy(active.test, command.test, sizeof(active.test)-1); strncpy(active.profile, command.profile, sizeof(active.profile)-1);
    active.target_centi=command.target_centi;
    active.pc_id = command.id; active.started = AP_HAL::millis(); active.deadline = active.started + 8000;
    active.phase = Phase::PeerResult;
    reply(command.id, true);
    if (!strcmp(active.test, "tester.usb")) { finish("passed", 0, "Подтверждён обмен MBX3 между ПК и тестером", "CRC-framed round trip", "MBX3 protocol 3"); return; }
    if (!strcmp(active.test, "dut.identity")) { active.phase = Phase::Identity; discover(); return; }
    if (!dut_connected) { finish("blocked", 1003, "Нет связи с проверяемой платой"); return; }
    if (!dut_attempt_sync) { finish("blocked", 1007, "DUT HEX не поддерживает синхронизацию попыток и подтверждение остановки"); return; }
    if (strcmp(active.profile, dut_profile)) { finish("blocked", 1001, "Профиль прошивки не соответствует выбранной плате"); return; }
    if (!strcmp(active.test, "dshot.capture") || !strcmp(active.test, "rcin.sbus")) {
        finish("unavailable", 9002, "Этот быстрый режим пока не реализован и не проверен на стенде"); return;
    }
    if (!strcmp(active.test,"heater.control")) { active.deadline=active.started+230000; }
    else if (!strcmp(active.test, "heater.warmup")) { active.deadline = active.started + 230000; }
    else if (!strcmp(active.test, "stress.combined")) { active.deadline = active.started + 40000; }
    else if (!strcmp(active.test, "sd.rw")) { active.deadline = active.started + 18000; }
    else if (!strcmp(active.test, "safety.button")) { active.deadline = active.started + 33000; }
    begin_target();
}

void command(const bench::Command &c) {
    last_pc = AP_HAL::millis();
    if (!strcmp(c.op, "info")) {
        if (c.nonce && c.nonce != pc_session) {
            if (cleanup.next.id) { cleanup.next = bench::Command{}; }
            finish("cancelled", 1005, "Подключён новый сеанс ПК");
            pc_session = c.nonce;
            last_pc_run = 0;
        }
        send_usb(2, "{\"id\":%lu,\"ok\":true,\"role\":\"tester\",\"profile\":\"v2_tester\",\"protocol\":3,\"version\":\"0.3.13\",\"build_id\":\"%s\",\"uid\":\"%s\",\"heater_target\":true,\"attempt_sync\":true,\"pwm_channels\":13,\"pwm_method\":\"gpio_irq_sequential\",\"dut_connected\":%s}",
                 (unsigned long)c.id, MYBOX_BENCH_BUILD_ID, uid, dut_connected ? "true" : "false"); return;
    }
    if (!strcmp(c.op, "ping")) { reply(c.id, true); return; }
    if (!strcmp(c.op, "discover")) {
        if (active.phase != Phase::Idle) { reply(c.id, false, 1006, "Выполняется проверка"); return; }
        reply(c.id, true); discover(); return;
    }
    if (!strcmp(c.op, "run")) {
        if (!pc_session || c.nonce != pc_session) { reply(c.id, false, 1007, "Нужна версия программы ПК с синхронизацией попыток"); return; }
        if (last_pc_run && int32_t(c.id - last_pc_run) <= 0) { return; }
        last_pc_run = c.id;
        run(c);
        return;
    }
    if (!strcmp(c.op, "stop")) {
        if (cleanup.pc_id) { reply(cleanup.pc_id, false, 1006, "Остановка заменена новой командой"); }
        if (cleanup.next.id) { reply(cleanup.next.id, false, 1006, "Запуск отменён"); cleanup.next = bench::Command{}; }
        if (active.phase != Phase::Idle) { finish("cancelled", 0, "Остановлено по команде ПК"); }
        stop_hardware();
        if (dut_connected && !dut_attempt_sync) {
            reply(c.id, false, 1007, "DUT HEX не поддерживает подтверждение остановки"); return;
        }
        if (dut_connected || manual_pending || cleanup.required) { start_cleanup(c.id); }
        else { reply(c.id, true); }
        manual_pending = false;
        return;
    }
    if (!strcmp(c.op, "manual")) {
        if (!manual_pending || active.phase!=Phase::Idle || !dut_connected || strcmp(c.test,active.test) ||
            (strcmp(c.answer,"pass") && strcmp(c.answer,"fail") && strcmp(c.answer,"skip"))) {
            reply(c.id,false,1006,"Ручной шаг уже завершён или подтверждение относится к другой проверке"); return;
        }
        manual_pending=false; start_cleanup(c.id); return;
    }
    reply(c.id, false, 1006, "Неизвестная команда");
}

void measurement() {
    const uint32_t now = AP_HAL::millis();
    if (active.phase == Phase::Idle) { return; }
    if (active.phase == Phase::CanObserve) {
        if (now-active.can_fault_at >= 200) { finish("failed",active.can_fault_code,active.can_fault_detail); }
        return;
    }
    if (now - active.started > active.deadline - active.started) {
        if (active.phase==Phase::CanEcho && active.can_replies>=3 && !active.can_peer_clean) {
            finish("blocked",1006,"CAN-ответы получены, но DUT не подтвердил завершение передачи и отсутствие ошибок","DUT RX/TX >=3; errors=0","CAN replies present; control evidence missing"); return;
        }
        const uint16_t code = active.phase == Phase::Identity ? 1003 : active.phase == Phase::UartReceive ? 2001 :
                              active.phase == Phase::CanEcho ? 2101 : active.phase == Phase::PwmMeasure ? 2301 : 1006;
        const bool measurement_started = active.phase == Phase::UartReceive || active.phase == Phase::CanEcho || active.phase == Phase::PwmMeasure;
        finish(measurement_started ? "failed" : "blocked", code, "Ожидаемый ответ или сигнал не получен за время проверки"); return;
    }
    if (active.phase == Phase::PwmGuard && int32_t(now - active.guard_until) >= 0) {
        if (!pwm.start(active.channel)) { finish("blocked", 9002, "Не удалось включить измерительный вход PWM тестера"); return; }
        active.phase = Phase::PwmMeasure;
        send_peer_at(control_port, "{\"id\":%lu,\"op\":\"trigger\",\"nonce\":%lu}",
                     (unsigned long)active.nonce, (unsigned long)active.nonce);
    }
    if (active.phase == Phase::PwmMeasure && pwm.pulses >= 8 && pwm.periods >= 7) {
        chSysLock();
        const uint32_t width = pwm.width_sum / pwm.pulses, period = pwm.period_sum / pwm.periods;
        const uint32_t low = pwm.min_width, high = pwm.max_width;
        const uint32_t period_low = pwm.min_period, period_high = pwm.max_period;
        chSysUnlock();
        const uint16_t target = pwm_width();
        char actual[160]; snprintf(actual, sizeof(actual), "width_us=%lu; min=%lu; max=%lu; period_us=%lu; period_min=%lu; period_max=%lu", (unsigned long)width, (unsigned long)low, (unsigned long)high, (unsigned long)period, (unsigned long)period_low, (unsigned long)period_high);
        if (period_low < 19750 || period_high > 20250) { finish("failed", 2302, "Период PWM отличается от заданных 20 мс", "every period_us=20000 +/-250", actual); return; }
        if (low + 25 < target || high > target + 25) { finish("failed", 2303, "Длительность PWM отличается от текущего задания", "nonce-derived width +/-25 us", actual); return; }
        pwm.stop();
        if (!active.pwm_step) { active.pwm_first = width; active.pwm_step = 1; prepare_pwm(); }
        else { finish("passed", 0, "Измерены два заданных уровня PWM и период", "two nonce-derived widths; 50 Hz", actual); }
    }
    if (active.phase == Phase::UartReceive) {
        if (active.matched == 64) {
            if (ports[active.port]->available()) { finish("failed",2002,"UART: после 64 байт получены лишние данные"); return; }
            if (int32_t(now-active.guard_until)>=0) {
                uart_good[active.port] |= 2;
                finish("passed",0,"Приняты ровно 64 байта; 20 мс без лишних данных","64 bytes; nonce; direction; CRC; 20 ms quiet","64 matching bytes");
            }
            return;
        }
        for (unsigned budget = 0; budget < 256 && ports[active.port]->available(); budget++) {
            const int16_t byte = ports[active.port]->read(); if (byte < 0) { break; }
            active.uart_bytes++;
            if (uint8_t(byte) != active.pattern[active.matched]) {
                char actual[80];
                snprintf(actual,sizeof(actual),"index=%u; expected=0x%02X; actual=0x%02X",
                         unsigned(active.matched),unsigned(active.pattern[active.matched]),unsigned(byte));
                finish("failed", 2002, "UART: принятый байт не совпал с заданием", "64 challenge bytes",actual); break;
            }
            active.matched++;
            if (active.matched == 64) {
                active.guard_until=now+20; break;
            }
        }
    }
    if (active.phase == Phase::CanEcho) {
        const unsigned i = active.channel - 1;
        if (can[i]->is_busoff()) { can_fault(2102, "Контроллер CAN перешёл в bus-off"); return; }
        if (bench_can::observed_error(i) || can[i]->getErrorCount() != active.can_errors) { can_fault(2105, "Во время проверки CAN появились ошибки контроллера"); return; }
        AP_HAL::CANFrame tx(0x6a0 + i, active.can_payload, 8);
        bool read = true, write = true;
        can[i]->select(read, write, &tx, AP_HAL::micros64());
        if (bench_can::observed_error(i)) { can_fault(2105, "Аппаратная ошибка FDCAN при опросе"); return; }
        if (now - active.next_can >= 100) {
            const int16_t rc=can[i]->send(tx, AP_HAL::micros64()+50000, AP_HAL::CANIface::AbortOnError);
            bench_can::sent(i,write,rc,tx.id,tx.dlc,AP_HAL::CANIface::AbortOnError); active.next_can = now;
        }
        for (unsigned budget = 0; budget < 16; budget++) {
            AP_HAL::CANFrame rx; uint64_t stamp = 0; AP_HAL::CANIface::CanIOFlags flags = 0;
            if (can[i]->receive(rx, stamp, flags) <= 0) { break; }
            const bool match=rx.id==0x6b0+i && rx.dlc==8 && !memcmp(rx.data,active.can_payload,8);
            bench_can::received(i,rx.id,match?1:rx.id!=0x6b0+i?2:3,rx.dlc,
                                rx.dlc>=4?bench::get32(rx.data):0,rx.dlc>=8?bench::get32(rx.data+4):0);
            if (match) {
                if (can[i]->is_busoff() || can[i]->getErrorCount() != active.can_errors) {
                    can_fault(can[i]->is_busoff() ? 2102 : 2105, "CAN: ответ получен с ошибками контроллера"); return;
                }
                active.can_replies++;
            }
        }
        if (active.can_replies>=3 && active.can_peer_clean) {
            finish("passed",0,"CAN: три физических ответа и подтверждение DUT без ошибок","3 nonce echoes; confirmed DUT TX; zero errors","tester RX >=3; DUT RX/TX >=3; errors=0");
        }
    }
    if (active.phase == Phase::PeerResult && !strcmp(active.test, "rcin.loss") && !active.ppm_stopped_at && int32_t(now - active.guard_until) >= 0) {
        bench_ppm_stop(); active.ppm_stopped_at = now;
    }
}
}

void setup() {
    usb = hal.serial(0); usb->begin(115200, 8192, 16384);
    hal.util->set_soft_armed(false);
    for (unsigned i = 1; i <= 5; i++) {
        ports[i] = hal.serial(i); ports[i]->begin(115200, 512, 512);
        ports[i]->set_flow_control(AP_HAL::UARTDriver::FLOW_CONTROL_DISABLE);
    }
    uint8_t binary[24]{}; uint8_t size = sizeof(binary);
    if (hal.util->get_system_id_unformatted(binary, size)) {
        for (unsigned i = 0; i < size && i < 24; i++) { snprintf(uid + i*2, sizeof(uid) - i*2, "%02X", binary[i]); }
    } else { strcpy(uid, "UID-unavailable"); }
    bench_rtt::initialize("tester","0.3.13",uid,"v2_tester",MYBOX_BENCH_BUILD_ID);
    stop_hardware(); bench_i2c_start();
    last_pc = AP_HAL::millis();
    hal.scheduler->register_timer_process(FUNCTOR_BIND(&safety_timer, &SafetyTimer::tick, void));
}

void loop() {
    const uint32_t now = AP_HAL::millis();
    // A later ping cannot revive an operation whose independent safety lease already expired.
    if (pc_lease_expired || (active.phase != Phase::Idle && now-last_pc > 750)) {
        if (cleanup.next.id) {
            reply(cleanup.next.id, false, 1005, "Запуск отменён после истечения связи с ПК");
            cleanup.next = bench::Command{};
        }
        finish("cancelled", 1005, "Проверка отменена после истечения связи с ПК");
        pc_lease_expired = false;
    }
    for (unsigned budget = 0; budget < 1024 && usb->available(); budget++) {
        const int16_t byte = usb->read(); if (byte < 0) { break; }
        if (usb_parser.feed(byte, now)) {
            do {
                if (usb_parser.kind() == 1) {
                    bench::Command c;
                    if (c.parse(usb_parser.payload())) { command(c); }
                    else { send_usb(3, "{\"event\":\"error\",\"code\":1006,\"detail\":\"BAD_COMMAND\"}"); }
                }
            } while (usb_parser.consume());
        }
    }
    for (unsigned i = 1; i <= 5; i++) {
        // Data and the control acknowledgement travel on independent UARTs.
        // Reserve the measured RX port as soon as the DUT is asked to send.
        if (active.port == i && (active.phase == Phase::UartReceive ||
            (active.phase == Phase::Ready && !strncmp(active.test, "uart.", 5) && strstr(active.test, ".rx")))) { continue; }
        for (unsigned budget = 0; budget < 768 && ports[i]->available(); budget++) {
            const int16_t byte = ports[i]->read(); if (byte < 0) { break; }
            if (peer_parser[i].feed(byte, now)) {
                do { peer_frame(i, peer_parser[i]); } while (peer_parser[i].consume());
            }
        }
    }
    if(heater_update_pc && uint32_t(now-heater_update_started)>2000) {
        finish("blocked",1005,"Нет подтверждения изменения цели; нагрев остановлен");
    }
    measurement();
    if (cleanup.waiting) {
        if (uint32_t(AP_HAL::millis() - cleanup.started) > 2000) { cleanup_timeout(); }
        else { send_cleanup(); }
    }
    if (deferred_count && write_frame(usb, deferred[0].kind, deferred[0].body, seq)) {
        deferred_count--;
        for (unsigned i = 0; i < deferred_count; i++) { deferred[i] = deferred[i+1]; }
    }
    if (!dut_connected && discovery_id && int32_t(AP_HAL::millis()-discovery_started) > 700 && discovery_port == 5) {
        discovery_port = 1; discovery_started = now;
        send_peer_at(1, "{\"id\":%lu,\"op\":\"info\"}", (unsigned long)discovery_id);
    }
    if (dut_connected && now-last_ping >= 300) {
        last_ping = now; send_peer_at(control_port, "{\"id\":%lu,\"op\":\"ping\"}", (unsigned long)next_id());
    }
    const uint32_t guard_now = AP_HAL::millis();
    if (dut_connected && guard_now-last_peer > 2000) {
        finish("blocked", 1005, "Потеря служебной связи с проверяемой платой");
        dut_connected = false; stop_hardware();
        send_usb(3, "{\"event\":\"dut_link\",\"connected\":false}");
    }
    if (active.phase != Phase::Idle && guard_now-last_pc > 750) { finish("cancelled", 1005, "Прекращение проверки: нет связи с ПК"); }
    if (now-last_status >= 1000) {
        last_status = now;
        send_usb(3, "{\"event\":\"link\",\"uptime_ms\":%lu,\"parser_errors\":%lu,\"dropped_tx\":%lu,\"dut_connected\":%s}",
                 (unsigned long)now, (unsigned long)usb_parser.errors, (unsigned long)dropped_tx, dut_connected ? "true" : "false");
    }
    hal.gpio->write(91, (now / 400U) & 1U);
    bench_rtt::drain();
    hal.scheduler->delay_microseconds(500);
}
AP_HAL_MAIN();
