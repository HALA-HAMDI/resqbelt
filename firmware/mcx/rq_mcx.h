/* MCXA156 helpers shared by both FRDM boards: 1 ms time base, synced time, GPIO, software PWM, UART RX ring, CAN-FD.
 * Uses only the MCUXpresso SDK drivers fsl_lpuart + fsl_flexcan and direct PORT/GPIO registers. */
#ifndef RQ_MCX_H
#define RQ_MCX_H
#include <stdint.h>
#include <stdbool.h>
#include <stddef.h>
#include "fsl_device_registers.h"

/* ---- time ---- */
void     rq_tick_init(void);                 /* SysTick at RQ_TICK_HZ: 1 ms clock + software PWM */
uint32_t rq_ms(void);                        /* local ms since boot */
uint32_t rq_stamp(void);                     /* rq_ms() but never 0 (0 means "never seen"); never in the future */
uint32_t rq_now(void);                       /* synced time (laptop = master); valid only if rq_time_synced() */
bool     rq_time_synced(void);
void     rq_time_set(uint32_t master_ms);    /* called on a verified TIME_SYNC */
extern void (*volatile rq_tick_hook)(void);  /* optional: called in every 50 us tick (keep it very short) */

/* ---- GPIO (port 0..4) ---- */
void rq_pin_output(uint8_t port, uint8_t pin, bool level);
void rq_pin_input(uint8_t port, uint8_t pin, bool pullup);
void rq_pin_write(uint8_t port, uint8_t pin, bool level);
bool rq_pin_read(uint8_t port, uint8_t pin);

/* ---- software PWM on any GPIO (2 channels, 0..100 %, ~400 Hz) ---- */
void rq_pwm_attach(uint8_t ch, uint8_t port, uint8_t pin);
void rq_pwm_set(uint8_t ch, uint8_t duty_pct);

/* ---- UART on the MCU-Link virtual COM port (LPUART0) ---- */
void rq_uart_init(uint32_t baud);
bool rq_uart_getc(uint8_t *c);
void rq_uart_write(const uint8_t *d, size_t n);                    /* non-blocking (interrupt-driven TX ring) */
uint32_t rq_uart_tx_dropped(void);                                  /* messages dropped because the TX ring was full */
uint32_t rq_uart_dropped(void);                                     /* overruns + ring overflows */

/* ---- CAN-FD (FlexCAN0, 500 kbit/s nominal, 2 Mbit/s data, BRS on) ---- */
bool rq_can_init(uint32_t can_clk_hz);
bool rq_can_send(uint16_t id, const uint8_t *data, uint8_t len);       /* queued, non-blocking */
bool rq_can_poll(uint16_t *id, uint8_t *data, uint8_t *len);            /* true when a frame was received */
void rq_can_service(void);                                              /* call often: pushes the TX queue */
uint32_t rq_can_tx_dropped(void);
uint32_t rq_can_tx_stale(void);      /* frames thrown away because they waited > 40 ms (they would arrive LATE) */
uint32_t rq_can_tx_timeouts(void);   /* nobody acknowledged: bus cut or other node off -> queue flushed */
uint32_t rq_can_rx_overflow(void);   /* received frames overwritten before we read them */
void rq_can_errors(uint8_t *tx_err, uint8_t *rx_err);                  /* CAN error counters (high = wiring / termination problem) */
#endif
