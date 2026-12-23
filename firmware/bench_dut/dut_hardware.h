// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <stdint.h>
#include <atomic>

struct DutSample {
    bool present=false, configured=false;
    uint8_t id=0;
    uint32_t count=0, last_ms=0, errors=0;
    float accel[3]{}, gyro[3]{}, temperature=0, pressure=0;
};

struct I2cTrace {
    const char *stage = "idle_levels";
    bool scl = false, sda = false;
};

class DutHardware {
public:
    DutSample imu, baro, imu_secondary, baro_secondary;
    DutSample &imu_at(uint8_t i) { return i?imu_secondary:imu; }
    DutSample &baro_at(uint8_t i) { return i?baro_secondary:baro; }
    DutSample &heat_sample();
    bool initialized=false;
    uint16_t rc[8]{};
    uint32_t rc_frames=0, rc_last_ms=0;
    uint8_t rc_channels=0;
    float adc[4]{};
    float adc_raw[4]{};
    uint32_t adc_count=0, adc_ms=0;
    float heat_target=40, heat_output=0;
    volatile uint16_t heat_fault=0;
    uint16_t osd_fault=0;
    bool begin();
    void poll();
    void guard();
    void heartbeat();
    bool take_guard_trip();
    void stop();
    bool pwm(uint8_t channel, uint16_t width, uint32_t duration);
    void indicator(uint8_t pin, uint32_t duration);
    bool safety_pressed();
    bool heater(bool manual, uint32_t duration, bool target_control=false);
    bool heater_target_control() const { return heating && controlled_heat; }
    bool heater_active() const { return heating; }
    bool heater_is_off();
    bool imu_check(uint8_t index=0);
    bool baro_check(uint8_t index=0);
    bool start_selftest(uint8_t index=0);
    bool start_sd(uint32_t nonce);
    // Worker completion is transferred to the main loop; no worker writes to the serial port.
    bool job_result(uint16_t &code, uint32_t &evidence);
    bool job_busy();
    void cancel_job();
    uint16_t i2c_exchange(bool gps2, uint32_t nonce, I2cTrace &trace);
    bool can_prepare(uint8_t channel, uint32_t baud);
    uint16_t can_echo(uint8_t channel, uint32_t nonce);
    bool can_evidence(uint8_t channel, uint32_t &received, uint32_t &confirmed);
    bool osd_register();
    bool osd_pattern(uint32_t nonce);
    bool flash_check(uint32_t &bytes);
    bool ram_check();
private:
    void stop_outputs();
    volatile uint32_t lease=0, until=0;
    volatile bool armed=false, heating=false;
    volatile int8_t pwm_channel=-1;
    volatile uint8_t indicator_pin=0;
    volatile uint32_t thermal_ms=0;
    volatile float thermal_c=0, heat_duty=0;
    bool manual_heat=false;
    volatile bool controlled_heat=false;
    uint32_t heat_started=0, heater_updated=0;
    float heat_integral=0;
};
