// SPDX-License-Identifier: GPL-3.0-or-later
#include "dut_hardware.h"
#include "descriptor.h"
#include "safety.h"
#include "wire.h"
#include <AP_HAL/AP_HAL.h>
#include <AP_HAL/SPIDevice.h>
#include <AP_HAL/I2CDevice.h>
#include "profile.h"
#include "variants.h"
#include <hal.h>
#include <AP_HAL_ChibiOS/CANIface.h>
#include "can_trace.h"
#include <AP_Filesystem/AP_Filesystem.h>
#include <math.h>
#include <stdio.h>
#include <string.h>
#include "imu/inv_imu_driver.h"
#include "imu/inv_imu_driver_advanced.h"
#include "imu/inv_imu_selftest.h"
extern const AP_HAL::HAL &hal;
namespace {
AP_HAL::SPIDevice *imu_spi=nullptr,*osd_spi=nullptr;
AP_HAL::I2CDevice *baro_i2c=nullptr,*external[2]{};
AP_HAL::AnalogSource *analog[4]{};
ChibiOS::CANIface *can[2]{};
uint32_t can_errors[2]{};
uint32_t can_received[2]{},can_confirmed[2]{};
inv_imu_device_t tdk{};
bool imu_ok=false,baro_ok=false;
uint8_t imu_id=0,baro_id=0;
int32_t coeff[11]{};
uint32_t imu_poll=0,baro_poll=0,adc_poll=0,imu_errors=0,imu_health_ms=0,baro_health_ms=0;
std::atomic<bool> ready{false},busy{false},cancelled{false},done{false};
std::atomic<uint8_t> request{0};
std::atomic<uint8_t> active_job{0};
uint16_t job_code=0;
uint32_t job_nonce=0,job_evidence=0;
uint8_t job_sensor=0;
bool worker_available=false;
std::atomic<bool> guard_trip{false};
std::atomic<bool> overlay_cleanup{false};
bool osd_active=false;
uint32_t osd_next=0;

void sleep_us(uint32_t us) {
    if(us>=1000) { hal.scheduler->delay(us/1000); us%=1000; }
    if(us) hal.scheduler->delay_microseconds(us);
}
int spi_read(void *,uint8_t reg,uint8_t *data,uint32_t n) {
    if(!imu_spi || !imu_spi->get_semaphore()->take(3)) { imu_errors++; return -1; }
    const bool ok=imu_spi->read_registers(reg,data,n); imu_spi->get_semaphore()->give();
    if(!ok) imu_errors++;
    return ok?0:-1;
}
int spi_write(void *,uint8_t reg,const uint8_t *data,uint32_t n) {
    if(n>256 || !imu_spi || !imu_spi->get_semaphore()->take(3)) { imu_errors++; return -1; }
    uint8_t tx[257]; tx[0]=reg; memcpy(tx+1,data,n);
    const bool ok=imu_spi->transfer(tx,n+1,nullptr,0); imu_spi->get_semaphore()->give();
    if(!ok) imu_errors++;
    return ok?0:-1;
}
bool configure_imu(bool reset) {
    if(!imu_spi) imu_spi=hal.spi->get_device_ptr("imu_main");
    if(!imu_spi) return false;
    imu_spi->set_read_flag(0x80); imu_spi->set_speed(AP_HAL::Device::SPEED_LOW);
    tdk.transport.context=nullptr; tdk.transport.read_reg=spi_read; tdk.transport.write_reg=spi_write;
    tdk.transport.serif_type=UI_SPI4; tdk.transport.sleep_us=sleep_us;
    if(inv_imu_get_who_am_i(&tdk,&imu_id) || imu_id!=0xe9) return false;
    if(reset && inv_imu_adv_device_reset(&tdk)) return false;
    // Current CAD grounds ICM pin 7: disable the I3C STC pull-up, as in the pinned flight driver.
    uint8_t v=0;
    if(inv_imu_read_reg(&tdk,0xa268,1,&v)) return false;
    v&=~4U; if(inv_imu_write_reg(&tdk,0xa268,1,&v)) return false;
    v=3; if(inv_imu_write_reg(&tdk,0x54,1,&v)) return false;
    inv_imu_int_state_t irq{}; irq.INV_UI_DRDY=1;
    int rc=inv_imu_get_endianness(&tdk);
    rc|=inv_imu_set_accel_frequency(&tdk,ACCEL_CONFIG0_ACCEL_ODR_200_HZ);
    rc|=inv_imu_set_gyro_frequency(&tdk,GYRO_CONFIG0_GYRO_ODR_200_HZ);
    rc|=inv_imu_set_accel_fsr(&tdk,ACCEL_CONFIG0_ACCEL_UI_FS_SEL_16_G);
    rc|=inv_imu_set_gyro_fsr(&tdk,GYRO_CONFIG0_GYRO_UI_FS_SEL_2000_DPS);
    rc|=inv_imu_set_config_int(&tdk,INV_IMU_INT1,&irq);
    rc|=inv_imu_set_accel_mode(&tdk,PWR_MGMT0_ACCEL_MODE_LN);
    rc|=inv_imu_set_gyro_mode(&tdk,PWR_MGMT0_GYRO_MODE_LN);
    return rc==0;
}
bool i2c_read(AP_HAL::I2CDevice *d,uint8_t reg,uint8_t *data,uint32_t n) {
    if(!d || !d->get_semaphore()->take(4)) return false;
    const bool ok=d->transfer(&reg,1,data,n); d->get_semaphore()->give(); return ok;
}
bool i2c_write(AP_HAL::I2CDevice *d,const uint8_t *data,uint32_t n) {
    if(!d || !d->get_semaphore()->take(4)) return false;
    const bool ok=d->transfer(data,n,nullptr,0); d->get_semaphore()->give(); return ok;
}
int32_t sign_extend(uint32_t n,unsigned bits) { return (n&(1UL<<(bits-1)))?int32_t(n)-int32_t(1UL<<bits):int32_t(n); }
bool configure_baro() {
    baro_i2c=hal.i2c_mgr->get_device_ptr(0,0x76,400000,false,4);
    if(!baro_i2c) return false;
    baro_i2c->set_retries(0);
    if(!i2c_read(baro_i2c,0x0d,&baro_id,1) || baro_id!=0x11) return false;
    uint8_t status=0;
    for(unsigned n=0;n<50;n++) {
        if(!i2c_read(baro_i2c,8,&status,1)) return false;
        if((status&0xc0)==0xc0) break;
        hal.scheduler->delay(1);
    }
    if((status&0xc0)!=0xc0) return false;
    uint8_t b[21]; if(!i2c_read(baro_i2c,0x10,b,sizeof(b))) return false;
    bool nonzero=false,not_ff=false; for(auto v:b) { nonzero|=v!=0; not_ff|=v!=255; }
    if(!nonzero || !not_ff) return false;
    coeff[0]=sign_extend(uint32_t(b[0])<<4|b[1]>>4,12); coeff[1]=sign_extend(uint32_t(b[1]&15)<<8|b[2],12);
    coeff[2]=sign_extend(uint32_t(b[3])<<12|uint32_t(b[4])<<4|b[5]>>4,20);
    coeff[3]=sign_extend(uint32_t(b[5]&15)<<16|uint32_t(b[6])<<8|b[7],20);
    for(unsigned i=0;i<5;i++) coeff[4+i]=sign_extend(uint32_t(b[8+2*i])<<8|b[9+2*i],16);
    coeff[9]=sign_extend(uint32_t(b[18])<<4|b[19]>>4,12); coeff[10]=sign_extend(uint32_t(b[19]&15)<<8|b[20],12);
    const uint8_t config[]={6,0x53,0x53,7,0}; // PRS_CFG, TMP_CFG, MEAS_CFG, CFG_REG
    return i2c_write(baro_i2c,config,sizeof(config));
}
uint16_t sd_job(uint32_t nonce,uint32_t &bytes) {
    AP::FS().retry_mount();
    if(AP::FS().disk_space("/")<=0) return 3302;
    char path[64]; snprintf(path,sizeof(path),"/MYBOX-BENCH-%08lX.bin",(unsigned long)nonce);
    int fd=AP::FS().open(path,O_CREAT|O_EXCL|O_WRONLY);
    if(fd<0) return 3303;
    uint16_t code=0; uint8_t block[512],actual[512];
    for(unsigned page=0;page<64;page++) {
        if(cancelled) { code=1006; break; }
        for(unsigned i=0;i<sizeof(block);i++) block[i]=uint8_t((nonce>>((i&3)*8))^(i*37U)^(page*53U));
        if(AP::FS().write(fd,block,sizeof(block))!=int(sizeof(block))) { code=3303; break; }
    }
    if(!code && AP::FS().fsync(fd)!=0) code=3305;
    if(AP::FS().close(fd)!=0 && !code) code=3305;
    if(!code) {
        fd=AP::FS().open(path,O_RDONLY);
        if(fd<0) code=3304;
        else {
            for(unsigned page=0;page<64;page++) {
                if(cancelled) { code=1006; break; }
                for(unsigned i=0;i<sizeof(block);i++) block[i]=uint8_t((nonce>>((i&3)*8))^(i*37U)^(page*53U));
                if(AP::FS().read(fd,actual,sizeof(actual))!=int(sizeof(actual)) || memcmp(block,actual,sizeof(block))) { code=3304; break; }
                bytes+=sizeof(block);
            }
            if(!code && AP::FS().read(fd,actual,1)!=0) code=3304;
            if(AP::FS().close(fd)!=0 && !code) code=3305;
        }
    }
    if(AP::FS().unlink(path)!=0 && !code) code=3305;
    return code;
}
struct Worker {
    void task() {
        if(profile::V1) { variants::imu88_begin(); variants::ms_begin(); }
        else { imu_ok=configure_imu(true); baro_ok=configure_baro(); }
        if(profile::VIB) { variants::imu70_begin(); variants::spa1_begin(); }
        ready=true;
        for(;;) {
            const uint8_t op=request.exchange(0);
            if(!op) { hal.scheduler->delay(2); continue; }
            job_code=0; job_evidence=0;
            if(op==1) {
                if(profile::V1) job_code=variants::imu88_selftest(job_evidence);
                else if(profile::VIB && job_sensor==1) {
#if MYBOX_DUT_PROFILE == 2
                    job_code=variants::imu70_selftest(job_evidence);
#endif
                } else {
                inv_imu_selftest_parameters_t params{}; inv_imu_selftest_output_t out{};
                inv_imu_selftest_init_params(&tdk,&params);
                const int status=inv_imu_selftest(&tdk,&params,&out);
                const int8_t axis[]={out.ax_status,out.ay_status,out.az_status,out.gx_status,out.gy_status,out.gz_status};
                for(unsigned i=0;i<6;i++) if(axis[i]!=INV_IMU_ST_STATUS_SUCCESS) job_evidence|=1U<<i;
                if(out.accel_status!=1 || out.gyro_status!=1) job_evidence|=0xc0;
                job_code=status?3004:job_evidence?3005:0;
                imu_ok=configure_imu(false);
                if(!imu_ok && !job_code) job_code=3002;
                }
            } else job_code=sd_job(job_nonce,job_evidence);
            if(cancelled) job_code=1006;
            active_job=0; done=true; busy=false;
        }
    }
} worker;
bool osd_read(uint8_t reg,uint8_t &value) {
    if(!osd_spi) osd_spi=hal.spi->get_device_ptr("osd");
    if(!osd_spi || !osd_spi->get_semaphore()->take(3)) return false;
    const uint8_t tx[]={uint8_t(reg|0x80),0}; uint8_t rx[2]{};
    const bool ok=osd_spi->transfer_fullduplex(tx,rx,2); osd_spi->get_semaphore()->give(); value=rx[1]; return ok;
}
bool osd_write(uint8_t reg,uint8_t value) {
    if(!osd_spi || !osd_spi->get_semaphore()->take(3)) return false;
    const bool ok=osd_spi->write_register(reg,value); osd_spi->get_semaphore()->give(); return ok;
}
uint32_t boot_crc(const uint8_t *p,size_t n) {
    uint32_t crc=0;
    while(n--) { crc^=*p++; for(unsigned i=0;i<8;i++) crc=(crc>>1)^(0xedb88320U&(0U-(crc&1U))); }
    return crc;
}
}

