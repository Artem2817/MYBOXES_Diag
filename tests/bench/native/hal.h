#pragma once
#include <stdint.h>
struct I2C_TypeDef { uint32_t ISR=0,ICR=0,RXDR=0,TXDR=0,CR1=0,OAR1=0,OAR2=0; };
inline bool fake_pads[3][16]{};
#define GPIOD 0
#define GPIOE 1
#define GPIOB 2
#define PAL_MODE_ALTERNATE(x) (x)
#define PAL_MODE_INPUT 0
#define PAL_MODE_INPUT_PULLDOWN 2
#define PAL_MODE_OUTPUT_PUSHPULL 1
inline void palSetPadMode(int,int,int) {}
inline void palWritePad(int p,int n,bool v) { fake_pads[p][n]=v; }
inline bool palReadPad(int p,int n) { return fake_pads[p][n]; }
inline void chSysLock() {}
inline void chSysUnlock() {}
#include "irq_registers.h"
