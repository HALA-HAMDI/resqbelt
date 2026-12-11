/* ResQBelt — FRDM #2: vehicle controller + laptop gateway (VGW).
 *
 * - Bridges the laptop (MCU-Link virtual COM, COBS frames) and the CAN-FD bus, in both directions.
 * - Drives the 2WD car (TB6612FNG), the hazard LEDs and the parking LED.
 * - Executes only verified commands: DRIVE_CMD from the laptop, MRM_PHASE / STOP_CMD from FRDM #1.
 * - Fail-safe: no DRIVE_CMD for 500 ms, or FRDM #1 heartbeat lost while moving -> controlled stop with hazards.
 * - In-car HMI (rq_hmi.c): OLED screen, buzzer, voice messages, real wheel speed from the LM393 sensor.
 *
 * Base project: SDK example "canfd_interrupt_transfer" for frdmmcxa156 (keeps its clock + pin setup).
 * Replace the example's main .c file with this one. See firmware/README.md. */
#include <stdio.h>
#include <string.h>
#include "fsl_common.h"
#include "fsl_clock.h"      /* CLOCK_GetFlexcanClkFreq(), used by EXAMPLE_CAN_CLK_FREQ in app.h */
#include "app.h"            /* from the SDK example: BOARD_InitHardware(), EXAMPLE_CAN_CLK_FREQ */
#include "protocol.h"
#include "rq_keys.h"
#include "rq_link.h"
#include "rq_mcx.h"
#include "rq_node.h"
#include "rq_hmi.h"        /* step 6b: OLED, buzzer, voice, wheel sensor (all optional) */

/* ---------------- pin map (Arduino header of FRDM #2) ---------------- */
#define P_AIN1   3, 1    /* D2  P3_1  */
#define P_AIN2   3, 31   /* D4  P3_31 */
#define P_PWMA   3, 14   /* D5  P3_14 */
#define P_PWMB   3, 16   /* D6  P3_16 */
#define P_BIN1   1, 14   /* D7  P1_14 */
#define P_BIN2   1, 15   /* D8  P1_15 */
#define P_STBY   3, 17   /* D9  P3_17 */
#define P_HAZARD 3, 15   /* D11 P3_15 -> 1 kOhm -> 2N2222 base -> hazard LEDs */
#define P_PARK   2, 16   /* D12 P2_16 -> 220 Ohm -> red parking LED */
#define P_LED_R  3, 12   /* on-board RGB LED (active low) */
#define P_LED_G  3, 13
#define P_LED_B  3, 0

#define MIN_DUTY      28u     /* below this the TT motors do not turn */
#define MAX_SPEED_X10 1200u   /* 120 km/h in the simulator = 100 % duty */
#define RAMP_X10_PER_10MS 6u  /* acceleration / deceleration slew: 60 km/h per second */

static rq_node_t node;
static rq_link_rx_t link_rx;
static uint32_t gap_drive_max, gap_sup_max, last_sup_hb;   /* worst gaps since the last stats line */

static struct {
    uint16_t drive_x10;          /* last DRIVE_CMD speed */
    uint32_t drive_ms;           /* local time of last DRIVE_CMD (0 = never) */
    uint8_t  mrm_phase;          /* from FRDM #1 */
    uint8_t  mrm_reason;
    uint16_t mrm_limit_x10;      /* speed limit imposed by MRM_PHASE */
    bool     hazard_cmd, stop_cmd, failsafe;
    uint16_t speed_x10;          /* current (ramped) speed */
} car = {.mrm_limit_x10 = 0xFFFF};

