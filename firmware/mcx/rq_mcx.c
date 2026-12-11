#include "rq_mcx.h"
#include <string.h>
#include "fsl_common.h"
#include "fsl_clock.h"
#include "fsl_reset.h"
#include "fsl_lpuart.h"
#include "fsl_flexcan.h"
#include "board.h"
#include "rq_canfd.h"

#define RQ_TICK_HZ 20000u            /* 50 us tick: 1 ms = 20 ticks; PWM period = 50 ticks (400 Hz, 2 % steps) */
#define PWM_STEPS 50u

/* ================================================================ time */
static volatile uint32_t s_ticks, s_ms;
static volatile int32_t s_offset;
static volatile bool s_synced;

typedef struct { GPIO_Type *gpio; uint32_t mask; uint8_t duty; } pwm_ch_t;
static pwm_ch_t s_pwm[2];

void (*volatile rq_tick_hook)(void);

void SysTick_Handler(void) {
    uint32_t t = ++s_ticks;
    if (rq_tick_hook) rq_tick_hook();
    if ((t % (RQ_TICK_HZ / 1000u)) == 0u) s_ms++;
    uint32_t phase = t % PWM_STEPS;
    for (int i = 0; i < 2; i++) {
        pwm_ch_t *c = &s_pwm[i];
        if (!c->gpio) continue;
        if (phase < (uint32_t)c->duty * PWM_STEPS / 100u) c->gpio->PSOR = c->mask; else c->gpio->PCOR = c->mask;
    }
}

void rq_tick_init(void) { SysTick_Config(SystemCoreClock / RQ_TICK_HZ); NVIC_SetPriority(SysTick_IRQn, 1); }
uint32_t rq_ms(void) { return s_ms; }
uint32_t rq_stamp(void) { uint32_t t = s_ms; return t ? t : 1u; }   /* s_ms is 0 only during the first ms after boot */
uint32_t rq_now(void) { return s_ms + (uint32_t)s_offset; }
bool rq_time_synced(void) { return s_synced; }
void rq_time_set(uint32_t master_ms) { s_offset = (int32_t)(master_ms - s_ms); s_synced = true; }

/* ================================================================ GPIO (direct registers) */
static PORT_Type *const PORTS[] = PORT_BASE_PTRS;
static GPIO_Type *const GPIOS[] = GPIO_BASE_PTRS;

static void port_clock(uint8_t port) {
    static const clock_ip_name_t pc[] = {kCLOCK_GatePORT0, kCLOCK_GatePORT1, kCLOCK_GatePORT2, kCLOCK_GatePORT3, kCLOCK_GatePORT4};
    static const clock_ip_name_t gc[] = {kCLOCK_GateGPIO0, kCLOCK_GateGPIO1, kCLOCK_GateGPIO2, kCLOCK_GateGPIO3, kCLOCK_GateGPIO4};
    static const reset_ip_name_t pr[] = {kPORT0_RST_SHIFT_RSTn, kPORT1_RST_SHIFT_RSTn, kPORT2_RST_SHIFT_RSTn, kPORT3_RST_SHIFT_RSTn, kPORT4_RST_SHIFT_RSTn};
    static const reset_ip_name_t gr[] = {kGPIO0_RST_SHIFT_RSTn, kGPIO1_RST_SHIFT_RSTn, kGPIO2_RST_SHIFT_RSTn, kGPIO3_RST_SHIFT_RSTn, kGPIO4_RST_SHIFT_RSTn};
    CLOCK_EnableClock(pc[port]); CLOCK_EnableClock(gc[port]);
    RESET_ReleasePeripheralReset(pr[port]); RESET_ReleasePeripheralReset(gr[port]);
}

