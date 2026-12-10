// SPDX-License-Identifier: GPL-3.0-or-later
// Tester owns these GPIO/IRQ resources. No AP_HAL I2C master or RC output driver.
#include "hardware.h"
#include "wire.h"
extern const AP_HAL::HAL &hal;

bool PwmInput::start(uint8_t channel) {
    stop();
    if (channel < 1 || channel > 13) { return false; }
    pin = 49 + channel;
    edges = pulses = periods = width_sum = period_sum = max_width = rise = previous_rise = 0;
    min_width = min_period = UINT32_MAX; max_period = 0;
    hal.gpio->pinMode(pin, HAL_GPIO_INPUT);
    if (!hal.gpio->attach_interrupt(pin, FUNCTOR_BIND_MEMBER(&PwmInput::edge, void, uint8_t, bool, uint32_t), AP_HAL::GPIO::INTERRUPT_BOTH)) {
        pin = 0; return false;
    }
    return true;
}

void PwmInput::stop() {
    if (pin) { hal.gpio->detach_interrupt(pin); pin = 0; }
}

void PwmInput::edge(uint8_t unused_pin, bool high, uint32_t now) {
    (void)unused_pin;
    edges++;
    if (high) {
        if (previous_rise) {
            const uint32_t duration = now - previous_rise;
            period_sum += duration; periods++;
            if (duration < min_period) { min_period = duration; }
            if (duration > max_period) { max_period = duration; }
        }
        rise = previous_rise = now;
    } else if (rise) {
        const uint32_t width = now - rise;
        rise = 0;
        width_sum += width; pulses++;
        if (width < min_width) { min_width = width; }
        if (width > max_width) { max_width = width; }
    }
}

Slave bench_i2c2, bench_i2c4;

void Slave::reset(uint32_t nonce) {
    chSysLock();
    for (unsigned i = 0; i < 32; i++) { memory[i] = 0; }
    memory[0] = 0xa5; memory[1] = 3;
    for (unsigned i = 0; i < 4; i++) { memory[4 + i] = nonce >> (8 * i); }
    addressed = received = transmitted = errors = 0;
    index = 0; expect_index = true;
    chSysUnlock();
}

void Slave::irq() {
    if (!regs) { return; }
    const uint32_t status = regs->ISR;
    const uint32_t error_bits = status & (I2C_ISR_BERR | I2C_ISR_ARLO | I2C_ISR_OVR | I2C_ISR_TIMEOUT);
    const bool ending = (status & (I2C_ISR_NACKF | I2C_ISR_STOPF)) || error_bits;
    if (status & I2C_ISR_ADDR) {
        addressed++;
        if (!(status & I2C_ISR_DIR)) { expect_index = true; }
        else { regs->ISR = I2C_ISR_TXE; } // RM0433: flush prefetched data before a new read.
        regs->ICR = I2C_ICR_ADDRCF;
    }
    if (status & I2C_ISR_RXNE) {
        const uint8_t value = regs->RXDR;
        received++;
        if (expect_index) { index = value & 31; expect_index = false; }
        else { memory[index++ & 31] = value; }
    }
    if ((status & I2C_ISR_TXIS) && !ending) { regs->TXDR = memory[index++ & 31]; transmitted++; }
    if (ending) { regs->ISR = I2C_ISR_TXE; }
    if (status & I2C_ISR_NACKF) { regs->ICR = I2C_ICR_NACKCF; }
    if (status & I2C_ISR_STOPF) { regs->ICR = I2C_ICR_STOPCF; expect_index = true; }
    if (error_bits) { errors++; regs->ICR = error_bits; }
}

static void start_slave(Slave &slave, I2C_TypeDef *regs) {
    slave.regs = regs;
    regs->CR1 = 0;
    regs->OAR1 = (0x42U << 1) | I2C_OAR1_OA1EN;
    regs->OAR2 = 0;
    regs->ICR = 0x3f38U;
    regs->CR1 = I2C_CR1_PE | I2C_CR1_ADDRIE | I2C_CR1_RXIE | I2C_CR1_TXIE |
                I2C_CR1_NACKIE | I2C_CR1_STOPIE | I2C_CR1_ERRIE;
}

