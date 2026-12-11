#pragma once
#include <stdint.h>
struct Preferences { bool begin(const char *, bool); uint32_t getUInt(const char *, uint32_t); size_t putUInt(const char *, uint32_t); };
