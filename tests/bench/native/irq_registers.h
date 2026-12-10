#pragma once
inline I2C_TypeDef fake_i2c2,fake_i2c4;
#define I2C2 (&fake_i2c2)
#define I2C4 (&fake_i2c4)
#define I2C_ISR_TXE 1U
#define I2C_ISR_TXIS 2U
#define I2C_ISR_RXNE 4U
#define I2C_ISR_ADDR 8U
#define I2C_ISR_NACKF 16U
#define I2C_ISR_STOPF 32U
#define I2C_ISR_BERR 256U
#define I2C_ISR_ARLO 512U
#define I2C_ISR_OVR 1024U
#define I2C_ISR_TIMEOUT 4096U
#define I2C_ISR_DIR 65536U
#define I2C_ICR_ADDRCF I2C_ISR_ADDR
#define I2C_ICR_NACKCF I2C_ISR_NACKF
#define I2C_ICR_STOPCF I2C_ISR_STOPF
#define I2C_CR1_PE 1U
#define I2C_CR1_ADDRIE 8U
#define I2C_CR1_RXIE 4U
#define I2C_CR1_TXIE 2U
#define I2C_CR1_NACKIE 16U
#define I2C_CR1_STOPIE 32U
#define I2C_CR1_ERRIE 128U
#define I2C_OAR1_OA1EN 32768U
#define PAL_STM32_OTYPE_OPENDRAIN 16
#define PAL_LOW 0
#define PAL_HIGH 1
inline void rccEnableI2C2(bool) {}
inline void rccEnableI2C4(bool) {}
inline void rccEnableTIM2(bool) {}
inline void nvicEnableVector(int,int) {}
inline void palSetPad(int p,int n) { palWritePad(p,n,true); }
inline void palClearPad(int p,int n) { palWritePad(p,n,false); }
struct FakeTimer { uint32_t DIER=0,CR1=0,PSC=0,ARR=0,EGR=0,SR=0; };
inline FakeTimer fake_timer;
#define TIM2 (&fake_timer)
#define STM32_TIMCLK1 240000000U
#define TIM_EGR_UG 1
#define TIM_DIER_UIE 1
#define TIM_CR1_CEN 1
#define STM32_I2C2_EVENT_NUMBER 0
#define STM32_I2C2_ERROR_NUMBER 1
#define STM32_I2C4_EVENT_NUMBER 2
#define STM32_I2C4_ERROR_NUMBER 3
#define STM32_TIM2_NUMBER 4
#define STM32_I2C2_EVENT_HANDLER fake_irq_i2c2_event
#define STM32_I2C2_ERROR_HANDLER fake_irq_i2c2_error
#define STM32_I2C4_EVENT_HANDLER fake_irq_i2c4_event
#define STM32_I2C4_ERROR_HANDLER fake_irq_i2c4_error
#define STM32_TIM2_HANDLER fake_irq_tim2
#define OSAL_IRQ_HANDLER(name) void name()
#define OSAL_IRQ_PROLOGUE()
#define OSAL_IRQ_EPILOGUE()