/* ---------------- laptop link ---------------- */
static void to_laptop(uint8_t type, uint16_t id, const uint8_t *d, uint8_t n) {
    uint8_t w[RQ_LINK_MAX_WIRE];
    rq_uart_write(w, rq_link_encode(type, id, d, n, w));
}
static void mirror_tx(uint16_t id, const uint8_t *d, uint8_t n) { to_laptop(RQ_USB_CAN_RX, id, d, n); } /* own frames */
static void log_laptop(const char *msg) {          /* split into 60-byte LOG frames; the last one ends with '\n' */
    size_t n = strlen(msg);
    uint8_t chunk[61];
    do {
        size_t k = n > 60u ? 60u : n;
        memcpy(chunk, msg, k);
        if (k == n) chunk[k++] = '\n';
        to_laptop(RQ_USB_LOG, 0, chunk, (uint8_t)k);
        msg += (k > n ? n : k); n -= (k > n ? n : k);
    } while (n);
}

/* ---------------- actuators ---------------- */
static void motors_init(void) {
    rq_pin_output(P_AIN1, true); rq_pin_output(P_AIN2, false);     /* both motors forward */
    rq_pin_output(P_BIN1, true); rq_pin_output(P_BIN2, false);
    rq_pwm_attach(0, P_PWMA); rq_pwm_attach(1, P_PWMB);
    rq_pin_output(P_STBY, true);
    rq_pin_output(P_HAZARD, false); rq_pin_output(P_PARK, false);
    rq_pin_output(P_LED_R, true); rq_pin_output(P_LED_G, true); rq_pin_output(P_LED_B, true);
}
static void motors_set(uint16_t speed_x10) {
    uint8_t duty = 0;
    if (speed_x10 > 0) duty = (uint8_t)(MIN_DUTY + (uint32_t)(100u - MIN_DUTY) * (speed_x10 > MAX_SPEED_X10 ? MAX_SPEED_X10 : speed_x10) / MAX_SPEED_X10);
    rq_pwm_set(0, duty); rq_pwm_set(1, duty);
}

/* ---------------- message handling (verified payloads only) ---------------- */
static void handle(uint16_t id, const uint8_t *p) {
    switch (id) {
    case RQ_CAN_ID_DRIVE_CMD: {
        rq_drive_cmd_t m; memcpy(&m, p, sizeof m);
        if (car.drive_ms && rq_ms() - car.drive_ms > gap_drive_max) gap_drive_max = rq_ms() - car.drive_ms;
        car.drive_x10 = m.speed_kmh_x10; car.drive_ms = rq_stamp(); break;
    }
    case RQ_CAN_ID_HEARTBEAT + RQ_NODEID_SUP:
        if (last_sup_hb && rq_ms() - last_sup_hb > gap_sup_max) gap_sup_max = rq_ms() - last_sup_hb;
        last_sup_hb = rq_stamp(); break;
    case RQ_CAN_ID_MRM_PHASE: {
        rq_mrm_phase_t m; memcpy(&m, p, sizeof m);
        car.mrm_phase = m.phase; car.hazard_cmd = m.hazard_on; car.mrm_reason = m.reason;
        car.mrm_limit_x10 = (m.phase >= RQ_MRMPHASE_DECEL) ? m.target_speed_kmh_x10 : 0xFFFF;
        if (m.phase == RQ_MRMPHASE_NONE) car.stop_cmd = false;
        break;
    }
    case RQ_CAN_ID_STOP_CMD: car.stop_cmd = true; car.hazard_cmd = true; break;
    default: break;
    }
}

/* frame from the laptop: verify for ourselves, then forward to the bus unchanged
 * (the laptop side plays "a node on the bus": FRDM #1 must see attacks to run its IDS) */
static uint32_t last_reject_log;
static void from_laptop(uint16_t id, const uint8_t *d, uint8_t n) {
    uint8_t pl[64], pn;
    int r = rq_node_receive(&node, id, d, n, pl, &pn);
    if (r == RQ_SECOC_OK) handle(id, pl);
    else if ((id == RQ_CAN_ID_DRIVE_CMD || id == RQ_CAN_ID_TIME_SYNC) && rq_ms() - last_reject_log >= 200u) {   /* max 5 lines/s */
        last_reject_log = rq_ms();
        char m[48] = "VGW reject from laptop id=0x000 r=0";
        static const char hx[] = "0123456789ABCDEF";
        m[28] = hx[(id >> 8) & 15]; m[29] = hx[(id >> 4) & 15]; m[30] = hx[id & 15]; m[34] = (char)('0' + r);
        log_laptop(m);
    }
    rq_can_send(id, d, n);   /* FRDM #1 runs its own checks + IDS */
}

