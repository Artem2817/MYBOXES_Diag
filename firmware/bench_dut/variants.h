// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "dut_hardware.h"
namespace variants {
bool imu88_begin();
bool imu88_check(DutSample &s);
void imu88_poll(DutSample &s);
uint16_t imu88_selftest(uint32_t &evidence);
bool imu70_begin();
bool imu70_check(DutSample &s);
void imu70_poll(DutSample &s);
uint16_t imu70_selftest(uint32_t &evidence);
bool ms_begin();
bool ms_check(DutSample &s);
void ms_poll(DutSample &s);
bool spa1_begin();
bool spa1_check(DutSample &s);
void spa1_poll(DutSample &s);
}
