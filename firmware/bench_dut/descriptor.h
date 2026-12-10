#pragma once
#include <stdint.h>
struct DutDescriptor {
    uint8_t signature[8];
    uint32_t crc1, crc2, size, git_hash;
    uint8_t major, minor;
    uint16_t board_id;
    uint8_t reserved[8];
};
extern const DutDescriptor app_descriptor;
