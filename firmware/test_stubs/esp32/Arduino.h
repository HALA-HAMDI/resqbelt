/* Minimal Arduino-ESP32 stand-ins, ONLY for `make check` (syntax check on a PC). */
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>
#include <math.h>
#include <string>
#define IRAM_ATTR
#define HIGH 1
#define LOW 0
#define INPUT 0
#define OUTPUT 1
typedef int BaseType_t; typedef unsigned TickType_t; typedef void *TaskHandle_t; typedef void *QueueHandle_t;
#define pdTRUE 1
#define pdFALSE 0
#define pdMS_TO_TICKS(x) (x)
#define configMAX_PRIORITIES 25
#define portYIELD_FROM_ISR()
enum { ADC_11db = 3 };
struct SerialCls { void begin(int); void setRxBufferSize(size_t); size_t print(const char *); size_t println(const char *); int printf(const char *, ...) __attribute__((format(printf, 2, 3))); int available(); int read(); };
extern SerialCls Serial;
uint32_t millis(); void delay(uint32_t); int analogRead(int); void analogReadResolution(int); void analogSetPinAttenuation(int, int);
int digitalRead(int); void digitalWrite(int, int); void pinMode(int, int);
uint32_t ulTaskNotifyTake(BaseType_t, TickType_t); void vTaskNotifyGiveFromISR(TaskHandle_t, BaseType_t *);
QueueHandle_t xQueueCreate(unsigned, unsigned); BaseType_t xQueueSend(QueueHandle_t, const void *, TickType_t); BaseType_t xQueueReceive(QueueHandle_t, void *, TickType_t);
BaseType_t xTaskCreatePinnedToCore(void (*)(void *), const char *, uint32_t, void *, unsigned, TaskHandle_t *, int);
