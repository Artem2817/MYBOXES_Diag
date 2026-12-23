// Production DUT command/state code, simulated peripheral backend.
#include "MyboxBenchDut.cpp"
#include "serve.h"
#ifdef _WIN32
#include <io.h>
#include <fcntl.h>
#endif
bool fake_job=false,fake_job_done=false,fake_button=false,fake_trip=false;
uint16_t fake_code=0;
uint32_t fake_evidence=0;
bool fake_can_ready=false;
uint16_t fake_can_error=0;
bool DutHardware::begin() { initialized=true; imu.present=imu.configured=baro.present=baro.configured=true; imu.id=0xe9; baro.id=0x11; imu.temperature=baro.temperature=25; baro.pressure=101325; imu_secondary=imu; baro_secondary=baro; return true; }
void DutHardware::poll() { if constexpr(profile::VIB) { imu_secondary.count++; baro_secondary.count++; imu_secondary.last_ms=baro_secondary.last_ms=fake_ms; } imu.count++; baro.count++; adc_count++; imu.last_ms=baro.last_ms=adc_ms=fake_ms; }
void DutHardware::guard() {}
void DutHardware::heartbeat() { lease=fake_ms; }
bool DutHardware::take_guard_trip() { bool v=fake_trip; fake_trip=false; return v; }
void DutHardware::stop() { controlled_heat=false; armed=heating=false; heat_output=0; }
bool DutHardware::pwm(uint8_t,uint16_t,uint32_t) { armed=true; return true; }
void DutHardware::indicator(uint8_t,uint32_t) { armed=true; }
bool DutHardware::safety_pressed() { return fake_button; }
bool DutHardware::heater(bool,uint32_t,bool target_control) { controlled_heat=target_control; heating=armed=true; return true; }
DutSample &DutHardware::heat_sample() { return imu_at(profile::HEAT_IMU); }
bool DutHardware::heater_is_off() { return !heating; }
bool DutHardware::imu_check(uint8_t index) { return imu_at(index).configured; }
bool DutHardware::baro_check(uint8_t index) { return baro_at(index).configured; }
bool DutHardware::start_selftest(uint8_t) { fake_job=true; return true; }
bool DutHardware::start_sd(uint32_t) { fake_job=true; return true; }
bool DutHardware::job_result(uint16_t &code,uint32_t &evidence) { if(!fake_job_done) return false; code=fake_code; evidence=fake_evidence; fake_job=fake_job_done=false; return true; }
bool DutHardware::job_busy() { return fake_job; }
void DutHardware::cancel_job() { fake_job_done=false; }
uint16_t DutHardware::i2c_exchange(bool,uint32_t,I2cTrace &trace) { trace.scl=trace.sda=true; return 0; }
bool DutHardware::can_prepare(uint8_t channel,uint32_t) { bench_can::arm(channel-1); bench_can::ready(channel-1,false); return true; }
uint16_t DutHardware::can_echo(uint8_t,uint32_t) { return fake_can_error; }
bool DutHardware::can_evidence(uint8_t,uint32_t &received,uint32_t &confirmed) { received=confirmed=3; return fake_can_ready; }
bool DutHardware::osd_register() { return true; }
bool DutHardware::osd_pattern(uint32_t) { armed=true; return true; }
bool DutHardware::flash_check(uint32_t &n) { n=300000; return true; }
bool DutHardware::ram_check() { return true; }
void call(const char *j,uint8_t port=5) { bench::Command c; if(!c.parse(j)) exit(10); command(port,c); }
int main(int argc,char **argv) {
#ifdef _WIN32
 _setmode(_fileno(stdout),_O_BINARY);
#endif
 if(argc!=2) return 2; setup();
 const char *scenario=argv[1];
 if(!strcmp(scenario,"serve") || !strcmp(scenario,"serve_bounded")) {
  if(!strcmp(scenario,"serve_bounded"))
   for(auto &uart:AP_HAL::instance.uarts) uart.model_tx_buffer=true;
  return native_serve();
 }
 call("{\"id\":1,\"op\":\"info\"}");
 ports[5]->tx.clear();
 if(!strcmp(scenario,"heat_control_bound")) {
  fake_ms=1000; hw.poll();
  call("{\"id\":33,\"op\":\"run\",\"test\":\"heater.control\",\"profile\":\"v2\",\"nonce\":33,\"target_centi\":4000}");
  if(work.mode!=Mode::HeatControl || hw.heat_target!=40) return 50;
  const auto original_deadline=work.deadline;
  fake_ms+=2000; hw.poll();
  hw.heat_sample().temperature=44;
  call("{\"id\":34,\"op\":\"heater_target\",\"profile\":\"v2\",\"nonce\":33,\"target_centi\":4500}");
  if(work.deadline!=original_deadline || hw.heat_target!=45) return 51;
  call("{\"id\":35,\"op\":\"heater_target\",\"profile\":\"v2\",\"nonce\":32,\"target_centi\":4100}");
  if(hw.heat_target!=45) return 52;
  fake_ms=original_deadline; hw.poll(); advance();
  if(work.mode!=Mode::Idle || hw.heater_active()) return 53;
 } else if(!strcmp(scenario,"buffered_stop")) {
  uint8_t inside[1000],outer[1100];
  const auto a=bench::encode(inside,1,1,fake_ms,"{\"id\":33,\"op\":\"run\",\"test\":\"osd.video\",\"profile\":\"v2\",\"nonce\":33}");
  const auto b=bench::encode(inside+a,1,2,fake_ms,"{\"id\":44,\"op\":\"stop\"}");
  memcpy(outer,"MBX3",4); outer[4]=3; outer[5]=1; outer[6]=(a+b)&255; outer[7]=(a+b)>>8;
  memset(outer+8,0,8); memcpy(outer+16,inside,a+b); memset(outer+16+a+b,0,4);
  for(size_t i=0;i<a+b+20;i++) ports[5]->rx.push_back(outer[i]); loop();
  if(work.mode!=Mode::Idle) return 21;
 } else if(!strcmp(scenario,"stop_worker_busy")) {
  call("{\"id\":33,\"op\":\"run\",\"test\":\"sd.rw\",\"profile\":\"v2\",\"nonce\":33}");
  ports[5]->tx.clear();
  streamed=fake_ms;
  call("{\"id\":44,\"op\":\"stop\"}");
  loop();
  if(work.mode!=Mode::Idle || !ports[5]->tx.empty() || !stop_ack_id) return 26;
  fake_job=false;
  loop();
  if(stop_ack_id || ports[5]->tx.empty()) return 27;
 } else if(!strcmp(scenario,"uart_rx_good") || !strcmp(scenario,"uart_rx_noise") || !strcmp(scenario,"uart_rx_extra")) {
  call("{\"id\":33,\"op\":\"uart_receive\",\"test\":\"uart.j13.tx\",\"port\":1,\"nonce\":33}");
  if(!strcmp(scenario,"uart_rx_noise")) ports[1]->rx.push_back(0xff);
  for(auto b:work.pattern) ports[1]->rx.push_back(b);
  if(!strcmp(scenario,"uart_rx_extra")) ports[1]->rx.push_back(0xff);
  advance(); fake_ms+=20; advance();
 } else if(!strcmp(scenario,"uart_tx_timing")) {
  call("{\"id\":33,\"op\":\"uart_send\",\"test\":\"uart.j13.rx\",\"port\":1,\"nonce\":33}");
  fake_ms+=80; advance(); if(!ports[1]->tx.empty()) return 3;
  call("{\"id\":33,\"op\":\"trigger\",\"nonce\":33}");
  advance(); fake_ms+=29; advance(); if(!ports[1]->tx.empty()) return 3;
  fake_ms++; advance(); if(ports[1]->tx.size()!=64) return 4;
 } else if(!strcmp(scenario,"bad_profile")) call("{\"id\":33,\"op\":\"run\",\"test\":\"imu.0.identity\",\"profile\":\"v1\",\"nonce\":33}");
 else if(!strcmp(scenario,"manual")) {
  call("{\"id\":33,\"op\":\"run\",\"test\":\"osd.video\",\"profile\":\"v2\",\"nonce\":33}");
  if(work.mode!=Mode::Manual || !work.announced) return 5;
 } else if(!strcmp(scenario,"safety")) {
  call("{\"id\":33,\"op\":\"run\",\"test\":\"safety.button\",\"profile\":\"v2\",\"nonce\":33}");
  advance(); fake_ms+=50; advance(); if(work.mode!=Mode::Safety) return 6;
  fake_button=true; advance(); fake_ms+=50; advance();
  fake_button=false; advance(); fake_ms+=50; advance();
 } else if(!strcmp(scenario,"can_proof") || !strcmp(scenario,"can_error")) {
  call("{\"id\":33,\"op\":\"prepare_can\",\"channel\":1,\"baud\":500000,\"nonce\":33}");
  if(!strcmp(scenario,"can_error")) { fake_can_error=2105; advance(); }
  else {
   ports[5]->tx.clear(); advance(); if(!ports[5]->tx.empty()) return 22;
   fake_can_ready=true; advance(); fake_ms+=99; advance(); if(!ports[5]->tx.empty()) return 23;
   fake_ms++; advance();
  }
 } else if(!strcmp(scenario,"sd_short_success") || !strcmp(scenario,"selftest_bad_bits")) {
  call(!strcmp(scenario,"sd_short_success")?"{\"id\":33,\"op\":\"run\",\"test\":\"sd.rw\",\"profile\":\"v2\",\"nonce\":33}":"{\"id\":33,\"op\":\"run\",\"test\":\"imu.0.selftest\",\"profile\":\"v2\",\"nonce\":33}");
  fake_evidence=!strcmp(scenario,"sd_short_success")?1024:1; fake_job_done=true; advance();
 } else if(!strcmp(scenario,"osd_late_fault")) {
  call("{\"id\":33,\"op\":\"run\",\"test\":\"osd.video\",\"profile\":\"v2\",\"nonce\":33}");
  ports[5]->tx.clear(); hw.osd_fault=3201; advance();
 } else if(!strcmp(scenario,"sd_error")) {
  call("{\"id\":33,\"op\":\"run\",\"test\":\"sd.rw\",\"profile\":\"v2\",\"nonce\":33}");
  fake_code=3304; fake_job_done=true; advance();
 } else if(!strcmp(scenario,"rcin_good") || !strcmp(scenario,"rcin_loss")) {
  const bool loss=!strcmp(scenario,"rcin_loss");
  call(loss?"{\"id\":33,\"op\":\"prepare_rcin\",\"test\":\"rcin.loss\",\"nonce\":33}":"{\"id\":33,\"op\":\"prepare_rcin\",\"test\":\"rcin.ppm\",\"nonce\":33}");
  hw.rc_frames=5; hw.rc_channels=8; hw.rc_last_ms=fake_ms;
  for(unsigned i=0;i<8;i++) hw.rc[i]=bench::ppm_channel(33,i);
  advance(); if(loss) { if(work.mode!=Mode::Rcin) return 7; fake_ms+=650; advance(); }
 } else if(!strcmp(scenario,"guard_latched")) {
  call("{\"id\":33,\"op\":\"run\",\"test\":\"osd.video\",\"profile\":\"v2\",\"nonce\":33}");
  ports[5]->tx.clear(); fake_trip=true;
  uint8_t b[100]; const auto n=bench::encode(b,1,9,fake_ms,"{\"id\":44,\"op\":\"ping\"}");
  for(size_t i=0;i<n;i++) ports[5]->rx.push_back(b[i]); loop();
  if(work.mode!=Mode::Idle) return 8;
 } else return 9;
 fwrite(ports[5]->tx.data(),1,ports[5]->tx.size(),stdout);
}