/* ---------------- 10 ms control loop ---------------- */
static void control_10ms(void) {
    bool drive_fresh = car.drive_ms && (int32_t)(rq_ms() - car.drive_ms) < (int32_t)RQ_DRIVE_CMD_LOST_MS;
    bool sup_alive = rq_node_alive(&node, RQ_NODEID_SUP);
    bool was_fs = car.failsafe;
    car.failsafe = (!drive_fresh || !sup_alive) && car.speed_x10 > 0;
    static uint32_t last_fs_log;
    if (car.failsafe && !was_fs && rq_ms() - last_fs_log > 2000u) {          /* at most one line every 2 s */
        char m[96]; last_fs_log = rq_ms();
        snprintf(m, sizeof m, "VGW FAILSAFE: %s (drive age %lu ms, sup age %lu ms)", !sup_alive ? "supervisor lost" : "no drive command",
                 (unsigned long)(rq_ms() - car.drive_ms), (unsigned long)(rq_ms() - node.last_seen[RQ_NODEID_SUP]));
        log_laptop(m);
    }
    if (!car.failsafe && was_fs) log_laptop("VGW fail-safe cleared");

    uint16_t target = drive_fresh ? car.drive_x10 : 0;
    if (car.mrm_limit_x10 < target) target = car.mrm_limit_x10;
    if (car.stop_cmd || !sup_alive) target = 0;
    if (car.speed_x10 < target) car.speed_x10 = (uint16_t)(((unsigned)(target - car.speed_x10) > RAMP_X10_PER_10MS) ? car.speed_x10 + RAMP_X10_PER_10MS : target);
    else if (car.speed_x10 > target) car.speed_x10 = (uint16_t)(((unsigned)(car.speed_x10 - target) > RAMP_X10_PER_10MS) ? car.speed_x10 - RAMP_X10_PER_10MS : target);
    motors_set(car.speed_x10);

    bool hazard = car.hazard_cmd || car.failsafe || !sup_alive;
    rq_pin_write(P_HAZARD, hazard && ((rq_ms() / 333u) % 2u == 0u));            /* 1.5 Hz blink */
    rq_pin_write(P_PARK, (car.stop_cmd || car.mrm_phase >= RQ_MRMPHASE_STOPPED) && car.speed_x10 == 0);

    /* on-board LED: blue blink = waiting for time sync, green = OK, red = fail-safe / MRM */
    bool blink = (rq_ms() / 250u) % 2u;
    rq_pin_write(P_LED_B, !( !rq_time_synced() && blink));
    rq_pin_write(P_LED_G, !( rq_time_synced() && !hazard));
    rq_pin_write(P_LED_R, !( hazard));

    rq_hmi_view_t v = {.phase = car.mrm_phase, .reason = car.mrm_reason, .speed_x10 = car.speed_x10,
                       .set_x10 = drive_fresh ? car.drive_x10 : 0u, .synced = rq_time_synced(), .failsafe = car.failsafe, .laptop = drive_fresh};
    hmi_update(&v);
}

