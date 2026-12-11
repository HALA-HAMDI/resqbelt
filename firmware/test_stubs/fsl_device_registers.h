/* Minimal stand-ins for the MCUXpresso SDK, ONLY to syntax-check the firmware on a PC (make -C firmware check). */
#pragma once
#include <stdint.h>
#include <stdbool.h>
typedef struct { volatile uint32_t PCR[32]; } PORT_Type;
typedef struct { volatile uint32_t PDOR, PSOR, PCOR, PTOR, PDIR, PDDR; } GPIO_Type;
typedef struct { uint32_t x; } CAN_Type; typedef struct { uint32_t x; } LPUART_Type;
extern PORT_Type P0, P1, P2, P3, P4; extern GPIO_Type G0, G1, G2, G3, G4; extern CAN_Type CAN0_inst; extern LPUART_Type LPUART0_inst;
#define PORT_BASE_PTRS {&P0, &P1, &P2, &P3, &P4}
#define GPIO_BASE_PTRS {&G0, &G1, &G2, &G3, &G4}
#define CAN0 (&CAN0_inst)
#define LPUART0 (&LPUART0_inst)
extern LPUART_Type LPUART2_inst;
#define LPUART2 (&LPUART2_inst)
#define PORT0 (&P0)
#define PORT2 (&P2)
#define GPIO0 (&G0)
#define GPIO2 (&G2)
#define PORT_PCR_ODE(x) ((uint32_t)(x) << 5)
#define PORT_PCR_MUX(x) ((uint32_t)(x) << 8)
#define PORT_PCR_IBE(x) ((uint32_t)(x) << 12)
#define PORT_PCR_PE(x) ((uint32_t)(x) << 1)
#define PORT_PCR_PS(x) ((uint32_t)(x) << 0)
#define CAN_ID_STD_SHIFT 18
typedef enum { SysTick_IRQn = -1, LPUART0_IRQn = 31 } IRQn_Type;
extern uint32_t SystemCoreClock;
uint32_t SysTick_Config(uint32_t ticks); void NVIC_SetPriority(IRQn_Type, uint32_t); void EnableIRQ(IRQn_Type);
#define SDK_ISR_EXIT_BARRIER
