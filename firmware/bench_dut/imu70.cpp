// SPDX-License-Identifier: GPL-3.0-or-later
// ICM42670P driver and hardware self-test using the separately namespaced TDK SDK.
#include <AP_HAL/AP_HAL.h>
#include <AP_HAL/SPIDevice.h>
#include <math.h>
#include <string.h>
#include "variants.h"
#include "tdk70_prefix.h"
#include "imu/inv_imu_driver.h"
#include "imu/inv_imu_selftest.h"
#include "imu/inv_imu_extfunc.h"
extern const AP_HAL::HAL &hal;
namespace {
AP_HAL::SPIDevice *dev=nullptr;
inv_imu_device_t sensor{};
bool configured=false;
uint8_t who=0;
uint32_t errors=0,ready_at=0,health_at=0;
uint64_t io_deadline=0;
bool expired() { return io_deadline && AP_HAL::micros64()>=io_deadline; }
int read_reg(struct inv_imu_serif *,uint8_t reg,uint8_t *b,uint32_t n) {
    if(expired() || !dev || !dev->get_semaphore()->take(3)) { errors++; return -1; }
    const bool ok=dev->read_registers(reg,b,n); dev->get_semaphore()->give(); if(!ok) errors++; return ok?0:-1;
}
int write_reg(struct inv_imu_serif *,uint8_t reg,const uint8_t *b,uint32_t n) {
    if(expired() || n>256 || !dev || !dev->get_semaphore()->take(3)) { errors++; return -1; }
    uint8_t tx[257]; tx[0]=reg; memcpy(tx+1,b,n);
    const bool ok=dev->transfer(tx,n+1,nullptr,0); dev->get_semaphore()->give(); if(!ok) errors++; return ok?0:-1;
}
int16_t decode(const uint8_t *p) { return sensor.endianness_data==INTF_CONFIG0_DATA_LITTLE_ENDIAN?int16_t(uint16_t(p[1])<<8|p[0]):int16_t(uint16_t(p[0])<<8|p[1]); }
}
extern "C" void inv_imu_sleep_us(uint32_t us) { if(us>=1000) { hal.scheduler->delay(us/1000); us%=1000; } if(us) hal.scheduler->delay_microseconds(us); }
extern "C" uint64_t inv_imu_get_time_us(void) { return AP_HAL::micros64(); }
namespace variants {
bool imu70_begin() {
    // Also bounds SDK loops which otherwise wait indefinitely for a FIFO flush.
    io_deadline=AP_HAL::micros64()+2000000;
    if(!dev) dev=hal.spi->get_device_ptr("imu_isolated");
    configured=false; if(!dev) return false;
    dev->set_read_flag(0x80); dev->set_speed(AP_HAL::Device::SPEED_LOW);
    if(read_reg(nullptr,0x75,&who,1) || who!=0x67) return false;
    struct inv_imu_serif io{}; io.read_reg=read_reg; io.write_reg=write_reg; io.max_read=256; io.max_write=256; io.serif_type=UI_SPI4;
    int status=inv_imu_init(&sensor,&io,nullptr);
    status|=inv_imu_configure_fifo(&sensor,INV_IMU_FIFO_DISABLED);
    status|=inv_imu_set_accel_fsr(&sensor,ACCEL_CONFIG0_FS_SEL_16g);
    status|=inv_imu_set_gyro_fsr(&sensor,GYRO_CONFIG0_FS_SEL_2000dps);
    status|=inv_imu_set_accel_frequency(&sensor,ACCEL_CONFIG0_ODR_200_HZ);
    status|=inv_imu_set_gyro_frequency(&sensor,GYRO_CONFIG0_ODR_200_HZ);
    inv_imu_interrupt_parameter_t irq={}; irq.INV_UI_DRDY=INV_IMU_ENABLE;
    status|=inv_imu_set_config_int1(&sensor,&irq);
    status|=inv_imu_enable_accel_low_noise_mode(&sensor);
    status|=inv_imu_enable_gyro_low_noise_mode(&sensor);
    ready_at=AP_HAL::millis()+100; configured=status==0; io_deadline=0; return configured;
}
bool imu70_check(DutSample &s) {
    // Raw reads deliberately bypass the SDK's register cache.
    uint8_t cfg[3]{};
    configured=read_reg(nullptr,0x75,&who,1)==0 && who==0x67 && read_reg(nullptr,0x1f,cfg,3)==0 && (cfg[0]&15)==15 && cfg[1]==8 && cfg[2]==8;
    s.id=who; s.present=who==0x67; s.configured=configured; s.errors=errors; return configured;
}
void imu70_poll(DutSample &s) {
    const uint32_t now=AP_HAL::millis(); s.id=who; s.present=who==0x67; s.configured=configured;
    if(configured && now-health_at>=1000) { health_at=now; if(!imu70_check(s)) errors++; }
    if(configured && int32_t(now-ready_at)>=0) {
        uint8_t status=0,b[14];
        if(read_reg(nullptr,0x39,&status,1)==0) {
            if(status==0xff) { configured=s.configured=false; errors++; }
            else if((status&1) && inv_imu_read_reg(&sensor,TEMP_DATA1,14,b)==0) {
                bool valid=true; for(unsigned i=1;i<7;i++) valid=valid && decode(b+2*i)!=INT16_MIN;
                const float temp=25+decode(b)/128.0f;
                if(valid && isfinite(temp) && temp>=-40 && temp<=85) {
                    for(unsigned i=0;i<3;i++) { s.accel[i]=decode(b+2+2*i)*9.80665f/2048; s.gyro[i]=decode(b+8+2*i)/16.384f; }
                    s.temperature=temp; s.count++; s.last_ms=now;
                } else errors++;
            }
        }
    }
    s.errors=errors;
}
uint16_t imu70_selftest(uint32_t &evidence) {
    io_deadline=AP_HAL::micros64()+3000000;
    inv_imu_selftest_parameters_t params{}; inv_imu_selftest_output_t out{};
    inv_imu_init_selftest_parameters_struct(&sensor,&params);
    const int status=inv_imu_run_selftest(&sensor,params,&out);
    io_deadline=0;
    evidence=0; const int8_t axes[]={out.ax_status,out.ay_status,out.az_status,out.gx_status,out.gy_status,out.gz_status};
    for(unsigned i=0;i<6;i++) if(axes[i]!=1) evidence|=1UL<<i;
    if(out.accel_status!=1 || out.gyro_status!=1) evidence|=0xc0;
    const bool restored=imu70_begin();
    return status?3004:!restored?3002:evidence?3005:0;
}
}
