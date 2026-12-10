// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <AP_HAL/AP_HAL.h>
#include <hal.h>

class PwmInput {
public:
    bool start(uint8_t channel);
    void stop();
    void edge(uint8_t pin, bool high, uint32_t now);
    uint8_t pin = 0;
    volatile uint32_t edges = 0, pulses = 0, periods = 0;
    volatile uint32_t width_sum = 0, period_sum = 0, min_width = UINT32_MAX, max_width = 0;
    volatile uint32_t min_period = UINT32_MAX, max_period = 0;
    volatile uint32_t rise = 0, previous_rise = 0;
};

struct Slave {
    I2C_TypeDef *regs = nullptr;
    volatile uint8_t memory[32]{};
    volatile uint8_t index = 0;
    volatile bool expect_index = true;
    volatile uint32_t addressed = 0, received = 0, transmitted = 0, errors = 0;
    void reset(uint32_t nonce);
    void irq();
};

extern Slave bench_i2c2, bench_i2c4;
void bench_i2c_start();
void bench_ppm_start(uint32_t nonce);
void bench_ppm_stop();
bool bench_ppm_running();
uint32_t bench_ppm_frames();
uint16_t bench_channel_value(uint32_t nonce, uint8_t channel);
