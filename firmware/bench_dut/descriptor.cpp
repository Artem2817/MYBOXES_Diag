// SPDX-License-Identifier: GPL-3.0-or-later
#include <AP_HAL/AP_HAL.h>
#include "descriptor.h"
static_assert(sizeof(DutDescriptor)==36, "Bootloader descriptor layout");
extern const DutDescriptor app_descriptor __attribute__((section(".app_descriptor"),used)) = {
    {0x40,0xa2,0xe4,0xf1,0x64,0x68,0x91,0x06},0,0,0,0,0,3,APJ_BOARD_ID,
    {0xff,0xff,0xff,0xff,0xff,0xff,0xff,0xff}
};
