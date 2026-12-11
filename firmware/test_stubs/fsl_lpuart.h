#pragma once
#include "fsl_common.h"
#include <stddef.h>
typedef struct { uint32_t baudRate_Bps; bool enableTx, enableRx; } lpuart_config_t;
enum { kLPUART_RxDataRegFullFlag = 1, kLPUART_RxOverrunFlag = 2, kLPUART_RxDataRegFullInterruptEnable = 4, kLPUART_RxOverrunInterruptEnable = 8, kLPUART_TxDataRegEmptyFlag = 16, kLPUART_TxDataRegEmptyInterruptEnable = 32 };
void LPUART_GetDefaultConfig(lpuart_config_t *); status_t LPUART_Init(LPUART_Type *, const lpuart_config_t *, uint32_t);
uint32_t LPUART_GetStatusFlags(LPUART_Type *); status_t LPUART_ClearStatusFlags(LPUART_Type *, uint32_t);
uint8_t LPUART_ReadByte(LPUART_Type *); void LPUART_EnableInterrupts(LPUART_Type *, uint32_t); void LPUART_DisableInterrupts(LPUART_Type *, uint32_t);
uint32_t LPUART_GetEnabledInterrupts(LPUART_Type *); void LPUART_WriteByte(LPUART_Type *, uint8_t);
status_t LPUART_WriteBlocking(LPUART_Type *, const uint8_t *, size_t);
