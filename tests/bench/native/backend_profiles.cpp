// Actual production backends and both pinned SDKs, with register-level models.
#include "dut_hardware.cpp"
#include "variants.h"
#include <stdio.h>
const AP_HAL::HAL &hal=AP_HAL::get_HAL();
extern const DutDescriptor app_descriptor={};
AP_HAL::SPIDeviceManager spi_manager;
AP_HAL::I2CDeviceManager i2c_manager;
AP_HAL::AnalogIn adc_driver;
AP_HAL::RCOutput output_driver;
AP_HAL::RCInput input_driver;
#define CHECK(c) do { if(!(c)) { fprintf(stderr,"failed line %d: %s\n",__LINE__,#c); return __LINE__; } } while(0)
void put16(uint8_t *p,int16_t v) { p[0]=uint16_t(v)>>8; p[1]=v; }
void spa_coeff(AP_HAL::I2CDevice &d,uint32_t pressure) {
 d.regs[0x0d]=0x11; d.regs[8]=0xc0; uint8_t *b=d.regs+0x10;
 b[0]=3; b[1]=0x20; b[2]=0;
 b[3]=pressure>>12; b[4]=pressure>>4; b[5]=pressure<<4;
}
int main(int argc,char **argv) {
 if(argc!=2) return 1;
 AP_HAL::instance.spi=&spi_manager; AP_HAL::instance.i2c_mgr=&i2c_manager;
 AP_HAL::instance.analogin=&adc_driver; AP_HAL::instance.rcout=&output_driver; AP_HAL::instance.rcin=&input_driver;
 const char *scenario=argv[1]; DutSample sample;
 if(!strncmp(scenario,"imu88",5)) {
  auto &d=spi_manager.imu88; d.model88=true; d.regs[0x75]=0x47;
  CHECK(variants::imu88_begin()); CHECK(variants::imu88_check(sample)); fake_ms+=100;
  if(!strcmp(scenario,"imu88_raw")) {
   int16_t values[]={1325,2048,-2048,0,1638,0,-1638};
   for(unsigned i=0;i<7;i++) put16(d.regs.data()+0x1d+2*i,values[i]);
   d.regs[0x2d]=8; variants::imu88_poll(sample);
   CHECK(sample.count==1 && fabsf(sample.accel[0]-9.80665f)<0.001f && fabsf(sample.gyro[0]-99.9756f)<0.01f && fabsf(sample.temperature-35.0015f)<0.01f);
   fake_ms+=5; variants::imu88_poll(sample); CHECK(sample.count==1);
   d.fail=true; fake_ms+=5; variants::imu88_poll(sample); CHECK(sample.count==1 && sample.errors);
  } else if(!strcmp(scenario,"imu88_reset")) {
   d.regs[0x2d]=0xff; variants::imu88_poll(sample); CHECK(!sample.configured && !sample.count && sample.errors);
  } else {
   d.auto_drdy=strcmp(scenario,"imu88_selftest_no_drdy")!=0;
   const uint8_t trim=!strcmp(scenario,"imu88_selftest_bad_trim")?0:1;
   for(unsigned i=0;i<3;i++) { d.memory[128+0x5f+i]=trim; d.memory[256+0x3b+i]=trim; }
   uint32_t evidence=0; const auto code=variants::imu88_selftest(evidence);
   CHECK(code==(!d.auto_drdy?3004:!trim?3005:0));
   CHECK(d.bank==0 && d.regs[0x70]==0 && d.regs[0x4f]==7 && d.regs[0x50]==7);
   CHECK(variants::imu88_check(sample)); if(trim && d.auto_drdy) CHECK(evidence==0); else CHECK(evidence!=0);
  }
 } else if(!strncmp(scenario,"ms5611",6)) {
  auto &d=i2c_manager.onboard77; d.ms5611=true;
  const uint16_t prom_values[]={0,40127,36924,23317,23282,33464,28312,0}; memcpy(d.prom,prom_values,sizeof(prom_values));
  // CRC nibble from the datasheet coefficient vector.
  for(unsigned crc=0;crc<16;crc++) { d.prom[7]=crc; if(variants::ms_begin()) break; }
  CHECK(variants::ms_check(sample));
  if(!strcmp(scenario,"ms5611_crc")) { d.prom[2]^=1; CHECK(!variants::ms_check(sample)); }
  else {
   fake_ms+=10; variants::ms_poll(sample); CHECK(sample.count==0);
   fake_ms+=10; variants::ms_poll(sample);
   CHECK(sample.count==1 && fabsf(sample.temperature-20.07985f)<0.01f && fabsf(sample.pressure-100009.07f)<0.1f);
   const auto stamp=sample.last_ms;
   d.d1=0xffffff; fake_ms+=10; variants::ms_poll(sample);
   CHECK(sample.count==1 && sample.last_ms==stamp && sample.errors);
  }
 } else if(!strncmp(scenario,"imu70",5)) {
  auto &d=spi_manager.imu70; d.model70=true; d.regs[0]=8; d.regs[0x75]=0x67;
  CHECK(variants::imu70_begin()); CHECK(variants::imu70_check(sample)); fake_ms+=100;
  if(!strcmp(scenario,"imu70_raw")) {
   const int16_t v[]={1280,2048,-2048,0,1638,0,-1638};
   // The SDK reset default is little endian in this model; honour its actual configured flag.
   for(unsigned i=0;i<7;i++) { if(d.regs[0x35]&0x10) put16(d.regs.data()+9+2*i,v[i]); else { d.regs[9+2*i]=v[i]; d.regs[10+2*i]=uint16_t(v[i])>>8; } }
   d.regs[0x39]=1; variants::imu70_poll(sample);
   CHECK(sample.count==1 && fabsf(sample.temperature-35)<0.01f && fabsf(sample.accel[0]-9.80665f)<0.001f && fabsf(sample.gyro[0]-99.9756f)<0.01f);
   fake_ms+=5; variants::imu70_poll(sample); CHECK(sample.count==1);
   d.fail=true; fake_ms+=5; variants::imu70_poll(sample); CHECK(sample.count==1 && sample.errors);
  } else if(!strcmp(scenario,"imu70_drift")) {
   d.regs[0x20]=0; CHECK(!variants::imu70_check(sample));
  } else if(!strcmp(scenario,"imu70_ff")) {
   d.regs[0x39]=255; variants::imu70_poll(sample); CHECK(!sample.configured && sample.errors && !sample.count);
  } else {
   d.selftest_bad=!strcmp(scenario,"imu70_selftest_failed");
   d.stuck_flush=!strcmp(scenario,"imu70_selftest_stuck_flush");
   uint32_t evidence=0; const auto code=variants::imu70_selftest(evidence);
   CHECK(code==(d.stuck_flush?3004:d.selftest_bad?3005:0)); CHECK((evidence!=0)==d.selftest_bad);
   CHECK(variants::imu70_check(sample));
  }
 } else if(!strcmp(scenario,"spa_pair")) {
  auto &a=i2c_manager.devices[0]; auto &b=i2c_manager.onboard77;
  spa_coeff(a,101325); spa_coeff(b,99000);
  baro_ok=configure_baro(); CHECK(baro_ok && variants::spa1_begin());
  DutHardware hw; hw.initialized=true; a.regs[8]|=0x30; b.regs[8]|=0x30; hw.poll();
  CHECK(hw.baro.count==1 && hw.baro_secondary.count==1);
  CHECK(hw.baro.pressure==101325 && hw.baro_secondary.pressure==99000);
  CHECK(hw.baro_check(0) && hw.baro_check(1));
  b.fail=true; a.regs[8]|=0x30; fake_ms+=10; hw.poll();
  CHECK(hw.baro.count==2 && hw.baro_secondary.count==1 && hw.baro_secondary.errors);
 } else if(!strcmp(scenario,"vib_feedback")) {
  DutHardware hw; hw.imu.configured=hw.imu_secondary.configured=true;
  hw.imu.count=hw.imu_secondary.count=1; hw.imu.last_ms=hw.imu_secondary.last_ms=fake_ms;
  hw.imu.temperature=70; hw.imu_secondary.temperature=25;
  CHECK(&hw.heat_sample()==&hw.imu_secondary); CHECK(hw.heater(false,30000)); hw.heartbeat();
  CHECK(hw.heat_target==40);
  fake_ms+=251; hw.imu.last_ms=fake_ms; hw.imu.count++; hw.poll(); hw.guard();
  CHECK(hw.heater_is_off() && hw.heat_fault==3105 && !AP_HAL::gpio.pins[80]);
  hw.imu_secondary.last_ms=fake_ms; hw.imu_secondary.temperature=50; CHECK(!hw.heater(false,30000));
 } else if(!strcmp(scenario,"v1_outputs_i2c")) {
  DutHardware hw; hw.begin(); CHECK(!hw.heater(false,1000));
  CHECK(hw.pwm(14,1500,30000) && output_driver.enabled[13]); hw.stop(); CHECK(!output_driver.enabled[13] && output_driver.safe);
  palWritePad(GPIOB,10,true); palWritePad(GPIOB,11,true);
  auto &d=i2c_manager.devices[1]; d.regs[0]=0xa5; d.regs[1]=3; bench::put32(d.regs+4,33);
  I2cTrace trace;
  CHECK(hw.i2c_exchange(true,33,trace)==0); CHECK(hw.i2c_exchange(false,33,trace)==0);
 } else return 2;
 return 0;
}