void bench_i2c_start() {
    rccEnableI2C2(true);
    rccEnableI2C4(true);
    palSetPadMode(GPIOB, 10, PAL_MODE_ALTERNATE(4) | PAL_STM32_OTYPE_OPENDRAIN);
    palSetPadMode(GPIOB, 11, PAL_MODE_ALTERNATE(4) | PAL_STM32_OTYPE_OPENDRAIN);
    palSetPadMode(GPIOD, 12, PAL_MODE_ALTERNATE(4) | PAL_STM32_OTYPE_OPENDRAIN);
    palSetPadMode(GPIOB, 9, PAL_MODE_ALTERNATE(6) | PAL_STM32_OTYPE_OPENDRAIN);
    start_slave(bench_i2c2, I2C2);
    start_slave(bench_i2c4, I2C4);
    nvicEnableVector(STM32_I2C2_EVENT_NUMBER, 6);
    nvicEnableVector(STM32_I2C2_ERROR_NUMBER, 6);
    nvicEnableVector(STM32_I2C4_EVENT_NUMBER, 6);
    nvicEnableVector(STM32_I2C4_ERROR_NUMBER, 6);
}

static volatile bool ppm_running = false;
static volatile unsigned ppm_index = 0;
static volatile uint32_t ppm_frames = 0;
static uint16_t ppm_segments[18];
bool bench_ppm_running() { return ppm_running; }
uint32_t bench_ppm_frames() { return ppm_frames; }

uint16_t bench_channel_value(uint32_t nonce, uint8_t channel) {
    return bench::ppm_channel(nonce, channel);
}

void bench_ppm_stop() {
    ppm_running = false;
    TIM2->DIER = 0; TIM2->CR1 = 0;
    palClearPad(GPIOB, 3);
}

void bench_ppm_start(uint32_t nonce) {
    bench_ppm_stop();
    uint32_t sum = 0;
    for (unsigned n = 0; n < 8; n++) {
        const uint16_t value = bench_channel_value(nonce, n);
        ppm_segments[n * 2] = 300;
        ppm_segments[n * 2 + 1] = value - 300;
        sum += value;
    }
    ppm_segments[16] = 300;
    ppm_segments[17] = 20000 - sum - 300;
    palSetPadMode(GPIOB, 3, PAL_MODE_OUTPUT_PUSHPULL);
    rccEnableTIM2(true);
    TIM2->CR1 = 0;
    TIM2->PSC = STM32_TIMCLK1 / 1000000U - 1;
    TIM2->ARR = ppm_segments[0] - 1;
    TIM2->EGR = TIM_EGR_UG;
    TIM2->SR = 0;
    ppm_index = 0; ppm_frames = 0; ppm_running = true;
    palSetPad(GPIOB, 3);
    TIM2->DIER = TIM_DIER_UIE;
    nvicEnableVector(STM32_TIM2_NUMBER, 6);
    TIM2->CR1 = TIM_CR1_CEN;
}

extern "C" {
void STM32_I2C2_EVENT_HANDLER(void);
void STM32_I2C2_ERROR_HANDLER(void);
void STM32_I2C4_EVENT_HANDLER(void);
void STM32_I2C4_ERROR_HANDLER(void);
void STM32_TIM2_HANDLER(void);
OSAL_IRQ_HANDLER(STM32_I2C2_EVENT_HANDLER) {
    OSAL_IRQ_PROLOGUE(); bench_i2c2.irq(); OSAL_IRQ_EPILOGUE();
}
OSAL_IRQ_HANDLER(STM32_I2C2_ERROR_HANDLER) {
    OSAL_IRQ_PROLOGUE(); bench_i2c2.irq(); OSAL_IRQ_EPILOGUE();
}
OSAL_IRQ_HANDLER(STM32_I2C4_EVENT_HANDLER) {
    OSAL_IRQ_PROLOGUE(); bench_i2c4.irq(); OSAL_IRQ_EPILOGUE();
}
OSAL_IRQ_HANDLER(STM32_I2C4_ERROR_HANDLER) {
    OSAL_IRQ_PROLOGUE(); bench_i2c4.irq(); OSAL_IRQ_EPILOGUE();
}
OSAL_IRQ_HANDLER(STM32_TIM2_HANDLER) {
    OSAL_IRQ_PROLOGUE();
    TIM2->SR = 0;
    if (ppm_running) {
        ppm_index = (ppm_index + 1) % 18;
        if (!ppm_index) { ppm_frames++; }
        palWritePad(GPIOB, 3, (ppm_index & 1) ? PAL_LOW : PAL_HIGH);
        TIM2->ARR = ppm_segments[ppm_index] - 1;
    }
    OSAL_IRQ_EPILOGUE();
}
}