bool DutHardware::begin() {
    hal.rcout->init(); hal.rcout->force_safety_on(); hal.rcin->init();
    for(unsigned i=0;i<profile::OUTPUTS;i++) { hal.rcout->write(i,0); hal.rcout->disable_ch(i); }
    for(uint8_t pin:{uint8_t(80),uint8_t(77),uint8_t(91),uint8_t(93)}) hal.gpio->pinMode(pin,HAL_GPIO_OUTPUT);
    palSetPadMode(GPIOE,3,PAL_MODE_INPUT_PULLDOWN);
    stop();
    const uint8_t pins[]={10,11,4,8}; for(unsigned i=0;i<4;i++) analog[i]=hal.analogin->channel(pins[i]);
    worker_available=hal.scheduler->thread_create(FUNCTOR_BIND(&worker,&Worker::task,void),"dut_checks",6144,AP_HAL::Scheduler::PRIORITY_IO,0);
    return worker_available;
}
void DutHardware::heartbeat() { lease=AP_HAL::millis(); }
DutSample &DutHardware::heat_sample() { return imu_at(profile::HEAT_IMU); }
bool DutHardware::take_guard_trip() { return guard_trip.exchange(false); }
void DutHardware::stop_outputs() {
    for(unsigned i=0;i<2;i++) bench_rtt::quiet_before_cleanup(i);
    armed=false; heating=false; controlled_heat=false; heat_duty=heat_output=0;
    hal.gpio->write(80,0); hal.gpio->write(77,0); hal.gpio->write(93,0); hal.gpio->write(91,1);
    for(unsigned i=0;i<profile::OUTPUTS;i++) { hal.rcout->write(i,0); hal.rcout->disable_ch(i); }
    hal.rcout->force_safety_on(); pwm_channel=-1; indicator_pin=0;
    hal.gpio->write(70,1); if(!profile::V1) hal.gpio->write(71,1);
    osd_active=false;
}
void DutHardware::stop() {
    stop_outputs(); overlay_cleanup=false;
    if(osd_spi) osd_write(0,0); // volatile overlay only; font NVM is preserved
}
void DutHardware::guard() {
    const uint32_t now=AP_HAL::millis();
    if(!armed) return;
    const uint16_t reason=dut::guard_reason(now,lease,until,heating,thermal_ms,thermal_c,dut::cutoff(controlled_heat));
    if(reason) {
        if(reason==1005) guard_trip=true;
        else if(reason!=9002) heat_fault=reason;
        stop_outputs(); overlay_cleanup=true; return;
    }
    if(heating) {
        hal.gpio->write(80,(now%100)<uint32_t(heat_duty*100));
    }
    if(indicator_pin==profile::BUZZER) hal.gpio->write(profile::BUZZER,(now&1)!=0);
    else if(indicator_pin) hal.gpio->write(indicator_pin,(now/300)&1U);
}
bool DutHardware::pwm(uint8_t channel,uint16_t width,uint32_t duration) {
    if(channel<1 || channel>profile::OUTPUTS || width<1000 || width>2000 || duration>(profile::V1 && channel==14?30000U:2000U)) return false;
    pwm_channel=channel-1; until=AP_HAL::millis()+duration;
    hal.rcout->force_safety_off(); hal.rcout->set_freq(1UL<<(channel-1),50);
    hal.rcout->write(channel-1,width); hal.rcout->enable_ch(channel-1); hal.rcout->write(channel-1,width);
    armed=true; return true;
}
void DutHardware::indicator(uint8_t pin,uint32_t duration) { indicator_pin=pin; until=AP_HAL::millis()+duration; armed=true; }
bool DutHardware::safety_pressed() { return hal.gpio->read(92)!=0; }
bool DutHardware::heater(bool manual,uint32_t duration,bool target_control) {
    if(!profile::HEATER) return false;
    const auto &feedback=heat_sample();
    const uint32_t now=AP_HAL::millis();
    if(!feedback.configured || !feedback.count || now-feedback.last_ms>250 || !dut::start_temperature_valid(feedback.temperature,target_control)) return false;
    heat_target=fmaxf(40,feedback.temperature+5); heat_target=fminf(45,heat_target);
    heat_started=now; heat_integral=0; heat_fault=0; manual_heat=manual; controlled_heat=target_control;
    thermal_ms=feedback.last_ms; thermal_c=feedback.temperature; until=now+duration; heating=true; armed=true; return true;
}
bool DutHardware::heater_is_off() { hal.gpio->write(80,0); return !heating && heat_output<0.01f && hal.gpio->read(80)==0; }
void DutHardware::poll() {
    const uint32_t now=AP_HAL::millis();
    if(overlay_cleanup.exchange(false) && osd_spi) osd_write(0,0);
    if(!initialized && ready) { initialized=true; imu.present=imu_id==0xe9; imu.id=imu_id; baro.present=baro_id==0x11; baro.id=baro_id; }
    const bool imu_available=initialized && !(busy && active_job==1); // SD uses a separate peripheral.
    if(imu_available && now-imu_poll>=2) {
        if(profile::V1) { imu_poll=now; variants::imu88_poll(imu); }
        else {
        imu_poll=now; imu.configured=imu_ok;
        if(imu_ok && now-imu_health_ms>=1000) {
            imu_health_ms=now;
            if(!imu_check()) imu_errors++;
        }
        if(imu_ok) {
            uint8_t status=0;
            const int status_rc=inv_imu_read_reg(&tdk,0x19,1,&status);
            if(!status_rc && (status&0x80)) {
                // RESET_DONE is cleared by startup. A new reset or all-FF SPI fill is not a sample.
                imu_errors++; imu_ok=imu.configured=false;
            } else if(!status_rc && (status&4)) {
                inv_imu_sensor_data_t data{};
                if(inv_imu_get_register_data(&tdk,&data)==0) {
                    bool valid=true;
                    for(unsigned i=0;i<3;i++) valid=valid && data.accel_data[i]!=INT16_MIN && data.gyro_data[i]!=INT16_MIN;
                    const float temp=25+data.temp_data/128.0f;
                    if(valid && isfinite(temp) && temp>=-40 && temp<=85) {
                        for(unsigned i=0;i<3;i++) { imu.accel[i]=data.accel_data[i]*9.80665f/2048.0f; imu.gyro[i]=data.gyro_data[i]/16.384f; }
                        imu.temperature=temp; imu.last_ms=now; imu.count++;
                    } else imu_errors++;
                }
            }
        }
        imu.errors=imu_errors;
        }
    }
    if(profile::VIB) { if(imu_available) variants::imu70_poll(imu_secondary); }
    if(profile::V1) { if(initialized) variants::ms_poll(baro); }
    else {
    baro.configured=initialized && baro_ok;
    if(baro.configured && now-baro_poll>=10) {
        baro_poll=now; uint8_t status=0,b[6];
        if(now-baro_health_ms>=1000) {
            baro_health_ms=now;
            if(!baro_check()) baro.errors++;
        }
        if(!baro.configured) { /* Configuration/ID failure is reported without a new sample. */ }
        else if(!i2c_read(baro_i2c,8,&status,1)) baro.errors++;
        else if((status&0x30)==0x30) {
            if(!i2c_read(baro_i2c,0,b,6)) baro.errors++;
            else {
                const float p=sign_extend(uint32_t(b[0])<<16|uint32_t(b[1])<<8|b[2],24)/7864320.0f;
                const float t=sign_extend(uint32_t(b[3])<<16|uint32_t(b[4])<<8|b[5],24)/7864320.0f;
                const float temp=coeff[0]*0.5f+coeff[1]*t;
                const float pressure=coeff[2]+p*(coeff[3]+p*(coeff[6]+p*(coeff[8]+p*coeff[10])))+t*(coeff[4]+p*(coeff[5]+p*(coeff[7]+p*coeff[9])));
                if(isfinite(temp) && isfinite(pressure) && temp>=-40 && temp<=85 && pressure>=10000 && pressure<=130000) { baro.temperature=temp; baro.pressure=pressure; baro.last_ms=now; baro.count++; }
                else baro.errors++;
            }
        }
    }
    }
    if(profile::VIB) { if(initialized) variants::spa1_poll(baro_secondary); }
    const auto &feedback=heat_sample();
    if(feedback.count && feedback.last_ms!=thermal_ms) { thermal_c=feedback.temperature; thermal_ms=feedback.last_ms; }
    if(hal.rcin->new_input()) { rc_channels=hal.rcin->num_channels(); for(unsigned i=0;i<8;i++) rc[i]=hal.rcin->read(i); rc_frames++; rc_last_ms=now; }
    if(now-adc_poll>=100) {
        adc_poll=now;
        for(unsigned i=0;i<4;i++) {
            adc[i]=analog[i]?analog[i]->voltage_latest():NAN;
            adc_raw[i]=analog[i]?analog[i]->read_latest():NAN;
        }
        adc_count++; adc_ms=now;
    }
    if(heating && now-heater_updated>=100) {
        heater_updated=now;
        if(manual_heat) heat_duty=((now-heat_started)/3000)&1U?0.65f:0;
        else { const float error=heat_target-feedback.temperature; const float limit=dut::duty_limit(controlled_heat); heat_integral=fmaxf(0,fminf(limit,heat_integral+error*0.003f)); heat_duty=fmaxf(0,fminf(limit,error*0.15f+heat_integral)); }
        heat_output=heating?heat_duty*100:0;
    }
    if(osd_active && now-osd_next>=500) {
        osd_next=now;
        if(!osd_write(5,1) || !osd_write(6,0x50) || !osd_write(7,'0'+(now/500)%10)) {
            osd_fault=3201; osd_active=false;
        }
    }
}
bool DutHardware::imu_check(uint8_t index) {
    if(index>=profile::IMUS) return false;
    if(!initialized || (busy && active_job==1)) return false;
    if(profile::V1) return variants::imu88_check(imu);
#if MYBOX_DUT_PROFILE == 2
    if(index==1) return variants::imu70_check(imu_secondary);
#endif
    uint8_t id=0,config[2]{},power=0;
    const bool ok=inv_imu_get_who_am_i(&tdk,&id)==0 && id==0xe9 && inv_imu_read_reg(&tdk,0x1b,2,config)==0 && config[0]==0x18 && config[1]==0x18 && inv_imu_read_reg(&tdk,0x10,1,&power)==0 && (power&15)==15;
    imu.id=id; imu.present=id==0xe9; imu.configured=imu_ok=ok; return ok;
}
bool DutHardware::baro_check(uint8_t index) {
    if(index>=profile::BAROS) return false;
    if(!initialized) return false;
    if(profile::V1) return variants::ms_check(baro);
    if(profile::VIB) { if(index==1) return variants::spa1_check(baro_secondary); }
    uint8_t id=0,config[3]{};
    const bool ok=i2c_read(baro_i2c,0x0d,&id,1) && id==0x11 && i2c_read(baro_i2c,6,config,3) && config[0]==0x53 && config[1]==0x53 && (config[2]&7)==7;
    baro.id=id; baro.present=id==0x11; baro.configured=baro_ok=ok; return ok;
}
bool DutHardware::job_busy() { return busy; }
bool DutHardware::start_selftest(uint8_t index) {
    if(index>=profile::IMUS || !worker_available || !ready || busy || !imu_at(index).configured) return false;
    job_sensor=index;
    cancelled=false; done=false; active_job=1; busy=true; request=1; return true;
}
bool DutHardware::start_sd(uint32_t nonce) {
    if(!worker_available || !ready || busy) return false;
    cancelled=false; done=false; job_nonce=nonce; active_job=2; busy=true; request=2; return true;
}
bool DutHardware::job_result(uint16_t &code,uint32_t &evidence) { if(!done || busy) return false; done=false; code=job_code; evidence=job_evidence; return true; }
void DutHardware::cancel_job() { cancelled=true; done=false; }
uint16_t DutHardware::i2c_exchange(bool gps2,uint32_t nonce,I2cTrace &trace) {
    if(profile::V1) gps2=false;
    const unsigned i=gps2?1:0;
    trace.scl=gps2 ? palReadPad(GPIOD,12) : palReadPad(GPIOB,10);
    trace.sda=gps2 ? palReadPad(GPIOB,9) : palReadPad(GPIOB,11);
    if(!trace.scl || !trace.sda) return 2202;
    if(!external[i]) { external[i]=hal.i2c_mgr->get_device_ptr(gps2?2:1,0x42,100000,false,4); if(external[i]) external[i]->set_retries(0); }
    uint8_t bytes[8]{};
    trace.stage="read_header";
    if(!i2c_read(external[i],0,bytes,8)) return 2201;
    trace.stage="check_header";
    if(bytes[0]!=0xa5 || bytes[1]!=3 || bench::get32(bytes+4)!=nonce) return 2203;
    uint8_t tx[5]={16}; bench::put32(tx+1,nonce);
    trace.stage="write_nonce";
    if(!i2c_write(external[i],tx,sizeof(tx))) return 2201;
    trace.stage="read_back_nonce";
    if(!i2c_read(external[i],16,bytes,4)) return 2201;
    trace.stage="check_readback";
    return bench::get32(bytes)==nonce?0:2203;
}
bool DutHardware::can_prepare(uint8_t channel,uint32_t baud) {
    if(channel<1 || channel>2) { return false; }
    const unsigned i=channel-1;
    bench_can::arm(i,can[i] && can[i]->is_initialized(),hal.gpio->read(70+i));
    if(!can[i]) can[i]=new ChibiOS::CANIface(i);
    if(!can[i] || ((!can[i]->is_initialized() || can[i]->is_busoff()) && !can[i]->init(baud))) {
        bench_can::finish(i,hal.gpio->read(70+i));
        return false;
    }
    can[i]->clear_rx(); can_errors[i]=can[i]->getErrorCount(); can_received[i]=can_confirmed[i]=0;
    if(!profile::V1 || i==0) hal.gpio->write(70+i,0);
    bench_can::ready(i,hal.gpio->read(70+i));
    until=AP_HAL::millis()+5000; armed=true; return true;
}
uint16_t DutHardware::can_echo(uint8_t channel,uint32_t nonce) {
    const unsigned i=channel-1;
    if(can[i]->is_busoff()) return 2102;
    if(bench_can::observed_error(i) || can[i]->getErrorCount()!=can_errors[i]) return 2105;
    for(unsigned n=0;n<16;n++) {
        AP_HAL::CANFrame rx; uint64_t stamp=0; AP_HAL::CANIface::CanIOFlags flags=0;
        if(can[i]->receive(rx,stamp,flags)<=0) break;
        if(flags&AP_HAL::CANIface::Loopback) {
            if(rx.id==0x6b0+i && rx.dlc==8 && bench::get32(rx.data)==nonce && bench::get32(rx.data+4)==(nonce^0xa55a3cc3U)) can_confirmed[i]++;
            continue;
        }
        const bool expected_id=rx.id==0x6a0+i;
        const bool match=expected_id && rx.dlc==8 && bench::get32(rx.data)==nonce && bench::get32(rx.data+4)==(nonce^0xa55a3cc3U);
        bench_can::received(i,rx.id,match?1:expected_id?3:2,rx.dlc,
                            rx.dlc>=4?bench::get32(rx.data):0,rx.dlc>=8?bench::get32(rx.data+4):0);
        if(!expected_id) continue;
        if(!match) return 2103;
        can_received[i]++;
        AP_HAL::CANFrame tx(0x6b0+i,rx.data,8); bool rd=true,wr=true; can[i]->select(rd,wr,&tx,AP_HAL::micros64());
        const int16_t send_status=can[i]->send(tx,AP_HAL::micros64()+50000,AP_HAL::CANIface::AbortOnError|AP_HAL::CANIface::Loopback);
        bench_can::sent(i,wr,send_status,tx.id,tx.dlc,AP_HAL::CANIface::AbortOnError|AP_HAL::CANIface::Loopback);
        if(send_status<0) return 2101;
        if(can[i]->is_busoff()) return 2102;
        if(bench_can::observed_error(i) || can[i]->getErrorCount()!=can_errors[i]) return 2105;
    }
    return 0;
}
bool DutHardware::can_evidence(uint8_t channel,uint32_t &received,uint32_t &confirmed) {
    if(channel<1 || channel>2) return false;
    const unsigned i=channel-1;
    received=can_received[i]; confirmed=can_confirmed[i];
    if(!can[i] || can[i]->is_busoff() || can[i]->getErrorCount()!=can_errors[i]) return false;
    return received>=3 && confirmed>=3;
}
bool DutHardware::osd_register() {
    uint8_t old=0,readback=0;
    if(!osd_read(0,old) || old==255) return false;
    const bool ok=osd_write(0,old^8) && osd_read(0,readback) && readback==(old^8);
    const bool restored=osd_write(0,old); return ok && restored;
}
bool DutHardware::osd_pattern(uint32_t nonce) {
    osd_fault=0;
    uint8_t status=0; if(!osd_read(0x20,status)) return false;
    // PAL bit 0 / NTSC bit 1. If no lock, choose PAL; video is still confirmed by the operator.
    const uint8_t vm0=(status&1)?0x48:((status&2)?0x08:0x48);
    if(!osd_write(0,vm0)) return false;
    char text[35]; snprintf(text,sizeof(text),"MYBOX TEST %08lX",(unsigned long)nonce);
    for(unsigned i=0;i<390;i++) {
        uint8_t ch=(i/30==0 || i/30==12 || i%30==0 || i%30==29)?'+':' ';
        if(i>=122 && i<122+strlen(text)) ch=text[i-122];
        if(!osd_write(5,i>>8) || !osd_write(6,i&255) || !osd_write(7,ch)) return false;
    }
    osd_active=true; until=AP_HAL::millis()+30000; armed=true; return true;
}
bool DutHardware::flash_check(uint32_t &bytes) {
    const uintptr_t base=0x08020000, descriptor=reinterpret_cast<uintptr_t>(&app_descriptor);
    bytes=app_descriptor.size;
    if(bytes<36 || bytes>0x1a0000 || descriptor<base || descriptor+36>base+bytes || app_descriptor.board_id!=profile::BOARD_ID) return false;
    const size_t first=descriptor+8-base,second=descriptor+24-base;
    return boot_crc(reinterpret_cast<const uint8_t *>(base),first)==app_descriptor.crc1 && boot_crc(reinterpret_cast<const uint8_t *>(base+second),bytes-second)==app_descriptor.crc2;
}
bool DutHardware::ram_check() {
    volatile uint32_t scratch[256];
    for(unsigned bit=0;bit<32;bit++) {
        const uint32_t pattern=1UL<<bit;
        for(unsigned i=0;i<256;i++) scratch[i]=pattern^i;
        for(unsigned i=0;i<256;i++) if(scratch[i]!=(pattern^i)) return false;
        for(unsigned i=0;i<256;i++) scratch[i]=~(pattern^i);
        for(unsigned i=0;i<256;i++) if(scratch[i]!=~(pattern^i)) return false;
    }
    return true;
}
