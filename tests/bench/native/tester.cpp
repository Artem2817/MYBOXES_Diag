// Execute the production tester state machine against simulated HAL endpoints.
#include "MyboxBenchTester.cpp"
#include <stdio.h>
#include "serve.h"
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#endif
bool fake_ppm_running=false;
uint32_t fake_ppm_frames=0;
bool PwmInput::start(uint8_t channel) { pin=channel+49; pulses=periods=0; return true; }
void PwmInput::stop() { pin=0; }
void PwmInput::edge(uint8_t,bool,uint32_t) {}
Slave bench_i2c2, bench_i2c4;
void Slave::reset(uint32_t) { addressed=received=transmitted=errors=0; }
void Slave::irq() {}
void bench_i2c_start() {}
void bench_ppm_start(uint32_t) { fake_ppm_running=true; fake_ppm_frames=0; }
void bench_ppm_stop() { fake_ppm_running=false; }
bool bench_ppm_running() { return fake_ppm_running; }
uint32_t bench_ppm_frames() { return fake_ppm_frames; }
uint16_t bench_channel_value(uint32_t n,uint8_t c) { return bench::ppm_channel(n,c); }
void inject(const char *json,uint8_t kind=3,uint8_t port=0,uint32_t uptime=0) {
 uint8_t b[bench::MAX_PAYLOAD+20]; bench::Parser p;
 auto n=bench::encode(b,kind,1,uptime?uptime:fake_ms,json);
 for(size_t i=0;i<n;i++) if(p.feed(b[i],fake_ms)) peer_frame(port ? port : control_port,p);
}
void peer_pass() {
 char j[900]; snprintf(j,sizeof(j),"{\"event\":\"peer_result\",\"uid\":\"DUT1\",\"id\":%u,\"test\":\"%s\",\"state\":\"passed\",\"code\":0,\"frames\":4,\"channels\":8,\"lost\":true,\"silence_ms\":150",active.nonce,active.test);
 for(unsigned i=0;i<8;i++) {
  auto size=strlen(j); snprintf(j+size,sizeof(j)-size,",\"ch%u\":%u",i+1,bench::ppm_channel(active.nonce,i));
 }
 strcat(j,"}");
 inject(j);
}
void ack() {
 char j[150]; snprintf(j,sizeof(j),"{\"uid\":\"DUT1\",\"id\":%u,\"ok\":true}",active.nonce); inject(j,2);
}
void start(const char *test) {
 static uint32_t request=18;
 bench::Command c; c.id=++request; c.nonce=pc_session; strcpy(c.op,"run"); strcpy(c.profile,"v2"); strcpy(c.test,test); command(c);
}
void pwm_sample(bool jitter=false) {
 pwm.pulses=8; pwm.periods=7; pwm.width_sum=8*pwm_width(); pwm.period_sum=7*20000;
 pwm.min_width=pwm.max_width=pwm_width(); pwm.min_period=jitter ? 10000 : 20000; pwm.max_period=jitter ? 30000 : 20000;
 measurement();
}
int main(int argc,char **argv) {
#ifdef _WIN32
 _setmode(_fileno(stdout),_O_BINARY);
#endif
 if(argc!=2) return 2;
 setup(); dut_connected=true; dut_can_evidence=true; strcpy(dut_uid,"DUT1"); strcpy(dut_profile,"v2"); last_peer=fake_ms;
 const char *s=argv[1];
 if(!strcmp(s,"serve")) { dut_connected=false; dut_uid[0]=0; return native_serve(); }
 dut_attempt_sync=true; pc_session=1;
 if(!strcmp(s,"can_snapshot_forward")) {
  start("can.2"); ack();
  bench_rtt::Capture captured; captured.valid=true; captured.nonce=active.nonce;
  captured.source=2; captured.us=123456; captured.irq_ir=3; captured.irq_us=123000;
  for(unsigned i=0;i<32;i++) captured.value[i]=0x100+i;
  bench_rtt::state().capture[1]=captured;
  bench_rtt::state().role="dut";
  char json[1024];
  const auto size=bench_rtt::capture_json(1,"DUT1","dut-host-build",0,json,sizeof(json));
  bench_rtt::state().role="tester";
  if(!size) return 40;
  inject(json);
 } else if(!strcmp(s,"uart_noise") || !strcmp(s,"uart_valid") || !strcmp(s,"uart_extra")) {
  start("uart.j13.rx"); ack(); if(!strcmp(s,"uart_noise")) ports[1]->rx.push_back(0xff);
  for(auto b:active.pattern) { ports[1]->rx.push_back(b); }
  if(!strcmp(s,"uart_extra")) ports[1]->rx.push_back(0xff);
  measurement(); fake_ms+=20; measurement();
 } else if(!strcmp(s,"handoff_half")) {
  start("uart.j13.rx"); ack(); for(auto b:active.pattern) ports[1]->rx.push_back(b); measurement(); fake_ms+=20; measurement();
  char stopped[100]; snprintf(stopped,sizeof(stopped),"{\"id\":%lu,\"ok\":true,\"uid\":\"DUT1\"}",(unsigned long)cleanup.peer_id);
  inject(stopped,2);
  usb->tx.clear(); start("uart.j14.tx");
 } else if(!strcmp(s,"uart_tx_valid") || !strcmp(s,"uart_tx_badcrc") || !strcmp(s,"uart_tx_early")) {
  start("uart.j13.tx"); if(strcmp(s,"uart_tx_early")) ack();
  char j[400]; snprintf(j,sizeof(j),"{\"event\":\"peer_result\",\"uid\":\"DUT1\",\"id\":%u,\"test\":\"uart.j13.tx\",\"state\":\"passed\",\"code\":0,\"bytes\":64,\"crc\":%u}",active.nonce,!strcmp(s,"uart_tx_badcrc") ? 0 : bench::get32(active.pattern+60)); inject(j);
 } else if(!strcmp(s,"rcin_early")) { start("rcin.ppm"); peer_pass(); }
 else if(!strcmp(s,"rcin_loss_early")) { start("rcin.loss"); ack(); fake_ppm_frames=4; peer_pass(); }
 else if(!strcmp(s,"rcin_loss_valid")) {
  start("rcin.loss"); ack(); fake_ppm_frames=4; fake_ms+=500; measurement(); fake_ms+=150; peer_pass();
 } else if(!strcmp(s,"rcin_valid")) { start("rcin.ppm"); ack(); fake_ppm_frames=4; fake_ms+=100; peer_pass(); }
 else if(!strcmp(s,"can2_early_aggregate_after_send") || !strcmp(s,"can2_early_aggregate_before_send") ||
         !strcmp(s,"can2_early_aggregate_dar_send")) {
  const bool dar=!strcmp(s,"can2_early_aggregate_dar_send");
  const bool after_send=dar || !strcmp(s,"can2_early_aggregate_after_send");
  control_port=after_send ? 1 : 5;
  start("can.1"); ack();
  for(unsigned i=0;i<4;i++) can[0]->rx.emplace_back(0x6b0,active.can_payload,8);
  char frames[200];
  snprintf(frames,sizeof(frames),"{\"uid\":\"DUT1\",\"id\":%u,\"event\":\"can_result\",\"channel\":1,\"rx_frames\":4,\"tx_frames\":4,\"errors\":0}",active.nonce);
  inject(frames); measurement();
  char stopped[100]; snprintf(stopped,sizeof(stopped),"{\"id\":%lu,\"ok\":true,\"uid\":\"DUT1\"}",(unsigned long)cleanup.peer_id);
  inject(stopped,2);
  start("can.2");
  fake_ms+=23;
  measurement();
  if(!can[1]->sent.empty()) return 32;
  ack();
  if(after_send && !dar) can[1]->error_on_send=true;
  if(!after_send) can[1]->errors++;
  measurement(); fake_ms++;
  if(after_send) {
   bench_can::tx_header(1,0x6a1U<<18,8U<<16);
   bench_can::capture(1,0x10008,3);
   bench_can::capture(1,0x20010,1);
  }
  measurement();
  if(can[1]->sent.size()!=(after_send ? 1U : 0U) || can[0]->errors || active.phase!=Phase::CanObserve) return 33;
  if(after_send) {
   char trace[bench_can::Encoded+1], observed[501];
   bench_can::arm(1);
   bench_can::ready(1,false);
   bench_can::fifo(1,0,0x456U<<18,8U<<16);
   bench_can::received(1,0x456,2);
   const auto observation=bench_can::finish(1,false);
   bench_can::encode(trace,observation);
   const int length=snprintf(observed,sizeof(observed),"{\"uid\":\"DUT1\",\"id\":%u,\"event\":\"can_observation\",\"channel\":2,\"rx_frames\":0,\"tx_frames\":0,\"fdcan\":\"%s\"}",active.nonce,trace);
   if(length<0 || length+20>512) return 34;
   inject(observed);
  } else {
   fake_ms+=201; measurement();
  }
 } else if(!strcmp(s,"can_cancel_repeat")) {
  start("can.2"); ack(); measurement();
  const uint32_t first=active.nonce;
  bench_can::capture(1,0x10008,3);
  bench::Command stop; stop.id=50; strcpy(stop.op,"stop"); command(stop);
  char stopped[180];
  snprintf(stopped,sizeof(stopped),"{\"id\":%lu,\"ok\":true,\"uid\":\"DUT1\"}",(unsigned long)cleanup.peer_id);
  inject(stopped,2);
  start("can.2"); ack();
  if(first==active.nonce || bench_can::snapshot(1).word[bench_can::ErrorPolls]) return 35;
  can[1]->errors++;
  measurement();
  if(active.phase!=Phase::CanObserve) return 36;
  char late[200];
  snprintf(late,sizeof(late),"{\"uid\":\"DUT1\",\"id\":%lu,\"event\":\"can_observation\",\"channel\":2,\"rx_frames\":0,\"tx_frames\":0}",(unsigned long)first);
  inject(late);
  if(active.phase!=Phase::CanObserve) return 37;
  fake_ms+=201; measurement();
 } else if(!strcmp(s,"can_errors")) {
  start("can.1"); ack(); can[0]->errors++; can[0]->rx.emplace_back(0x6b0,active.can_payload,8); measurement();
  fake_ms+=201; measurement();
 } else if(!strcmp(s,"can_valid") || !strcmp(s,"can_no_proof") || !strcmp(s,"can_peer_failure") || !strcmp(s,"can_proof_timeout")) {
  start("can.1"); ack(); for(unsigned i=0;i<3;i++) can[0]->rx.emplace_back(0x6b0,active.can_payload,8); measurement();
  if(!strcmp(s,"can_valid")) {
   char j[300]; snprintf(j,sizeof(j),"{\"uid\":\"DUT1\",\"id\":%u,\"event\":\"can_result\",\"channel\":1,\"rx_frames\":3,\"tx_frames\":3,\"errors\":0}",active.nonce); inject(j); measurement();
  } else if(!strcmp(s,"can_peer_failure")) {
   char j[300]; snprintf(j,sizeof(j),"{\"uid\":\"DUT1\",\"id\":%u,\"event\":\"peer_result\",\"test\":\"can.1\",\"state\":\"failed\",\"code\":2105}",active.nonce); inject(j);
  } else if(!strcmp(s,"can_proof_timeout")) { fake_ms+=8001; measurement(); }
 } else if(!strcmp(s,"pwm_challenge") || !strcmp(s,"pwm_jitter")) {
  start("pwm.1"); const auto first=pwm_width(); ack(); fake_ms+=100; measurement();
  pwm_sample(!strcmp(s,"pwm_jitter"));
  if(!strcmp(s,"pwm_challenge") && pwm_width()==first) return 4;
 } else if(!strcmp(s,"pwm_peer_forgery")) { start("pwm.1"); peer_pass(); }
 else if(!strcmp(s,"i2c_noexchange") || !strcmp(s,"i2c_valid")) {
  start("i2c.j5");
  if(!strcmp(s,"i2c_valid")) {
   bench_i2c2.addressed=2; bench_i2c2.received=5; bench_i2c2.transmitted=8;
   for(unsigned i=0;i<4;i++) bench_i2c2.memory[16+i]=active.nonce>>(8*i);
  }
  peer_pass();
 } else if(!strcmp(s,"uid_handoff")) {
  uart_good[1]=3; start("uart.j14.tx"); char j[300];
  snprintf(j,sizeof(j),"{\"id\":%u,\"role\":\"dut\",\"protocol\":3,\"profile\":\"v2\",\"uid\":\"OTHER\"}",discovery_id); inject(j,2,discovery_port);
 } else if(!strcmp(s,"wrong_uid")) {
  start("pwm.1"); inject("{\"uid\":\"OTHER\",\"event\":\"peer_result\"}");
 } else if(!strcmp(s,"watchdog")) {
  start("rcin.ppm"); ack(); fake_ms+=751; hal.scheduler->timer();
  if(fake_ppm_running || !hal.gpio->pins[70] || !hal.gpio->pins[71] || hal.gpio->pins[80]) return 5;
 } else if(!strcmp(s,"watchdog_late_ping")) {
  start("rcin.ppm"); ack(); fake_ms+=751; hal.scheduler->timer();
  uint8_t packet[100]; auto n=bench::encode(packet,1,10,fake_ms,"{\"id\":123,\"op\":\"ping\"}");
  for(size_t i=0;i<n;i++) usb->rx.push_back(packet[i]); loop();
 } else if(!strcmp(s,"manual_kept") || !strcmp(s,"manual_reboot") || !strcmp(s,"manual_wrong_test") || !strcmp(s,"manual_late")) {
  start("osd.video"); char j[400]; snprintf(j,sizeof(j),"{\"uid\":\"DUT1\",\"event\":\"peer_result\",\"id\":%u,\"test\":\"osd.video\",\"state\":\"needs_action\",\"code\":9002}",active.nonce);
  ports[5]->tx.clear(); inject(j);
  if(!manual_pending || !ports[5]->tx.empty()) return 6;
  if(!strcmp(s,"manual_reboot")) {
   usb->tx.clear(); inject("{\"uid\":\"DUT1\",\"id\":42,\"ok\":true}",2,5,1);
   fwrite(usb->tx.data(),1,usb->tx.size(),stdout); return 0;
  }
  bench::Command c; c.id=40; strcpy(c.op,"manual"); strcpy(c.test,!strcmp(s,"manual_wrong_test")?"heater.current":"osd.video"); strcpy(c.answer,"pass");
  if(!strcmp(s,"manual_late")) { manual_pending=false; active.phase=Phase::Ready; strcpy(active.test,"uart.j7.rx"); }
  command(c);
  if(!strcmp(s,"manual_wrong_test") || !strcmp(s,"manual_late")) {
   if(!ports[5]->tx.empty() || (!strcmp(s,"manual_wrong_test") && !manual_pending) || (!strcmp(s,"manual_late") && active.phase!=Phase::Ready)) return 8;
   fwrite(usb->tx.data(),1,usb->tx.size(),stdout); return 0;
  }
  if(manual_pending || ports[5]->tx.empty()) return 7;
 } else return 3;
 fwrite(usb->tx.data(),1,usb->tx.size(),stdout);
}
