// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
// The entire linker-reserved 8 KiB section is non-cacheable through MPU region 4.
// CPU cache alignment alone is not used as a coherence mechanism.
#define SEGGER_RTT_SECTION ".bench_rtt.cb"
#define SEGGER_RTT_BUFFER_SECTION ".bench_rtt.buffers"
#define SEGGER_RTT_MAX_NUM_UP_BUFFERS 1
#define SEGGER_RTT_MAX_NUM_DOWN_BUFFERS 1
#define BUFFER_SIZE_UP 4096
#define BUFFER_SIZE_DOWN 16
#define RTT_USE_ASM 0
#define SEGGER_RTT_MODE_DEFAULT SEGGER_RTT_MODE_NO_BLOCK_SKIP
