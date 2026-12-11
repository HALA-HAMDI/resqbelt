/* ResQBelt FRDM #2 - in-car HMI hardware: see rq_hmi.h for the wiring.
 * - OLED: I2C bit-banged on P0_16/P0_17 (open drain), sent in 32-byte pieces, only the pieces that changed,
 *   at most 2 pieces per 10 ms call (~1 ms each) so the CAN / control loop is never held up.
 * - MP3 module (DFPlayer protocol): LPUART2 TX at 9600 baud, bytes pushed without waiting (small queue).
 * - LM393: sampled 20 000 times per second from the SysTick interrupt (rq_tick_hook), 1 ms debounce.
 * - Buzzer: beep pattern from the MRM phase. */
#include "rq_hmi.h"
#include <string.h>
#include <stdio.h>
#include "fsl_common.h"
#include "fsl_clock.h"
#include "fsl_reset.h"
#include "fsl_lpuart.h"
#include "protocol.h"
#include "rq_mcx.h"

#define P_SDA    0u, 16u
#define P_SCL    0u, 17u
#define P_BUZZER 2u, 12u
#define P_WHEEL  2u, 5u
static uint8_t s_addr = 0x78u;     /* 0x3C << 1 (most modules); 0x7A = 0x3D << 1 is tried too */

static hmi_log_fn s_log;
static void say(const char *m) { if (s_log) s_log(m); }

/* ================================================================ OLED (bit-banged I2C, open drain) */
static uint32_t s_dly = 8;
static bool s_oled_ok;
static uint8_t s_fb[RQ_OLED_FB], s_sent[RQ_OLED_FB];
static uint8_t s_chunk;            /* next 32-byte piece to compare (0..31) */
static uint32_t s_oled_retry_ms, s_render_ms;

static inline void dly(void) { for (volatile uint32_t i = 0; i < s_dly; i++) { } }
/* open drain done by hand: LOW = output driving 0, HIGH = input (released, the pull-up resistors pull the line up).
 * Does not depend on the pin's open-drain setting, and lets the OLED pull SDA low to answer (ACK). */
static inline void line(uint32_t bit, bool hi) {
    if (hi) GPIO0->PDDR &= ~bit;
    else { GPIO0->PCOR = bit; GPIO0->PDDR |= bit; }
}
static inline void sda(bool hi) { line(1u << 16, hi); }
static inline void scl(bool hi) { line(1u << 17, hi); dly(); }
static inline bool sda_in(void) { return (GPIO0->PDIR >> 16) & 1u; }

static void i2c_start(void) { sda(true); scl(true); sda(false); dly(); scl(false); }
static void i2c_stop(void)  { sda(false); scl(true); sda(true); dly(); }
static bool i2c_byte(uint8_t b) {                     /* returns true if the device answered (ACK) */
    for (int i = 7; i >= 0; i--) { sda((b >> i) & 1u); dly(); scl(true); scl(false); }
    sda(true); dly(); scl(true);
    bool ack = !sda_in();
    scl(false);
    return ack;
}
static bool oled_cmds(const uint8_t *c, int n) {
    i2c_start();
    bool ok = i2c_byte(s_addr) && i2c_byte(0x00);     /* 0x00 = commands follow */
    for (int i = 0; ok && i < n; i++) i2c_byte(c[i]);
    i2c_stop();
    return ok;
}
static void oled_chunk(uint8_t k) {                   /* piece k: page k/4, columns (k%4)*32 .. +31 */
    uint8_t page = k / 4u, col = (uint8_t)((k % 4u) * 32u + HMI_OLED_COL_OFFSET);
    uint8_t c[3] = {(uint8_t)(0xB0u | page), (uint8_t)(0x10u | (col >> 4)), (uint8_t)(col & 0x0Fu)};
    oled_cmds(c, 3);
    i2c_start();
    i2c_byte(s_addr); i2c_byte(0x40);                 /* 0x40 = display data follows */
    const uint8_t *src = &s_fb[page * RQ_OLED_W + (k % 4u) * 32u];
    for (int i = 0; i < 32; i++) i2c_byte(src[i]);
    i2c_stop();
    memcpy(&s_sent[page * RQ_OLED_W + (k % 4u) * 32u], src, 32);
}
static bool probe(uint8_t addr) { i2c_start(); bool a = i2c_byte(addr); i2c_stop(); return a; }

