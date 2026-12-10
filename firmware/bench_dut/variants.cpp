// SPDX-License-Identifier: GPL-3.0-or-later
// ICM42688 excitation/trim adapted from Kris Winer/Tlera (MIT; vendor/icm88-reference).
// MS5611 and SPA06 compensation follows the pinned ArduPilot drivers and datasheets.
#include <AP_HAL/AP_HAL.h>
#include <AP_HAL/SPIDevice.h>
#include <AP_HAL/I2CDevice.h>
#include <math.h>
#include <string.h>
#include "variants.h"
extern const AP_HAL::HAL &hal;
namespace {
AP_HAL::SPIDevice *d88=nullptr;
bool ok88=false;
uint8_t id88=0;
uint32_t errors88=0,ready88=0,health88=0;
bool r88(uint8_t reg,uint8_t *data,unsigned n) {
    if(!d88 || !d88->get_semaphore()->take(3)) { errors88++; return false; }
    const bool ok=d88->read_registers(reg,data,n); d88->get_semaphore()->give();
    if(!ok) errors88++;
    return ok;
}
bool w88(uint8_t reg,uint8_t value) {
    if(!d88 || !d88->get_semaphore()->take(3)) { errors88++; return false; }
    const bool ok=d88->write_register(reg,value); d88->get_semaphore()->give();
    if(!ok) errors88++;
    return ok;
}
int16_t be16(const uint8_t *p) { return int16_t(uint16_t(p[0])<<8|p[1]); }
bool collect88(int32_t sums[6]) {
    memset(sums,0,6*sizeof(*sums)); unsigned count=0; const uint32_t start=AP_HAL::millis();
    while(count<64 && AP_HAL::millis()-start<1000) {
        uint8_t status=0,data[14];
        if(!r88(0x2d,&status,1)) return false;
        if(status&8) {
            if(!r88(0x1d,data,sizeof(data))) return false;
            for(unsigned i=0;i<6;i++) { const int16_t v=be16(data+2+2*i); if(v==INT16_MIN || abs(v)>=32760) return false; sums[i]+=v; }
            count++;
        }
        hal.scheduler->delay(1);
    }
    return count==64;
}
AP_HAL::I2CDevice *ms=nullptr,*spa=nullptr;
bool ms_ok=false,spa_ok=false;
uint16_t prom[8]{};
int32_t coefficients[11]{};
uint32_t ms_next=0,ms_d1=0,spa_next=0,ms_health=0,spa_health=0;
uint8_t ms_phase=0,ms_crc=0,spa_id=0;
bool transfer(AP_HAL::I2CDevice *d,const uint8_t *tx,unsigned n,uint8_t *rx,unsigned count) {
    if(!d || !d->get_semaphore()->take(4)) return false;
    const bool ok=d->transfer(tx,n,rx,count); d->get_semaphore()->give(); return ok;
}
bool read(AP_HAL::I2CDevice *d,uint8_t reg,uint8_t *b,unsigned n) { return transfer(d,&reg,1,b,n); }
bool prom_valid(const uint16_t words[8]) {
    uint16_t crc=0; bool data=false,not_ff=false;
    for(unsigned i=1;i<7;i++) { data|=words[i]!=0; not_ff|=words[i]!=65535; }
    for(unsigned i=0;i<16;i++) {
        uint16_t word=words[i/2]; if(i/2==7) word&=0xff00;
        crc^=(i&1)?word&255:word>>8;
        for(unsigned j=0;j<8;j++) crc=(crc&0x8000)?uint16_t((crc<<1)^0x3000):uint16_t(crc<<1);
    }
    return data && not_ff && ((crc>>12)&15)==(words[7]&15);
}
bool read_prom(uint16_t *out) {
    for(unsigned i=0;i<8;i++) { uint8_t b[2]; if(!read(ms,0xa0+2*i,b,2)) return false; out[i]=uint16_t(b[0])<<8|b[1]; }
    return prom_valid(out);
}
int32_t sign(uint32_t n,unsigned bits) { return (n&(1UL<<(bits-1)))?int32_t(n)-int32_t(1UL<<bits):int32_t(n); }
}
namespace variants {
bool imu88_begin() {
    if(!d88) d88=hal.spi->get_device_ptr("icm42688_1");
    if(!d88) return false;
    d88->set_read_flag(0x80); d88->set_speed(AP_HAL::Device::SPEED_LOW);
    ok88=false;
    if(!w88(0x76,0) || !r88(0x75,&id88,1) || id88!=0x47 || !w88(0x11,1)) return false;
    hal.scheduler->delay(2);
    if(!w88(0x76,0) || !w88(0x4c,0x30) || !w88(0x4e,0x0f)) return false;
    hal.scheduler->delay_microseconds(300);
    ok88=w88(0x4f,7) && w88(0x50,7); ready88=AP_HAL::millis()+100;
    return ok88;
}
bool imu88_check(DutSample &s) {
    uint8_t a=0,g=0,p=0;
    ok88=r88(0x75,&id88,1) && id88==0x47 && r88(0x4f,&g,1) && r88(0x50,&a,1) && r88(0x4e,&p,1) && a==7 && g==7 && (p&15)==15;
    s.id=id88; s.present=id88==0x47; s.configured=ok88; s.errors=errors88; return ok88;
}
void imu88_poll(DutSample &s) {
    const uint32_t now=AP_HAL::millis(); s.id=id88; s.present=id88==0x47; s.configured=ok88;
    if(ok88 && now-health88>=1000) { health88=now; if(!imu88_check(s)) errors88++; }
    if(ok88 && int32_t(now-ready88)>=0) {
        uint8_t status=0,b[14];
        if(r88(0x2d,&status,1)) {
            if(status&0x10) { ok88=s.configured=false; errors88++; }
            else if(status&8) {
                if(r88(0x1d,b,sizeof(b))) {
                    bool valid=true;
                    for(unsigned i=0;i<6;i++) valid=valid && be16(b+2+2*i)!=INT16_MIN;
                    const float t=25+be16(b)/132.48f;
                    if(valid && isfinite(t) && t>=-40 && t<=85) {
                        for(unsigned i=0;i<3;i++) { s.accel[i]=be16(b+2+2*i)*9.80665f/2048; s.gyro[i]=be16(b+8+2*i)/16.384f; }
                        s.temperature=t; s.count++; s.last_ms=now;
                    } else errors88++;
                }
            }
        }
    }
    s.errors=errors88;
}
uint16_t imu88_selftest(uint32_t &evidence) {
    // FS 4g and 250 dps; ODR 1 kHz, LPF ODR/10. No offsets are written to NVM.
    evidence=0; int32_t baseline[6]{},accel[6]{},gyro[6]{};
    bool ok=w88(0x76,0) && w88(0x50,0x46) && w88(0x4f,0x66) && w88(0x52,0x44);
    hal.scheduler->delay(100);
    ok=ok && collect88(baseline) && w88(0x70,0x78); hal.scheduler->delay(100);
    ok=ok && collect88(accel) && w88(0x70,0x07); hal.scheduler->delay(100);
    ok=ok && collect88(gyro);
    const bool disabled=w88(0x70,0);
    uint8_t a[3]{},g[3]{};
    ok=ok && disabled && w88(0x76,1) && r88(0x5f,g,3) && w88(0x76,2) && r88(0x3b,a,3);
    for(unsigned i=0;i<6;i++) {
        const uint8_t otp=i<3?a[i]:g[i-3];
        const float response=fabsf(float((i<3?accel[i]:gyro[i])-baseline[i]))/64;
        const float trim=(i<3?1310.0f:2620.0f)*powf(1.01f,float(otp)-1)+0.5f;
        const float ratio=response/trim;
        if(!otp || otp==255 || !isfinite(ratio) || ratio<0.5f || ratio>1.5f) evidence|=1UL<<i;
    }
    const bool restored=imu88_begin();
    return !ok?3004:!restored?3002:evidence?3005:0;
}
bool ms_begin() {
    ms_ok=false; ms=hal.i2c_mgr->get_device_ptr(0,0x77,400000,false,4);
    if(!ms) return false;
    ms->set_retries(0); const uint8_t reset=0x1e;
    if(!transfer(ms,&reset,1,nullptr,0)) return false;
    hal.scheduler->delay(3);
    if(!read_prom(prom)) return false;
    ms_crc=prom[7]&15; const uint8_t convert=0x48;
    ms_ok=transfer(ms,&convert,1,nullptr,0); ms_next=AP_HAL::millis()+10; ms_phase=0; return ms_ok;
}
bool ms_check(DutSample &s) {
    uint16_t current[8]; ms_ok=read_prom(current) && !memcmp(current,prom,sizeof(prom));
    s.id=ms_crc; s.present=ms_ok; s.configured=ms_ok; return ms_ok;
}
void ms_poll(DutSample &s) {
    const uint32_t now=AP_HAL::millis(); s.id=ms_crc; s.present=s.configured=ms_ok;
    if(ms_ok && now-ms_health>=1000) { ms_health=now; if(!ms_check(s)) s.errors++; }
    if(!ms_ok || int32_t(now-ms_next)<0) return;
    ms_next=now+10; uint8_t b[3];
    if(!read(ms,0,b,3)) { s.errors++; return; }
    const uint32_t raw=uint32_t(b[0])<<16|uint32_t(b[1])<<8|b[2];
    if(!raw || raw==0xffffff) { s.errors++; return; }
    const uint8_t next=ms_phase?0x48:0x58;
    if(!transfer(ms,&next,1,nullptr,0)) { ms_ok=s.configured=false; s.errors++; return; }
    if(!ms_phase) { ms_d1=raw; ms_phase=1; return; }
    ms_phase=0;
    const double dt=double(raw)-double(prom[5])*256;
    double t=2000+dt*prom[6]/8388608.0;
    double off=prom[2]*65536.0+prom[4]*dt/128, sens=prom[1]*32768.0+prom[3]*dt/256;
    if(t<2000) {
        const double q=(t-2000)*(t-2000); double o2=2.5*q,s2=1.25*q;
        if(t<-1500) { o2+=7*(t+1500)*(t+1500); s2+=5.5*(t+1500)*(t+1500); }
        t-=dt*dt/2147483648.0; off-=o2; sens-=s2;
    }
    const double pressure=(ms_d1*sens/2097152.0-off)/32768;
    if(!isfinite(t) || !isfinite(pressure) || t<-4000 || t>8500 || pressure<10000 || pressure>130000) { s.errors++; return; }
    s.temperature=t/100; s.pressure=pressure; s.last_ms=now; s.count++;
}
bool spa1_begin() {
    spa_ok=false; spa=hal.i2c_mgr->get_device_ptr(0,0x77,400000,false,4);
    if(!spa) return false;
    spa->set_retries(0); uint8_t status=0,b[21];
    if(!read(spa,0x0d,&spa_id,1) || spa_id!=0x11) return false;
    for(unsigned i=0;i<50;i++) { if(!read(spa,8,&status,1)) return false; if((status&0xc0)==0xc0) break; hal.scheduler->delay(1); }
    if((status&0xc0)!=0xc0 || !read(spa,0x10,b,21)) return false;
    bool nz=false,nff=false; for(auto value:b) { nz|=value!=0; nff|=value!=255; } if(!nz || !nff) return false;
    coefficients[0]=sign(uint32_t(b[0])<<4|b[1]>>4,12); coefficients[1]=sign(uint32_t(b[1]&15)<<8|b[2],12);
    coefficients[2]=sign(uint32_t(b[3])<<12|uint32_t(b[4])<<4|b[5]>>4,20); coefficients[3]=sign(uint32_t(b[5]&15)<<16|uint32_t(b[6])<<8|b[7],20);
    for(unsigned i=0;i<5;i++) coefficients[4+i]=be16(b+8+2*i);
    coefficients[9]=sign(uint32_t(b[18])<<4|b[19]>>4,12); coefficients[10]=sign(uint32_t(b[19]&15)<<8|b[20],12);
    const uint8_t cfg[]={6,0x53,0x53,7,0}; spa_ok=transfer(spa,cfg,sizeof(cfg),nullptr,0); return spa_ok;
}
bool spa1_check(DutSample &s) {
    uint8_t cfg[3]{};
    spa_ok=read(spa,0x0d,&spa_id,1) && spa_id==0x11 && read(spa,6,cfg,3) && cfg[0]==0x53 && cfg[1]==0x53 && (cfg[2]&7)==7;
    s.id=spa_id; s.present=spa_id==0x11; s.configured=spa_ok; return spa_ok;
}
void spa1_poll(DutSample &s) {
    const uint32_t now=AP_HAL::millis(); s.id=spa_id; s.present=spa_id==0x11; s.configured=spa_ok;
    if(spa_ok && now-spa_health>=1000) { spa_health=now; if(!spa1_check(s)) s.errors++; }
    if(!spa_ok || now-spa_next<10) return;
    spa_next=now; uint8_t status=0,b[6];
    if(!read(spa,8,&status,1)) { s.errors++; return; }
    if((status&0x30)!=0x30) return;
    if(!read(spa,0,b,6)) { s.errors++; return; }
    const float p=sign(uint32_t(b[0])<<16|uint32_t(b[1])<<8|b[2],24)/7864320.0f,t=sign(uint32_t(b[3])<<16|uint32_t(b[4])<<8|b[5],24)/7864320.0f;
    const float temp=coefficients[0]*0.5f+coefficients[1]*t;
    const float pressure=coefficients[2]+p*(coefficients[3]+p*(coefficients[6]+p*(coefficients[8]+p*coefficients[10])))+t*(coefficients[4]+p*(coefficients[5]+p*(coefficients[7]+p*coefficients[9])));
    if(!isfinite(temp) || !isfinite(pressure) || temp<-40 || temp>85 || pressure<10000 || pressure>130000) { s.errors++; return; }
    s.temperature=temp; s.pressure=pressure; s.count++; s.last_ms=now;
}
}