void rq_pin_output(uint8_t port, uint8_t pin, bool level) {
    port_clock(port);
    PORTS[port]->PCR[pin] = PORT_PCR_MUX(0) | PORT_PCR_IBE(1);         /* GPIO function, input buffer on */
    rq_pin_write(port, pin, level);
    GPIOS[port]->PDDR |= (1u << pin);
}
void rq_pin_input(uint8_t port, uint8_t pin, bool pullup) {
    port_clock(port);
    PORTS[port]->PCR[pin] = PORT_PCR_MUX(0) | PORT_PCR_IBE(1) | (pullup ? (PORT_PCR_PE(1) | PORT_PCR_PS(1)) : 0u);
    GPIOS[port]->PDDR &= ~(1u << pin);
}
void rq_pin_write(uint8_t port, uint8_t pin, bool level) {
    if (level) GPIOS[port]->PSOR = (1u << pin); else GPIOS[port]->PCOR = (1u << pin);
}
bool rq_pin_read(uint8_t port, uint8_t pin) { return (GPIOS[port]->PDIR >> pin) & 1u; }

void rq_pwm_attach(uint8_t ch, uint8_t port, uint8_t pin) {
    rq_pin_output(port, pin, false);
    s_pwm[ch].mask = 1u << pin; s_pwm[ch].duty = 0; s_pwm[ch].gpio = GPIOS[port];
}
void rq_pwm_set(uint8_t ch, uint8_t duty_pct) { s_pwm[ch].duty = duty_pct > 100 ? 100 : duty_pct; }

/* ================================================================ UART (LPUART0 = MCU-Link VCOM) */
#define UART_RING 1024u
static volatile uint8_t s_ring[UART_RING];
static volatile uint32_t s_head, s_tail, s_uart_drop;

#define UART_TX_RING 2048u
static volatile uint8_t s_txr[UART_TX_RING];
static volatile uint32_t s_txr_head, s_txr_tail, s_uart_tx_drop;

void LPUART0_IRQHandler(void) {
    uint32_t f = LPUART_GetStatusFlags(LPUART0);
    if (f & kLPUART_RxOverrunFlag) { LPUART_ClearStatusFlags(LPUART0, kLPUART_RxOverrunFlag); s_uart_drop++; }
    while (LPUART_GetStatusFlags(LPUART0) & kLPUART_RxDataRegFullFlag) {
        uint8_t b = LPUART_ReadByte(LPUART0);
        uint32_t n = (s_head + 1u) % UART_RING;
        if (n != s_tail) { s_ring[s_head] = b; s_head = n; } else s_uart_drop++;
    }
    /* transmit side: feed the UART from the TX ring; stop the interrupt when the ring is empty */
    if (LPUART_GetEnabledInterrupts(LPUART0) & kLPUART_TxDataRegEmptyInterruptEnable) {
        while ((LPUART_GetStatusFlags(LPUART0) & kLPUART_TxDataRegEmptyFlag) && s_txr_tail != s_txr_head) {
            LPUART_WriteByte(LPUART0, s_txr[s_txr_tail]);
            s_txr_tail = (s_txr_tail + 1u) % UART_TX_RING;
        }
        if (s_txr_tail == s_txr_head) LPUART_DisableInterrupts(LPUART0, kLPUART_TxDataRegEmptyInterruptEnable);
    }
    SDK_ISR_EXIT_BARRIER;
}

void rq_uart_init(uint32_t baud) {
    lpuart_config_t c;
    LPUART_GetDefaultConfig(&c);
    c.baudRate_Bps = baud; c.enableTx = true; c.enableRx = true;
    LPUART_Init(LPUART0, &c, BOARD_DEBUG_UART_CLK_FREQ);     /* clock + pins were set up by BOARD_InitHardware() */
    LPUART_EnableInterrupts(LPUART0, kLPUART_RxDataRegFullInterruptEnable | kLPUART_RxOverrunInterruptEnable);
    NVIC_SetPriority(LPUART0_IRQn, 2);
    EnableIRQ(LPUART0_IRQn);
}
bool rq_uart_getc(uint8_t *c) {
    if (s_tail == s_head) return false;
    *c = s_ring[s_tail]; s_tail = (s_tail + 1u) % UART_RING;
    return true;
}
/* Non-blocking: copies into the TX ring and returns at once (the main loop never waits for the slow UART).
 * If the ring is full the whole message is dropped (counted) rather than half-sent. */
