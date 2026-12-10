#pragma once
#include "SPIDevice.h"
namespace AP_HAL {
class I2CDevice {
public:
 uint8_t regs[256]{};
 bool fail=false;
 bool ms5611=false;
 uint16_t prom[8]{};
 uint32_t d1=9085466,d2=8569150;
 uint8_t conversion=0x48;
 Semaphore semaphore;
 void set_retries(unsigned) {}
 Semaphore *get_semaphore() { return &semaphore; }
 bool transfer(const uint8_t *tx,uint32_t n,uint8_t *rx,uint32_t count) {
  if(fail || !n) return false;
  if(ms5611) {
   if(count==2 && tx[0]>=0xa0 && tx[0]<=0xae) { const auto v=prom[(tx[0]-0xa0)/2]; rx[0]=v>>8; rx[1]=v; return true; }
   if(count==3 && tx[0]==0) { const auto v=conversion==0x48?d1:d2; rx[0]=v>>16; rx[1]=v>>8; rx[2]=v; return true; }
   if(!count && n==1) { conversion=tx[0]; return true; }
   return false;
  }
  if(count) {
   memcpy(rx,regs+tx[0],count);
   if(tx[0]==0 && count==6) regs[8]&=~0x30;
  } else for(uint32_t i=1;i<n;i++) {
   const auto reg=uint8_t(tx[0]+i-1);
   regs[reg]=reg==8?uint8_t((regs[reg]&0xf0)|(tx[i]&15)):tx[i];
  }
  return true;
 }
};
class I2CDeviceManager {
public: I2CDevice devices[3],onboard77;
 I2CDevice *get_device_ptr(uint8_t bus,uint8_t address,uint32_t,bool,unsigned) { return bus==0 && address==0x77?&onboard77:&devices[bus]; }
};
}