static void oled_init(void) {
    static const uint8_t init[] = {
        0xAE, 0xD5, 0x80, 0xA8, 0x3F, 0xD3, 0x00, 0x40,
        0xAD, 0x8B,                                   /* SH1106: DC-DC on */
        0x8D, 0x14,                                   /* SSD1306: charge pump on (ignored by SH1106) */
        HMI_OLED_FLIP ? 0xA0 : 0xA1, HMI_OLED_FLIP ? 0xC0 : 0xC8,
        0xDA, 0x12, 0x81, 0xCF, 0xD9, 0xF1, 0xDB, 0x40, 0xA4, 0xA6, 0xAF};
    static uint32_t last_diag;
    bool was = s_oled_ok;
    /* diagnostics: are the OLED's own pull-up resistors there? Switch OUR pull-ups to pull-DOWN for a moment:
     * a line that still reads HIGH is pulled up from outside = the wire really reaches a powered OLED board. */
    sda(true); scl(true);
    uint32_t od = PORT_PCR_MUX(0) | PORT_PCR_IBE(1) | PORT_PCR_PE(1);
    PORT0->PCR[16] = od; PORT0->PCR[17] = od;                       /* PS=0: pull-down */
    for (int i = 0; i < 50; i++) dly();
    bool sda_ext = sda_in(), scl_ext = (GPIO0->PDIR >> 17) & 1u;
    PORT0->PCR[16] = od | PORT_PCR_PS(1); PORT0->PCR[17] = od | PORT_PCR_PS(1);   /* back to pull-up */
    for (int i = 0; i < 50; i++) dly();
    bool sda_hi = sda_in(), scl_hi = (GPIO0->PDIR >> 17) & 1u;
    if (probe(0x78u)) s_addr = 0x78u;
    else if (probe(0x7Au)) s_addr = 0x7Au;
    else s_addr = 0;
    s_oled_ok = s_addr && oled_cmds(init, (int)sizeof init);
    if (s_oled_ok && !was) {
        memset(s_sent, 0xA5, sizeof s_sent);              /* force a full redraw */
        say(s_addr == 0x78u ? "HMI: OLED found at 0x3C" : "HMI: OLED found at 0x3D");
    }
    if (!s_oled_ok && was) say("HMI: OLED lost");
    if (!s_oled_ok && (last_diag == 0 || rq_ms() - last_diag > 15000u)) {
        last_diag = rq_ms() | 1u;
        if (!sda_hi || !scl_hi)
            say(!sda_hi && !scl_hi ? "HMI: OLED no answer - SDA and SCL both LOW: OLED not powered, or VCC/GND swapped"
                : !sda_hi ? "HMI: OLED no answer - SDA stuck LOW: check the SDA wire (J2 pin 18) and VCC/GND"
                          : "HMI: OLED no answer - SCL stuck LOW: check the SCL wire (J2 pin 20) and VCC/GND");
        else if (!sda_ext && !scl_ext)
            say("HMI: OLED no answer - NO OLED pull-ups seen on SDA and SCL: the wires do not reach a powered OLED (pins J2 18/20? OLED VCC/GND? breadboard rows?)");
        else if (!sda_ext || !scl_ext)
            say(!sda_ext ? "HMI: OLED no answer - OLED seen on SCL but NOT on SDA: check the SDA wire (J2 pin 18)"
                         : "HMI: OLED no answer - OLED seen on SDA but NOT on SCL: check the SCL wire (J2 pin 20)");
        else
            say("HMI: OLED no answer - both wires reach a powered OLED: swap SDA/SCL; if still nothing, the module may be SPI-only or faulty");
    }
}
static void oled_pins(void) {
    rq_pin_input(P_SDA, true); rq_pin_input(P_SCL, true);            /* clocks on, released (input + pull-up) */
    GPIO0->PCOR = (1u << 16) | (1u << 17);                          /* output latch = 0: "drive" always means LOW */
    s_dly = SystemCoreClock / 1500000u + 1u;          /* >= 3 us half period -> I2C ~100-150 kHz (SH1106: max 400 kHz) */
}

