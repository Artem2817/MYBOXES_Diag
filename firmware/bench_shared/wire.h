// SPDX-License-Identifier: GPL-3.0-or-later
// AI-assisted MBX3 transport. Shared by tester and future DUT agent.
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <stdlib.h>

namespace bench {
constexpr uint16_t MAX_PAYLOAD = 2048;
constexpr size_t HEADER_SIZE = 16;
inline uint32_t get32(const uint8_t *p) {
    return uint32_t(p[0]) | uint32_t(p[1]) << 8 | uint32_t(p[2]) << 16 | uint32_t(p[3]) << 24;
}
inline void put32(uint8_t *p, uint32_t value) {
    for (unsigned n = 0; n < 4; n++) { p[n] = value >> (8 * n); }
}
inline uint32_t crc32(const uint8_t *data, size_t size) {
    uint32_t crc = 0xffffffffU;
    while (size--) {
        crc ^= *data++;
        for (unsigned n = 0; n < 8; n++) { crc = (crc >> 1) ^ (0xedb88320U & (0U - (crc & 1U))); }
    }
    return ~crc;
}
inline size_t encode(uint8_t *out, uint8_t kind, uint32_t seq, uint32_t ms, const char *json) {
    const size_t size = strlen(json);
    if (size > MAX_PAYLOAD || kind < 1 || kind > 4) { return 0; }
    memcpy(out, "MBX3", 4); out[4] = 3; out[5] = kind;
    out[6] = size; out[7] = size >> 8;
    put32(out + 8, seq); put32(out + 12, ms);
    memcpy(out + HEADER_SIZE, json, size);
    put32(out + HEADER_SIZE + size, crc32(out, HEADER_SIZE + size));
    return HEADER_SIZE + size + 4;
}
struct Parser {
    uint8_t data[MAX_PAYLOAD + HEADER_SIZE + 5]{};
    size_t used = 0;
    uint32_t last_ms = 0, errors = 0;
    void shift() { if (used) { memmove(data, data + 1, --used); } }
    bool feed(uint8_t byte, uint32_t now) {
        if (used && uint32_t(now - last_ms) > 250) { used = 0; errors++; }
        last_ms = now;
        if (used == sizeof(data)) { shift(); errors++; }
        data[used++] = byte;
        return scan();
    }
    bool scan() {
        while (used >= 4) {
            if (memcmp(data, "MBX3", 4)) { shift(); continue; }
            if (used < HEADER_SIZE) { return false; }
            const size_t size = data[6] | uint16_t(data[7]) << 8;
            if (data[4] != 3 || data[5] < 1 || data[5] > 4 || size > MAX_PAYLOAD) { shift(); errors++; continue; }
            if (used < HEADER_SIZE + size + 4) { return false; }
            if (crc32(data, HEADER_SIZE + size) != get32(data + HEADER_SIZE + size)) { shift(); errors++; continue; }
            data[HEADER_SIZE + size] = 0;
            return true;
        }
        return false;
    }
    const char *payload() const { return reinterpret_cast<const char *>(data + HEADER_SIZE); }
    uint8_t kind() const { return data[5]; }
    bool consume() {
        const size_t size = HEADER_SIZE + (data[6] | uint16_t(data[7]) << 8) + 4;
        if (size > used) { used = 0; return false; }
        used -= size;
        memmove(data, data+size, used);
        return scan();
    }
};

// Flat commands only. No dynamic allocation, escaped keys, duplicate keys or unknown fields.
struct Command {
    uint32_t id = 0, port = 0, nonce = 0, baud = 115200, duration_ms = 1000, channel = 0, target_centi = UINT32_MAX;
    char op[24]{}, test[48]{}, profile[16]{}, answer[12]{};
    static void ws(const char *&p) { while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n') { p++; } }
    static bool text(const char *&p, char *out, size_t cap) {
        if (*p++ != '"') { return false; }
        size_t size = 0;
        while (*p && *p != '"') {
            if (*p == '\\' || uint8_t(*p) < 32 || size + 1 >= cap) { return false; }
            out[size++] = *p++;
        }
        out[size] = 0;
        if (*p != '"') { return false; }
        p++; return true;
    }
    bool parse(const char *p) {
        ws(p); if (*p++ != '{') { return false; }
        uint32_t seen = 0;
        for (unsigned n = 0; n < 16; n++) {
            ws(p);
            if (*p == '}') { p++; ws(p); return !*p && (seen & 3) == 3 && id != 0; }
            char key[24]{}, value[64]{};
            if (!text(p, key, sizeof(key))) { return false; }
            ws(p); if (*p++ != ':') { return false; } ws(p);
            unsigned bit = 0;
            const char *keys[] = {"id","op","test","profile","port","nonce","baud","duration_ms","channel","answer","target_centi"};
            for (unsigned i = 0; i < 11; i++) { if (!strcmp(key, keys[i])) { bit = 1U << i; break; } }
            if (!bit || (seen & bit)) { return false; }
            seen |= bit;
            const bool string = *p == '"';
            if (string) {
                if (!text(p, value, sizeof(value))) { return false; }
                char *dest = bit == 2 ? op : bit == 4 ? test : bit == 8 ? profile : bit == 512 ? answer : nullptr;
                const size_t cap = bit == 2 ? sizeof(op) : bit == 4 ? sizeof(test) : bit == 8 ? sizeof(profile) : sizeof(answer);
                if (!dest || strlen(value) >= cap) { return false; }
                strcpy(dest, value);
            } else {
                uint64_t value_n = 0; unsigned digits = 0;
                if (*p == '0' && p[1] >= '0' && p[1] <= '9') { return false; }
                while (*p >= '0' && *p <= '9') {
                    value_n = value_n * 10 + (*p++ - '0'); digits++;
                    if (digits > 10 || value_n > UINT32_MAX) { return false; }
                }
                if (!digits || bit == 2 || bit == 4 || bit == 8 || bit == 512) { return false; }
                if (bit == 1) { id = value_n; } else if (bit == 16) { port = value_n; }
                else if (bit == 32) { nonce = value_n; } else if (bit == 64) { baud = value_n; }
                else if (bit == 128) { duration_ms = value_n; } else if (bit == 256) { channel = value_n; } else if (bit == 1024) { target_centi = value_n; }
            }
            ws(p); if (*p == ',') { p++; ws(p); if (*p == '}') { return false; } continue; }
            if (*p != '}') { return false; }
        }
        return false;
    }
};

// Fixed challenge: distinct directions prevent a TX/RX jumper passing as a DUT.
inline void uart_pattern(uint8_t out[64], uint32_t nonce, uint8_t port, uint8_t direction) {
    memcpy(out, "MBUT", 4); put32(out + 4, nonce); out[8] = port; out[9] = direction;
    for (unsigned i = 10; i < 60; i++) { out[i] = uint8_t((nonce >> ((i % 4) * 8)) ^ (i * 37U) ^ direction ^ port); }
    put32(out + 60, crc32(out, 60));
}
inline uint16_t pwm_width(uint32_t nonce, uint8_t channel) {
    return 1000 + ((nonce * 53U + channel * 17U) % 1000U);
}
inline uint32_t pwm_second_nonce(uint32_t first) { return first ^ 0x80000000U; }
inline uint16_t ppm_channel(uint32_t nonce, uint8_t channel) {
    return 1100 + ((nonce + channel * 83U) % 700U);
}
inline uint32_t ppm_values_crc(uint32_t nonce) {
    uint8_t values[16];
    for (unsigned i = 0; i < 8; i++) {
        const uint16_t value = ppm_channel(nonce, i);
        values[2*i] = value; values[2*i+1] = value >> 8;
    }
    return crc32(values, sizeof(values));
}
}
