// Exercise the production hardware backend and the pinned TDK SDK.
#include "dut_hardware.cpp"
#include <stdio.h>
const AP_HAL::HAL &hal=AP_HAL::get_HAL();
extern const DutDescriptor app_descriptor={};
AP_HAL::SPIDeviceManager spi_manager;
AP_HAL::I2CDeviceManager i2c_manager;
AP_HAL::AnalogIn adc_driver;
AP_HAL::RCOutput output_driver;
AP_HAL::RCInput input_driver;
void put24(uint8_t *p,int32_t n) { p[0]=n>>16; p[1]=n>>8; p[2]=n; }
void put16le(uint8_t *p,int16_t n) { p[0]=n; p[1]=uint16_t(n)>>8; }
void coefficients() {
 auto &d=i2c_manager.devices[0]; d.regs[0x0d]=0x11; d.regs[8]=0xc0;
 uint8_t *b=d.regs+0x10;
 const uint32_t c0=50,c1=4,c00=101325,c10=1000;
 b[0]=c0>>4; b[1]=(c0<<4)|(c1>>8); b[2]=c1;
 b[3]=c00>>12; b[4]=c00>>4; b[5]=(c00<<4)|(c10>>16); b[6]=c10>>8; b[7]=c10;
 const int16_t rest[]={10,1,12,2,-2};
 for(unsigned i=0;i<5;i++) { b[8+2*i]=uint16_t(rest[i])>>8; b[9+2*i]=rest[i]; }
 b[18]=0; b[19]=0x30; b[20]=1; // c31=3, c40=1
}
int main(int argc,char **argv) {
 if(argc!=2) return 1;
 AP_HAL::instance.spi=&spi_manager; AP_HAL::instance.i2c_mgr=&i2c_manager;
 AP_HAL::instance.analogin=&adc_driver; AP_HAL::instance.rcout=&output_driver; AP_HAL::instance.rcin=&input_driver;
 coefficients(); DutHardware hw;
 const char *s=argv[1];
 if(!strcmp(s,"config_drift")) {
  imu_ok=configure_imu(true); baro_ok=configure_baro(); ready=true; hw.poll();
  spi_manager.imu.regs[0x1b]=0;
  i2c_manager.devices[0].regs[6]=0;
  fake_ms+=1001; hw.poll();
  if(hw.imu.configured || hw.baro.configured || !hw.imu.errors || !hw.baro.errors) return 26;
 } else if(!strcmp(s,"osd_refresh_failure")) {
  hw.begin(); hw.heartbeat(); if(!hw.osd_pattern(33)) return 27;
  spi_manager.osd.fail=true; fake_ms+=500; hw.poll();
  if(hw.osd_fault!=3201 || osd_active) return 28;
 } else if(!strcmp(s,"imu_stuck_high") || !strcmp(s,"imu_io_counter") || !strcmp(s,"imu_semaphore")) {
  imu_ok=configure_imu(true); ready=true; hw.poll(); const auto count=hw.imu.count,errors=hw.imu.errors;
  if(!strcmp(s,"imu_stuck_high")) spi_manager.imu.regs.fill(0xff);
  else if(!strcmp(s,"imu_semaphore")) spi_manager.imu.semaphore.available=false;
  else spi_manager.imu.fail=true;
  fake_ms+=2; hw.poll();
  if(hw.imu.count!=count || hw.imu.errors<=errors) return 22;
 } else if(!strcmp(s,"sensors")) {
  imu_ok=configure_imu(true); baro_ok=configure_baro(); ready=true;
  if(!imu_ok || !baro_ok) return 2;
  auto &d=spi_manager.imu;
  int16_t data[]={2048,0,0,0,1638,0,0};
  for(unsigned i=0;i<7;i++) put16le(d.regs.data()+2*i,data[i]);
  d.regs[0x19]=4;
  auto &b=i2c_manager.devices[0]; put24(b.regs,3932160); put24(b.regs+3,-1966080); b.regs[8]|=0x30;
  hw.poll();
  if(hw.imu.count!=1 || fabsf(hw.imu.accel[0]-9.80665f)>0.001f || fabsf(hw.imu.gyro[1]-99.9756f)>0.01f || fabsf(hw.imu.temperature-25)>0.01f) return 3;
  if(hw.baro.count!=1 || fabsf(hw.baro.temperature-24)>0.01f || fabsf(hw.baro.pressure-101824.96875f)>0.02f) return 4;
  fake_ms+=10; hw.poll(); if(hw.imu.count!=1 || hw.baro.count!=1) return 5;
  if(!hw.imu_check() || !hw.baro_check()) return 6;
  d.regs[0x1b]=0; if(hw.imu_check()) return 7;
 } else if(!strcmp(s,"sd_ok") || !strcmp(s,"sd_corrupt") || !strcmp(s,"sd_existing") || !strcmp(s,"sd_write_failure") || !strcmp(s,"sd_sync_failure") || !strcmp(s,"sd_read_close_failure")) {
  auto &fs=AP::FS(); fs.files["/user.bin"]={1,2,3};
  if(!strcmp(s,"sd_corrupt")) fs.corrupt_read=true;
  if(!strcmp(s,"sd_existing")) fs.files["/MYBOX-BENCH-00000021.bin"]={4,5};
  if(!strcmp(s,"sd_write_failure")) fs.fail_write_at=3;
  if(!strcmp(s,"sd_sync_failure")) fs.fail_sync=true;
  if(!strcmp(s,"sd_read_close_failure")) fs.fail_close_at=1;
  uint32_t n=0; const auto code=sd_job(33,n);
  const uint16_t expected=!strcmp(s,"sd_corrupt")?3304:(!strcmp(s,"sd_sync_failure") || !strcmp(s,"sd_read_close_failure"))?3305:(!strcmp(s,"sd_existing") || !strcmp(s,"sd_write_failure"))?3303:0;
  if(code!=expected || fs.files["/user.bin"]!=std::vector<uint8_t>({1,2,3})) return 8;
  if(!strcmp(s,"sd_existing")) { if(fs.files["/MYBOX-BENCH-00000021.bin"]!=std::vector<uint8_t>({4,5})) return 9; }
  else if(fs.files.count("/MYBOX-BENCH-00000021.bin")) return 10;
  if(code==0 && n!=32768) return 11;
 } else if(!strcmp(s,"can_confirmed") || !strcmp(s,"can_unconfirmed") || !strcmp(s,"can_error")) {
  if(!hw.can_prepare(1,500000)) return 23;
  can[0]->auto_confirm=strcmp(s,"can_unconfirmed")!=0;
  can[0]->error_on_send=!strcmp(s,"can_error");
  uint8_t payload[8]; bench::put32(payload,33); bench::put32(payload+4,33^0xa55a3cc3U);
  for(unsigned i=0;i<3;i++) can[0]->rx.emplace_back(0x6a0,payload,8);
  const auto code=hw.can_echo(1,33);
  if(code!=(!strcmp(s,"can_error")?2105:0)) return 24;
  uint32_t received=0,confirmed=0;
  const bool verified=hw.can_evidence(1,received,confirmed);
  if(verified!=(!strcmp(s,"can_confirmed"))) return 25;
 } else if(!strcmp(s,"i2c")) {
  palWritePad(GPIOB,10,true); palWritePad(GPIOB,11,true);
  auto &d=i2c_manager.devices[1]; d.regs[0]=0xa5; d.regs[1]=3; bench::put32(d.regs+4,33);
  I2cTrace trace;
  if(hw.i2c_exchange(false,33,trace)!=0 || strcmp(trace.stage,"check_readback")) return 12;
  if(hw.i2c_exchange(false,35,trace)!=2203 || strcmp(trace.stage,"check_header")) return 13;
  d.fail=true; if(hw.i2c_exchange(false,33,trace)!=2201 || strcmp(trace.stage,"read_header")) return 14;
  trace=I2cTrace{};
  palWritePad(GPIOB,10,false); if(hw.i2c_exchange(false,33,trace)!=2202 || trace.scl || !trace.sda) return 15;
 } else if(!strcmp(s,"guard_no_spi")) {
  hw.begin(); hw.heartbeat(); if(!hw.osd_pattern(33)) return 16;
  const auto writes=spi_manager.osd.writes;
  fake_ms+=751; hw.guard();
  if(!hw.take_guard_trip() || !output_driver.safe || AP_HAL::gpio.pins[80]) return 17;
  if(spi_manager.osd.writes!=writes) return 18;
 } else return 19;
 return 0;
}