/* ================================================================ MP3 module (DFPlayer protocol on LPUART2, 9600 baud)
 * Like DFRobotDFPlayerMini.begin(): reset the module, wait for its "ready" answer, set the volume, ask the number
 * of files. The module's answers (TX -> J1 pin 2) are decoded and logged, so a silent speaker can be explained.
 * Plays by folder (cmd 0x12, /MP3/000N.mp3); if the module says "file not found", switches to play by index (0x03,
 * like mp3.play(n)), which needs the files at the ROOT of the card, copied in order 0001 ... 0007. */
static uint8_t s_mq[80];
static uint8_t s_mq_head, s_mq_tail;
static bool s_mp3_ready, s_mp3_answered, s_by_index;
static uint8_t s_mp3_step;
static uint32_t s_boot_ms, s_mp3_t;
static uint8_t s_rx[10], s_rx_n;

static void mp3_cmd(uint8_t cmd, uint16_t param) {
    uint16_t sum = (uint16_t)(0u - (0xFFu + 0x06u + cmd + 0x00u + (param >> 8) + (param & 0xFFu)));
    uint8_t f[10] = {0x7E, 0xFF, 0x06, cmd, 0x00, (uint8_t)(param >> 8), (uint8_t)param, (uint8_t)(sum >> 8), (uint8_t)sum, 0xEF};
    for (int i = 0; i < 10; i++) {
        uint8_t nxt = (uint8_t)((s_mq_head + 1u) % sizeof s_mq);
        if (nxt == s_mq_tail) return;                 /* queue full: drop (never block) */
        s_mq[s_mq_head] = f[i]; s_mq_head = nxt;
    }
}
static void mp3_pump(void) {
    while (s_mq_tail != s_mq_head && (LPUART_GetStatusFlags(LPUART2) & kLPUART_TxDataRegEmptyFlag)) {
        LPUART_WriteByte(LPUART2, s_mq[s_mq_tail]); s_mq_tail = (uint8_t)((s_mq_tail + 1u) % sizeof s_mq);
    }
}
static void mp3_frame(const uint8_t *f) {             /* one 10-byte answer from the module */
    static char m[64];
    uint8_t cmd = f[3]; uint16_t p = (uint16_t)((f[5] << 8) | f[6]);
    if (!s_mp3_answered) { s_mp3_answered = true; say("MP3: the module answers (FRDM <-> module serial link OK)"); }
    switch (cmd) {
    case 0x3F: say((p & 0x02u) ? "MP3: module ready, microSD card found" : "MP3: module ready but NO microSD card (or not readable: FAT32?)"); break;
    case 0x3A: say("MP3: microSD card inserted"); break;
    case 0x3B: say("MP3: microSD card removed"); break;
    case 0x48: case 0x4E:
        snprintf(m, sizeof m, "MP3: %u file(s) on the card", (unsigned)p); say(m);
        if (p == 0u) say("MP3: the card is empty for the module: copy 0001.mp3 ... 0007.mp3");
        break;
    case 0x40:
        if ((p == 5u || p == 6u) && !s_by_index) {
            s_by_index = true;
            say("MP3: file not found in folder MP3 -> switching to 'play by number' (put 0001..0007.mp3 at the ROOT of the card)");
        } else {
            snprintf(m, sizeof m, "MP3: module error %u (1 busy, 2 sleep, 3 serial, 4 checksum, 5/6 file)", (unsigned)p); say(m);
        }
        break;
    default: break;                                   /* 0x3D = track finished, 0x41 = ack: nothing to say */
    }
}
static void mp3_rx(void) {
    uint32_t st = LPUART_GetStatusFlags(LPUART2);
    if (st & kLPUART_RxOverrunFlag) LPUART_ClearStatusFlags(LPUART2, kLPUART_RxOverrunFlag);
    while (LPUART_GetStatusFlags(LPUART2) & kLPUART_RxDataRegFullFlag) {
        uint8_t b = LPUART_ReadByte(LPUART2);
        if (s_rx_n == 0 && b != 0x7E) continue;       /* wait for a frame start */
        s_rx[s_rx_n++] = b;
        if (s_rx_n == 10) { if (s_rx[9] == 0xEF) mp3_frame(s_rx); s_rx_n = 0; }
    }
}
static void mp3_init(void) {
    rq_pin_input(2u, 10u, false);                     /* enables the PORT2 clock ... */
    PORT2->PCR[10] = PORT_PCR_MUX(3) | PORT_PCR_IBE(1);                       /* P2_10 = LPUART2_TXD (ALT3) */
    PORT2->PCR[11] = PORT_PCR_MUX(3) | PORT_PCR_IBE(1) | PORT_PCR_PE(1) | PORT_PCR_PS(1);   /* P2_11 = LPUART2_RXD */
    CLOCK_SetClockDiv(kCLOCK_DivLPUART2, 1u);
    CLOCK_AttachClk(kFRO12M_to_LPUART2);
    RESET_ReleasePeripheralReset(kLPUART2_RST_SHIFT_RSTn);
    lpuart_config_t c;
    LPUART_GetDefaultConfig(&c);
    c.baudRate_Bps = 9600u; c.enableTx = true; c.enableRx = true;
    LPUART_Init(LPUART2, &c, CLOCK_GetLpuartClkFreq(2u));
}
static void mp3_restart(uint32_t now) { s_mp3_step = 0; s_boot_ms = now; s_mp3_answered = false; s_mp3_ready = false; }

