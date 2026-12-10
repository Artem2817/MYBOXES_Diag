// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>

namespace bench {
// Bounded top-level JSON reader for peer replies. Nested values are skipped.
class Fields {
public:
    struct Field { const char *key; size_t key_size; const char *value; size_t size; };
    Field fields[32]{};
    unsigned count = 0;
    static void ws(const char *&p) { while (*p == ' ' || *p == '\n' || *p == '\r' || *p == '\t') { p++; } }
    static bool string_end(const char *&p) {
        if (*p++ != '"') { return false; }
        while (*p && *p != '"') {
            if (uint8_t(*p) < 32) { return false; }
            if (*p == '\\') { p++; if (!*p) { return false; } }
            p++;
        }
        if (!*p) { return false; }
        p++; return true;
    }
    static bool value_end(const char *&p, unsigned depth = 0) {
        if (depth > 8) { return false; }
        if (*p == '"') { return string_end(p); }
        if (*p == '[' || *p == '{') {
            const char close = *p++ == '[' ? ']' : '}';
            while (*p && *p != close) {
                ws(p);
                if (*p == ',' || *p == ':') { p++; continue; }
                if (*p == close) { break; }
                if (!value_end(p, depth + 1)) { return false; }
            }
            if (*p != close) { return false; }
            p++; return true;
        }
        const char *start = p;
        while (*p && *p != ',' && *p != '}' && *p != ']' && *p != ' ' && *p != '\r' && *p != '\n') { p++; }
        return p > start;
    }
    bool parse(const char *p) {
        count = 0; ws(p); if (*p++ != '{') { return false; }
        ws(p);
        if (*p == '}') { p++; ws(p); return !*p; }
        while (count < 32) {
            ws(p); const char *key = p;
            if (!string_end(p)) { return false; }
            const size_t key_size = p - key - 2;
            key++;
            for (unsigned i = 0; i < count; i++) {
                if (fields[i].key_size == key_size && !memcmp(fields[i].key, key, key_size)) { return false; }
            }
            ws(p); if (*p++ != ':') { return false; } ws(p);
            const char *value = p;
            if (!value_end(p)) { return false; }
            fields[count++] = {key, key_size, value, size_t(p - value)};
            ws(p);
            if (*p == '}') { p++; ws(p); return !*p; }
            if (*p++ != ',') { return false; }
            ws(p); if (*p == '}') { return false; }
        }
        return false;
    }
    const Field *find(const char *key) const {
        for (unsigned i = 0; i < count; i++) {
            if (fields[i].key_size == strlen(key) && !memcmp(fields[i].key, key, fields[i].key_size)) { return &fields[i]; }
        }
        return nullptr;
    }
    bool text(const char *key, char *dest, size_t cap) const {
        const Field *f = find(key);
        if (!f || f->size < 2 || f->value[0] != '"' || f->value[f->size-1] != '"' || f->size - 2 >= cap) { return false; }
        for (size_t i = 1; i + 1 < f->size; i++) { if (f->value[i] == '\\' || uint8_t(f->value[i]) < 32) { return false; } }
        memcpy(dest, f->value + 1, f->size - 2); dest[f->size - 2] = 0; return true;
    }
    bool uint32(const char *key, uint32_t &out) const {
        const Field *f = find(key);
        if (!f || !f->size || f->size > 10 || (f->size > 1 && f->value[0] == '0')) { return false; }
        uint64_t value = 0;
        for (size_t i = 0; i < f->size; i++) {
            if (f->value[i] < '0' || f->value[i] > '9') { return false; }
            value = value * 10 + (f->value[i] - '0');
        }
        if (value > UINT32_MAX) { return false; }
        out = uint32_t(value); return true;
    }
    uint32_t number(const char *key, uint32_t fallback = 0) const {
        uint32_t value; return uint32(key, value) ? value : fallback;
    }
    bool truth(const char *key) const {
        const Field *f = find(key); return f && f->size == 4 && !memcmp(f->value, "true", 4);
    }
};
}
