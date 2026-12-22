#pragma once
#include <AP_HAL/AP_HAL.h>
#include <array>
#include <algorithm>
namespace AP_HAL {
struct Semaphore { bool available=true; bool take(unsigned) { return available; } void give() {} };
struct Device { enum {SPEED_LOW=0}; };
class SPIDevice : public Device {
public:
 std::array<uint8_t,128> regs{};
 std::array<uint8_t,65536> memory{};
 Semaphore semaphore;
 bool fail=false,osd=false;
 bool model88=false,model70=false,auto_drdy=false,selftest_bad=false,stuck_flush=false;
 uint8_t bank=0;
 uint16_t indirect_w=0;
 uint16_t indirect=0;
 unsigned writes=0,reads=0;
 SPIDevice() { reset(); }
 void reset() { regs.fill(0); regs[0x72]=0xe9; regs[0x7f]=1; regs[0x19]=0x80; }
 void set_read_flag(uint8_t) {}
 void set_speed(int) {}
 Semaphore *get_semaphore() { return &semaphore; }
 bool read_registers(uint8_t reg,uint8_t *out,uint32_t n) {
  reads++; if(fail) return false;
  if(model70 && reads%100==0) fake_ms++;
  if(model88 && reg==0x2d && auto_drdy) regs[0x2d]=8;
  if(model88 && reg==0x1d && auto_drdy) {
   for(unsigned i=0;i<7;i++) {
    const int16_t value=i==0?0:((i<=3 && regs[0x70]==0x78)?1311:(i>3 && regs[0x70]==7)?2621:0);
    regs[0x1d+2*i]=uint16_t(value)>>8; regs[0x1e + 2*i]=value;
   }
  }
  for(uint32_t i=0;i<n;i++) out[i]=(reg==0x7e)?memory[indirect++]:model88 && bank?memory[128*bank+((reg+i)&127)]:regs[(reg+i)&127];
  if(reg==0x19) regs[0x19]=0;
  if(model88 && reg==0x1d) regs[0x2d]=0;
  if(model70 && reg==9) regs[0x39]=0;
  if(model70 && reg==0x3a) regs[0x3a]=0;
  return true;
 }
 bool transfer(const uint8_t *p,uint32_t n,uint8_t *,uint32_t) {
  writes++; if(fail || !n) return false;
  for(uint32_t i=1;i<n;i++) {
   const uint8_t r=(p[0]==0x7e)?0x7e:uint8_t(p[0]+i-1);
   if(model88 && r==0x76) bank=p[i]&7;
   else if(model88 && bank) memory[128*bank+(r&127)]=p[i];
   else if(model70 && r==2 && (p[i]&0x10)) { regs.fill(0); regs[0]=8; regs[0x75]=0x67; regs[0x3a]=0x10; }
   else if(model70 && r==2) regs[r]=stuck_flush?p[i]:0;
   else if(model70 && r==0x25) regs[r]=p[i]&~3;
   else if(model70 && r==0x79) indirect_w=(indirect_w&255)|(uint16_t(p[i])<<8);
   else if(model70 && r==0x7a) indirect_w=(indirect_w&0xff00)|p[i];
   else if(model70 && r==0x7b) {
    memory[indirect_w]=p[i];
    if(indirect_w==0x14 && (p[i]&0xc0)) { regs[0x3a]|=0x80; memory[0x63]=selftest_bad?0:0x2e; memory[0x64]=selftest_bad?0:0x2e; }
    indirect_w++;
   }
   else if(r==0x7c) indirect=(indirect&255)|(uint16_t(p[i])<<8);
   else if(r==0x7d) indirect=(indirect&0xff00)|p[i];
   else if(r==0x7e) memory[indirect++]=p[i];
   else if(r==0x7f && (p[i]&2)) reset();
   else regs[r&127]=p[i];
  }
  return true;
 }
 bool write_register(uint8_t reg,uint8_t value) { const uint8_t b[]={reg,value}; return transfer(b,2,nullptr,0); }
 bool transfer_fullduplex(const uint8_t *p,uint8_t *rx,uint32_t n) {
  reads++; if(fail || n!=2) return false;
  rx[0]=0; rx[1]=regs[p[0]&127]; return true;
 }
};
class SPIDeviceManager {
public:
 SPIDevice imu,osd,imu88,imu70;
 SPIDevice *get_device_ptr(const char *name) { return !strcmp(name,"imu_main")?&imu:!strcmp(name,"osd")?&osd:!strcmp(name,"icm42688_1")?&imu88:!strcmp(name,"imu_isolated")?&imu70:nullptr; }
};
class AnalogSource { public: float value=0; float voltage_latest() { return value; } float read_latest() { return value; } };
class AnalogIn { public: AnalogSource channels[16]; AnalogSource *channel(uint8_t p) { return &channels[p]; } };
class RCOutput {
public:
 uint16_t widths[14]{}; bool enabled[14]{},safe=true;
 void init() {} void force_safety_on() { safe=true; } void force_safety_off() { safe=false; }
 void write(uint8_t c,uint16_t v) { widths[c]=v; } void disable_ch(uint8_t c) { enabled[c]=false; }
 void enable_ch(uint8_t c) { enabled[c]=true; } void set_freq(uint32_t,uint16_t) {}
};
class RCInput { public: void init() {} bool new_input() { return false; } uint8_t num_channels() { return 0; } uint16_t read(uint8_t) { return 0; } };
}