static void mp3_startup(uint32_t now) {               /* reset -> wait -> volume -> file count, like the DFRobot library */
    if (s_mp3_step == 0 && now - s_boot_ms > 1500u) { mp3_cmd(0x0C, 0); s_mp3_step = 1; s_mp3_t = now; }
    else if (s_mp3_step == 1 && now - s_mp3_t > 2000u) {
        mp3_cmd(0x06, HMI_MP3_VOLUME); mp3_cmd(0x48, 0); s_mp3_step = 2; s_mp3_t = now; s_mp3_ready = true;
    } else if (s_mp3_step == 2 && now - s_mp3_t > 3000u) {
        s_mp3_step = 3;
        if (!s_mp3_answered) say("MP3: NO answer from the module: check MP3 VCC = 5 V, RX <- 1k <- J1 pin 4, TX -> 1k -> J1 pin 2");
    }
}
void hmi_play(uint8_t track) {
    if (!s_mp3_ready) return;
    if (s_by_index) mp3_cmd(0x03, track); else mp3_cmd(0x12, track);
}
void hmi_poll(void) { mp3_rx(); mp3_pump(); }         /* call as often as possible (main loop): 9600 baud ~ 1 byte/ms */

/* ================================================================ LM393 wheel sensor (sampled in the 20 kHz tick) */
static volatile uint32_t s_pulses;
static volatile uint16_t s_lock;
static volatile bool s_last_level;
static uint32_t s_rpm_ms, s_pulses_prev, s_moving_ms;
static uint16_t s_rpm;
static bool s_sensor_seen;

static void wheel_tick(void) {                        /* runs 20 000 times per second: keep it tiny */
    bool lvl = (GPIO2->PDIR >> 5) & 1u;
    if (s_lock) { s_lock--; return; }
    if (lvl && !s_last_level) { s_pulses++; s_lock = 20; }   /* rising edge, then ignore 1 ms (contact bounce, noise) */
    s_last_level = lvl;
}
uint16_t hmi_wheel_rpm(void) { return s_sensor_seen ? s_rpm : 0xFFFFu; }

/* ================================================================ buzzer */
static void buzzer(bool on) { rq_pin_write(P_BUZZER, HMI_BUZZER_ACTIVE_LOW ? !on : on); }
static bool beep_pattern(uint8_t phase, bool failsafe, uint32_t t) {
    if (phase == RQ_MRMPHASE_WARN) return (t % 400u) < 150u;                        /* "are you OK?": beep beep */
    if (phase == RQ_MRMPHASE_HAZARD || phase == RQ_MRMPHASE_DECEL) return (t % 1000u) < 120u;   /* slow tick while stopping */
    if (failsafe) return (t % 500u) < 100u;
    return false;
}

/* ================================================================ public */
bool hmi_oled_found(void) { return s_oled_ok; }

