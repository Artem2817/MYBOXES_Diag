#pragma once
#include <stdint.h>
#include <stddef.h>
#include <deque>
#include <vector>
#include <functional>
#include <string.h>
inline uint32_t fake_ms = 1000;
namespace AP_HAL {
inline uint32_t millis() { return fake_ms; }
inline uint32_t micros() { return fake_ms * 1000U; }
inline uint64_t micros64() { return uint64_t(fake_ms)*1000; }
class UARTDriver {
public:
 enum flow_control { FLOW_CONTROL_DISABLE };
 std::deque<uint8_t> rx; std::vector<uint8_t> tx;
 bool model_tx_buffer=false;
 size_t configured_tx=65536, tx_limit=65536;
 void begin(uint32_t, uint16_t, uint16_t capacity) { configured_tx=capacity<1024 ? 1024 : capacity; }
 void set_flow_control(flow_control) {}
 void discard_input() { rx.clear(); }
 size_t available() { return rx.size(); }
 int16_t read() { if(rx.empty()) return -1; auto b=rx.front(); rx.pop_front(); return b; }
 size_t txspace() {
  const size_t capacity=model_tx_buffer && configured_tx<tx_limit ? configured_tx : tx_limit;
  return tx.size()<capacity ? capacity-tx.size() : 0;
 }
 bool tx_pending() { return model_tx_buffer && !tx.empty(); }
 size_t write(const uint8_t *p, size_t n) { const size_t available=txspace(); if(n>available) n=available; tx.insert(tx.end(),p,p+n); return n; }
};
struct GPIO {
 bool pins[128]{}; enum {INTERRUPT_BOTH=3};
 void write(uint8_t p, bool v) { pins[p]=v; } bool read(uint8_t p) { return pins[p]; } void pinMode(uint8_t,uint8_t) {}
 template<class F> bool attach_interrupt(uint8_t,F,int) { return true; }
 void detach_interrupt(uint8_t) {}
};
struct Util { void set_soft_armed(bool) {} bool get_system_id_unformatted(uint8_t *p,uint8_t &n) { memset(p,1,n); return true; } };
struct Scheduler {
 std::function<void()> timer;
 void register_timer_process(std::function<void()> f) { timer=f; }
 void delay_microseconds(unsigned) {}
 void delay(uint32_t ms) { fake_ms+=ms; }
 enum {PRIORITY_IO=1};
 bool thread_create(std::function<void()>,const char *,unsigned,int,int) { return false; }
};
class SPIDeviceManager; class I2CDeviceManager; class AnalogIn; class RCOutput; class RCInput;
struct HAL {
 mutable UARTDriver uarts[6]; GPIO *gpio; Util *util; Scheduler *scheduler;
 SPIDeviceManager *spi=nullptr; I2CDeviceManager *i2c_mgr=nullptr;
 AnalogIn *analogin=nullptr; RCOutput *rcout=nullptr; RCInput *rcin=nullptr;
 UARTDriver *serial(unsigned i) const { return &uarts[i]; }
};
inline GPIO gpio; inline Util util; inline Scheduler scheduler;
inline HAL instance{{},&gpio,&util,&scheduler};
inline const HAL &get_HAL() { return instance; }
struct CANFrame {
 uint32_t id=0; uint8_t dlc=0, data[8]{};
 CANFrame() = default;
 CANFrame(uint32_t i,const uint8_t *p,uint8_t n):id(i),dlc(n) { memcpy(data,p,n); }
};
struct CANIface { using CanIOFlags=uint16_t; enum {Loopback=1,AbortOnError=2}; };
}
#define FUNCTOR_BIND(obj, method, type) [=]() { (obj->*method)(); }
#define FUNCTOR_BIND_MEMBER(method, type, ...) [this](uint8_t p,bool h,uint32_t t) { (this->*method)(p,h,t); }
#define AP_HAL_MAIN()
#define HAL_GPIO_OUTPUT 1
#define HAL_GPIO_INPUT 0
