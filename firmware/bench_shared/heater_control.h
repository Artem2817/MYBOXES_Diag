// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <stdint.h>
namespace bench {
// Existing automatic regulator target envelope; no higher power/temperature limits.
inline bool heater_target_valid(uint32_t centi) { return centi>=4000 && centi<=4500; }
}