void hmi_init(hmi_log_fn log) {
    s_log = log;
    rq_pin_output(P_BUZZER, HMI_BUZZER_ACTIVE_LOW ? true : false);
    rq_pin_input(P_WHEEL, false);
    s_last_level = rq_pin_read(P_WHEEL);
    rq_tick_hook = wheel_tick;
    oled_pins(); oled_init();
    mp3_init();
    s_boot_ms = rq_ms();
    buzzer(true);                                     /* short power-on beep: tells you the buzzer level is right */
    for (volatile uint32_t i = 0; i < SystemCoreClock / 80u; i++) { }
    buzzer(false);
}

void hmi_update(rq_hmi_view_t *v) {
    static uint8_t prev_phase = 0xFF;
    static bool prev_failsafe, prev_synced;
    static uint32_t phase_t0;
    uint32_t now = rq_ms();

    /* the simulator (re)connects -> redo the MP3 start-up, so its diagnostics reach the laptop log */
    static bool prev_laptop;
    static uint32_t laptop_lost_ms;
    if (!v->laptop && prev_laptop) laptop_lost_ms = now;
    if (v->laptop && !prev_laptop && (laptop_lost_ms == 0 || now - laptop_lost_ms > 2000u)) {
        say("HMI: laptop connected - restarting the MP3 module check");
        mp3_restart(now);
    }
    prev_laptop = v->laptop;
    mp3_startup(now);

    /* wheel speed every 500 ms */
    if (now - s_rpm_ms >= 500u) {
        uint32_t p = s_pulses, d = p - s_pulses_prev;
        s_pulses_prev = p; s_rpm_ms = now;
        s_rpm = (uint16_t)(d * 60u * 2u / HMI_WHEEL_SLOTS);
        if (d && !s_sensor_seen) { s_sensor_seen = true; say("HMI: wheel sensor pulses seen"); }
        if (v->speed_x10 > 100u) s_moving_ms += 500u; else s_moving_ms = 0;
        if (!s_sensor_seen && s_moving_ms == 3000u) say("HMI: no wheel sensor pulses while driving (check LM393 D0 -> A1 and the disc)");
    }
    v->wheel_rpm = hmi_wheel_rpm();

    /* sounds on changes */
    if (v->phase != prev_phase) {
        if (prev_phase != 0xFF) {
            if (v->phase == RQ_MRMPHASE_WARN) hmi_play(HMI_SND_ARE_YOU_OK);
            else if (v->phase == RQ_MRMPHASE_HAZARD) hmi_play(HMI_SND_EMERGENCY_STOP);
            else if (v->phase == RQ_MRMPHASE_ECALL) hmi_play(HMI_SND_ECALL);
            else if (v->phase == RQ_MRMPHASE_NONE && prev_phase == RQ_MRMPHASE_WARN) hmi_play(HMI_SND_THANK_YOU);
            else if (v->phase == RQ_MRMPHASE_NONE && prev_phase >= RQ_MRMPHASE_STOPPED) hmi_play(HMI_SND_RESET);
        }
        prev_phase = v->phase; phase_t0 = now; s_render_ms = 0;     /* redraw at once */
    }
    if (v->failsafe && !prev_failsafe && v->phase < RQ_MRMPHASE_HAZARD) hmi_play(HMI_SND_LINK_LOST);
    if (v->synced && !prev_synced) hmi_play(HMI_SND_READY);
    prev_failsafe = v->failsafe; prev_synced = v->synced;
    v->phase_ms = now - phase_t0;
    hmi_poll();

    buzzer(beep_pattern(v->phase, v->failsafe, v->phase_ms));

    /* screen: draw 5 times per second, send up to 2 changed pieces per call */
    if (!s_oled_ok) {
        if (now - s_oled_retry_ms > 5000u) { s_oled_retry_ms = now; oled_init(); }
        return;
    }
    if (now - s_render_ms >= 200u) { s_render_ms = now; rq_hmi_render(s_fb, v); }
    for (int sent = 0, looked = 0; sent < 1 && looked < 32; looked++) {        /* 1 piece per 10 ms (~3 ms) */
        uint8_t k = s_chunk; s_chunk = (uint8_t)((s_chunk + 1u) % 32u);
        uint32_t off = (k / 4u) * RQ_OLED_W + (k % 4u) * 32u;
        if (memcmp(&s_fb[off], &s_sent[off], 32) != 0) { oled_chunk(k); sent++; }
    }
}
