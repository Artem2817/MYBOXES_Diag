// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <stdint.h>
namespace bench {
// Owner-approved manual target envelope. Automatic test limits remain separate.
inline bool heater_target_valid(uint32_t centi) { return centi>=4000 && centi<=6000; }
}
