// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <stdint.h>
#ifndef MYBOX_DUT_PROFILE
#define MYBOX_DUT_PROFILE 1
#endif
namespace profile {
constexpr bool V1=MYBOX_DUT_PROFILE==0, VIB=MYBOX_DUT_PROFILE==2;
constexpr const char *NAME=V1?"v1":VIB?"v2_vib":"v2";
constexpr uint16_t BOARD_ID=V1?1478:VIB?1480:1479;
constexpr uint8_t IMUS=VIB?2:1, BAROS=VIB?2:1, OUTPUTS=V1?14:13;
constexpr bool HEATER=!V1;
constexpr uint8_t HEAT_IMU=VIB?1:0, BUZZER=V1?80:77;
constexpr uint8_t serial(uint8_t logical) { return V1?(logical==1?2:logical==2?1:logical):logical; }
}