void rq_uart_write(const uint8_t *d, size_t n) {
    uint32_t used = (s_txr_head + UART_TX_RING - s_txr_tail) % UART_TX_RING;
    if (n > UART_TX_RING - 1u - used) { s_uart_tx_drop++; return; }
    uint32_t h = s_txr_head;
    for (size_t i = 0; i < n; i++) { s_txr[h] = d[i]; h = (h + 1u) % UART_TX_RING; }
    s_txr_head = h;
    LPUART_EnableInterrupts(LPUART0, kLPUART_TxDataRegEmptyInterruptEnable);
}
uint32_t rq_uart_tx_dropped(void) { return s_uart_tx_drop; }
uint32_t rq_uart_dropped(void) { return s_uart_drop; }

/* ================================================================ CAN-FD (FlexCAN0) */
#define RX_MB_FIRST 0u
#define RX_MB_COUNT 6u      /* MB 0..5 receive, MB 6 transmits */
#define TX_MB       6u
#define TXQ         16u
#define TX_TIMEOUT_MS 20u

#define TX_MAX_AGE_MS 40u          /* a frame that waited longer is thrown away: it would only arrive LATE */
typedef struct { uint16_t id; uint8_t len; uint32_t t_ms; uint8_t data[64]; } txq_item_t;
static txq_item_t s_txq[TXQ];
static uint32_t s_txh, s_txt, s_tx_dropped, s_tx_started, s_tx_stale, s_tx_timeouts, s_rx_overflow;
static bool s_tx_busy;

static void words_from_bytes(uint32_t *w, const uint8_t *b, uint8_t len) {  /* FlexCAN: byte 0 is the MSB of word 0 */
    uint8_t padded[64] = {0};
    memcpy(padded, b, len);
    for (uint8_t i = 0; i < (len + 3u) / 4u; i++)
        w[i] = ((uint32_t)padded[4 * i] << 24) | ((uint32_t)padded[4 * i + 1] << 16) | ((uint32_t)padded[4 * i + 2] << 8) | padded[4 * i + 3];
}
static void bytes_from_words(uint8_t *b, const uint32_t *w, uint8_t len) {
    for (uint8_t i = 0; i < len; i++) b[i] = (uint8_t)(w[i / 4u] >> (24u - 8u * (i % 4u)));
}

bool rq_can_init(uint32_t can_clk_hz) {
    flexcan_config_t cfg;
    flexcan_timing_config_t timing;
    FLEXCAN_GetDefaultConfig(&cfg);
    cfg.bitRate = 500000U;
    cfg.bitRateFD = 2000000U;
    cfg.disableSelfReception = true;                                 /* do not receive our own frames */
    memset(&timing, 0, sizeof timing);
    if (!FLEXCAN_FDCalculateImprovedTimingValues(CAN0, cfg.bitRate, cfg.bitRateFD, can_clk_hz, &timing)) return false;
    memcpy(&cfg.timingConfig, &timing, sizeof timing);
    FLEXCAN_FDInit(CAN0, &cfg, can_clk_hz, kFLEXCAN_64BperMB, true);

    flexcan_rx_mb_config_t rx = {0};
    rx.format = kFLEXCAN_FrameFormatStandard; rx.type = kFLEXCAN_FrameTypeData; rx.id = FLEXCAN_ID_STD(0);
    FLEXCAN_SetRxMbGlobalMask(CAN0, FLEXCAN_RX_MB_STD_MASK(0, 0, 0)); /* mask 0 = accept every standard id */
    for (uint8_t i = 0; i < RX_MB_COUNT; i++) FLEXCAN_SetFDRxMbConfig(CAN0, RX_MB_FIRST + i, &rx, true);
    FLEXCAN_SetFDTxMbConfig(CAN0, TX_MB, true);
    return true;
}