int main(void) {
    BOARD_InitHardware();
    rq_tick_init();
    rq_uart_init(RQ_USB_BAUD);
    motors_init();
    rq_node_init(&node, RQ_NODEID_VGW, RQ_SECOC_KEY);
    rq_node_own(&node, RQ_CAN_ID_VEHICLE_STATUS);    /* only FRDM #2 sends this: from anyone else = spoofing */
    node.on_tx = mirror_tx;           /* FlexCAN does not receive its own frames: copy them to the laptop */
    if (!rq_can_init(EXAMPLE_CAN_CLK_FREQ)) log_laptop("VGW CAN init failed");
    log_laptop("VGW boot");
    hmi_init(log_laptop);

    uint32_t t10 = 0, t50 = 0, t_stats = 0, loop_max = 0, n_laptop = 0, n_can = 0;
    for (;;) {
        uint32_t loop_start = rq_ms();
        uint8_t b, type, d[64], n; uint16_t id;
        while (rq_uart_getc(&b))
            if (rq_link_feed(&link_rx, b, &type, &id, d, &n) && type == RQ_USB_CAN_TX) { from_laptop(id, d, n); n_laptop++; }

        while (rq_can_poll(&id, d, &n)) {
            to_laptop(RQ_USB_CAN_RX, id, d, n);                 /* the laptop sees all bus traffic */
            n_can++;
            uint8_t pl[64], pn;
            if (rq_node_receive(&node, id, d, n, pl, &pn) == RQ_SECOC_OK) handle(id, pl);
        }
        rq_can_service();
        hmi_poll();                                              /* MP3 module serial (in + out) */

        uint32_t now = rq_ms();
        if (now - t10 >= 10u) { t10 = now; control_10ms(); }
        if (now - t50 >= 50u) {                                  /* 20 Hz vehicle status */
            t50 = now;
            rq_vehicle_status_t vs = {.speed_kmh_x10 = car.speed_x10, .wheel_rpm = hmi_wheel_rpm(),   /* measured (0xFFFF = no sensor) */ .lane_ok = 1, .hands = 0};
            rq_node_send(&node, RQ_CAN_ID_VEHICLE_STATUS, &vs, sizeof vs);
        }
        rq_node_tick(&node, car.failsafe ? 2u : (car.hazard_cmd ? 1u : 0u));
        static uint32_t resyncs_seen;
        if (node.resyncs != resyncs_seen) { resyncs_seen = node.resyncs; log_laptop("VGW clock re-synced with the laptop after a gap"); }

        uint32_t dt = rq_ms() - loop_start;
        if (dt > loop_max) loop_max = dt;
        if (rq_ms() - t_stats >= 2000u) {                        /* diagnostics every 2 s */
            uint8_t te, re; char m[380]; t_stats = rq_ms(); rq_can_errors(&te, &re);
            snprintf(m, sizeof m, "VGW stats: loop %lu ms | drive gap %lu ms | SUP hb gap %lu ms | rx laptop %lu CAN %lu | uart_drop %lu tx_drop %lu link_err %lu | tx drop %lu stale %lu timeout %lu | rx ovf %lu | tec %u rec %u | rejects %lu (mac %lu rep %lu late %lu unk %lu spoof %lu) | wheel %u rpm | oled %s",
                     (unsigned long)loop_max, (unsigned long)gap_drive_max, (unsigned long)gap_sup_max, (unsigned long)n_laptop, (unsigned long)n_can,
                     (unsigned long)rq_uart_dropped(), (unsigned long)rq_uart_tx_dropped(), (unsigned long)link_rx.errors, (unsigned long)rq_can_tx_dropped(), (unsigned long)rq_can_tx_stale(),
                     (unsigned long)rq_can_tx_timeouts(), (unsigned long)rq_can_rx_overflow(), te, re, (unsigned long)node.ids_count,
                     (unsigned long)node.ids_by_reason[1], (unsigned long)node.ids_by_reason[2], (unsigned long)node.ids_by_reason[3],
                     (unsigned long)node.ids_by_reason[4], (unsigned long)node.ids_by_reason[7],
                     (unsigned)hmi_wheel_rpm(), hmi_oled_found() ? "ok" : "missing");
            log_laptop(m);
            gap_drive_max = gap_sup_max = 0;
            loop_max = 0; n_laptop = 0; n_can = 0;
        }
    }
}
