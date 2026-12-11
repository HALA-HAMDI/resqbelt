/* Adafruit SH110X stand-in, ONLY for `make check` (syntax check on a PC). */
#pragma once
#include "Arduino.h"
#include "Wire.h"
#define SH110X_WHITE 1
#define SH110X_BLACK 0
struct Adafruit_SH1106G {
    Adafruit_SH1106G(uint16_t, uint16_t, TwoWire *, int8_t);
    bool begin(uint8_t, bool); void clearDisplay(); void display(); void setTextSize(uint8_t); void setTextColor(uint16_t);
    void setCursor(int16_t, int16_t); size_t print(const char *); int printf(const char *, ...) __attribute__((format(printf, 2, 3)));
    void fillRect(int16_t, int16_t, int16_t, int16_t, uint16_t); void drawRect(int16_t, int16_t, int16_t, int16_t, uint16_t);
    void setContrast(uint8_t);
};