bool rq_can_send(uint16_t id, const uint8_t *data, uint8_t len) {
    uint32_t n = (s_txh + 1u) % TXQ;
    if (n == s_txt || len > 64) { s_tx_dropped++; return false; }
    s_txq[s_txh].id = id; s_txq[s_txh].len = len; s_txq[s_txh].t_ms = rq_ms(); memcpy(s_txq[s_txh].data, data, len);
    s_txh = n;
    rq_can_service();
    return true;
}

void rq_can_service(void) {
    if (s_tx_busy) {
        if (FLEXCAN_GetMbStatusFlags(CAN0, (uint64_t)1u << TX_MB)) {            /* transmitted */
            FLEXCAN_ClearMbStatusFlags(CAN0, (uint64_t)1u << TX_MB);
            s_tx_busy = false;
        } else if (rq_ms() - s_tx_started > TX_TIMEOUT_MS) {                    /* nobody ACKs (bus cut / other node off) */
            FLEXCAN_SetFDTxMbConfig(CAN0, TX_MB, true);                         /* abort */
            FLEXCAN_ClearMbStatusFlags(CAN0, (uint64_t)1u << TX_MB);
            s_tx_busy = false; s_tx_dropped++; s_tx_timeouts++;
            s_txt = s_txh;                                                      /* flush the queue: those frames are already old */
            return;
        } else return;
    }
    while (s_txt != s_txh && rq_ms() - s_txq[s_txt].t_ms > TX_MAX_AGE_MS) {   /* never send a stale frame */
        s_txt = (s_txt + 1u) % TXQ; s_tx_stale++;
    }
    if (s_txt == s_txh) return;
    txq_item_t *it = &s_txq[s_txt];
    flexcan_fd_frame_t f;
    memset(&f, 0, sizeof f);
    uint8_t dlc = rq_len_to_dlc(it->len);
    f.id = FLEXCAN_ID_STD(it->id); f.format = (uint32_t)kFLEXCAN_FrameFormatStandard; f.type = (uint32_t)kFLEXCAN_FrameTypeData;
    f.length = dlc; f.edl = 1u; f.brs = 1u;
    words_from_bytes((uint32_t *)f.dataWord, it->data, it->len);   /* rest of the DLC length is zero padding */
    if (FLEXCAN_WriteFDTxMb(CAN0, TX_MB, &f) == kStatus_Success) {
        s_tx_busy = true; s_tx_started = rq_ms();
        s_txt = (s_txt + 1u) % TXQ;
    }
}

bool rq_can_poll(uint16_t *id, uint8_t *data, uint8_t *len) {
    for (uint8_t i = 0; i < RX_MB_COUNT; i++) {
        uint8_t mb = RX_MB_FIRST + i;
        if (!FLEXCAN_GetMbStatusFlags(CAN0, (uint64_t)1u << mb)) continue;
        flexcan_fd_frame_t f;
        status_t st = FLEXCAN_ReadFDRxMb(CAN0, mb, &f);
        FLEXCAN_ClearMbStatusFlags(CAN0, (uint64_t)1u << mb);
        if (st == kStatus_FLEXCAN_RxOverflow) s_rx_overflow++;
        if (st != kStatus_Success && st != kStatus_FLEXCAN_RxOverflow) continue;
        *id = (uint16_t)((f.id >> CAN_ID_STD_SHIFT) & 0x7FFu);
        *len = rq_dlc_to_len((uint8_t)f.length);
        bytes_from_words(data, (const uint32_t *)f.dataWord, *len);
        return true;
    }
    return false;
}

uint32_t rq_can_tx_dropped(void) { return s_tx_dropped; }
uint32_t rq_can_tx_stale(void) { return s_tx_stale; }
uint32_t rq_can_tx_timeouts(void) { return s_tx_timeouts; }
uint32_t rq_can_rx_overflow(void) { return s_rx_overflow; }
void rq_can_errors(uint8_t *tx_err, uint8_t *rx_err) { FLEXCAN_GetBusErrCount(CAN0, tx_err, rx_err); }
