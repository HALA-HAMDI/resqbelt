#include <stdint.h>
#pragma once
typedef enum { kCLOCK_GatePORT0, kCLOCK_GatePORT1, kCLOCK_GatePORT2, kCLOCK_GatePORT3, kCLOCK_GatePORT4,
  kCLOCK_GateGPIO0, kCLOCK_GateGPIO1, kCLOCK_GateGPIO2, kCLOCK_GateGPIO3, kCLOCK_GateGPIO4 } clock_ip_name_t;
void CLOCK_EnableClock(clock_ip_name_t);
typedef enum { kCLOCK_DivLPUART2 } clock_div_name_t;
typedef enum { kFRO12M_to_LPUART2 } clock_attach_id_t;
void CLOCK_SetClockDiv(clock_div_name_t, uint32_t); void CLOCK_AttachClk(clock_attach_id_t); uint32_t CLOCK_GetLpuartClkFreq(uint32_t);
