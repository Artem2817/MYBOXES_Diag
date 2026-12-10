#pragma once
#include <AP_HAL/AP_HAL.h>
namespace ChibiOS {
class CANIface {
public:
 std::deque<AP_HAL::CANFrame> rx;
 std::deque<uint16_t> rx_flags;
 std::vector<AP_HAL::CANFrame> sent;
 bool auto_confirm=false,error_on_send=false;
 uint32_t errors=0; bool busoff=false;
 explicit CANIface(unsigned) {}
 bool init(unsigned) { return true; }
 bool is_initialized() { return true; }
 bool is_busoff() { return busoff; }
 uint32_t getErrorCount() { return errors; }
 void clear_rx() { rx.clear(); rx_flags.clear(); }
 bool select(bool &,bool &,const AP_HAL::CANFrame *,uint64_t) { return true; }
 int16_t send(const AP_HAL::CANFrame &v,uint64_t,uint16_t flags) {
  sent.push_back(v); if(error_on_send) errors++;
  if(auto_confirm && (flags&AP_HAL::CANIface::Loopback)) {
   while(rx_flags.size()<rx.size()) rx_flags.push_back(0);
   rx.push_back(v); rx_flags.push_back(AP_HAL::CANIface::Loopback);
  }
  return 1;
 }
 int16_t receive(AP_HAL::CANFrame &v,uint64_t &,uint16_t &flags) {
  if(rx.empty()) return 0;
  while(rx_flags.size()<rx.size()) rx_flags.push_back(0);
  v=rx.front(); rx.pop_front(); flags=rx_flags.front(); rx_flags.pop_front(); return 1;
 }
};
}
