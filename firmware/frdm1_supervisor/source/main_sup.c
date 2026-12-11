/* ResQBelt — FRDM #1: safety supervisor (SUP), step 5.
 *
 * - Verifies every secured frame (fake / replayed / late / spoofed -> rejected + IDS_ALERT on the bus);
 *   flood detection (>= 20 rejections in 1 s); rate-limited IDS log so an attack cannot block this loop.
 * - Decides the vehicle response with rq_supervisor (firmware/common/rq_supervisor.c): the same logic as the virtual
 *   boards (common/supervisor.py), checked step by step against it in tests/test_supervisor.py.
 *     ALERT -> WARN "Are you OK?" 4 s -> HAZARD -> DECEL -> STOPPED + signed STOP -> ECALL (latched until reset)
 *     UNRESPONSIVE -> HAZARD at once;  UNKNOWN alone -> nothing (only UNKNOWN + no hands for 10 s -> WARN)
 *     medical ECU lost while moving -> HAZARD (controlled stop)
 * - Sends heartbeats and MRM_PHASE (with the reason code) at 10 Hz; signs the STOP command.
 * - SW2: NONE -> manual test, during an MRM -> cancel, after a stop -> reset.
 * - Human-readable log on its own MCU-Link virtual COM port (115200 baud): every decision with its reason.
 *
 * Base project: SDK example "canfd_interrupt_transfer" for frdmmcxa156. Replace its main .c with this file
 * and add firmware/common/rq_supervisor.c to the project. */
#include <string.h>
#include "fsl_common.h"
#include "fsl_clock.h"      /* CLOCK_GetFlexcanClkFreq(), used by EXAMPLE_CAN_CLK_FREQ in app.h */
#include "app.h"
#include "fsl_debug_console.h"
#include "protocol.h"
#include "rq_keys.h"
#include "rq_mcx.h"
#include "rq_node.h"
#include "rq_supervisor.h"

#define P_SW2   1, 7     /* on-board SW2 (active low) */
#define P_LED_R 3, 12
#define P_LED_G 3, 13
#define P_LED_B 3, 0

static rq_node_t node;
static rq_sup_t sup;
static struct {                     /* latest inputs from the bus */
    uint32_t med_ms;                /* local time of the last valid MEDICAL_STATE (0 = never) */
    uint8_t  med_state, med_class, hands;
    uint16_t speed_x10;
    uint8_t  ok_event, reset_event;
} in = {.med_state = RQ_DRIVERSTATE_UNKNOWN, .hands = RQ_HANDSON_ON};

static const char *IDS[] = {"OK", "BAD_MAC", "REPLAY", "LATE", "UNKNOWN_ID", "FLOOD", "BAD_LEN", "SPOOFED_ID"};
#define IDS_PRINT_PER_S  3u    /* print at most 3 rejections per second, then one summary line: a flood must not
                                 * turn the (blocking) debug console into a denial of service of the supervisor */
#define IDS_FLOOD_PER_S  20u   /* >= 20 rejected frames within 1 s -> IDS_ALERT reason FLOOD */

static void handle(uint16_t id, const uint8_t *p) {
    switch (id) {
    case RQ_CAN_ID_VEHICLE_STATUS: { rq_vehicle_status_t m; memcpy(&m, p, sizeof m); in.speed_x10 = m.speed_kmh_x10; break; }
    case RQ_CAN_ID_MEDICAL_STATE: {
        rq_medical_state_t m; memcpy(&m, p, sizeof m);
        in.med_state = m.state; in.med_class = m.event_class; in.hands = m.hands; in.med_ms = rq_stamp();
        break;
    }
    case RQ_CAN_ID_DRIVER_RESPONSE: {
        rq_driver_response_t m; memcpy(&m, p, sizeof m);
        if (m.ok_pressed == RQ_DRIVERRESPONSE_OK) in.ok_event = 1;
        else if (m.ok_pressed == RQ_DRIVERRESPONSE_RESET) in.reset_event = 1;
        break;
    }
    default: break;
    }
}

int main(void) {
    BOARD_InitHardware();                    /* also sets up the debug console (PRINTF) */
    rq_tick_init();
    rq_pin_input(P_SW2, true);
    rq_pin_output(P_LED_R, true); rq_pin_output(P_LED_G, true); rq_pin_output(P_LED_B, true);
    rq_node_init(&node, RQ_NODEID_SUP, RQ_SECOC_KEY);
    rq_node_own(&node, RQ_CAN_ID_STOP_CMD);          /* only FRDM #1 sends these: seeing them from anyone else = spoofing */
    rq_node_own(&node, RQ_CAN_ID_MRM_PHASE);
    rq_node_own(&node, RQ_CAN_ID_IDS_ALERT);
    rq_sup_init(&sup, rq_ms());
    PRINTF("\r\nResQBelt FRDM #1 safety supervisor - CAN-FD %s\r\n", rq_can_init(EXAMPLE_CAN_CLK_FREQ) ? "ok" : "INIT FAILED");

    uint32_t t100 = 0, last_ids_tx = 0, ids_window = 0, ids_in_window = 0, ids_win_reason[8] = {0};
    bool flood_reported = false;
    bool sw_prev = true, was_synced = false, vgw_was_alive = false;
    uint32_t t_stats = 0, loop_max = 0, n_rx = 0;
    for (;;) {
        uint32_t loop_start = rq_ms();
        uint8_t d[64], n, pl[64], pn; uint16_t id;
        while (rq_can_poll(&id, d, &n)) {
            n_rx++;
            int r = rq_node_receive(&node, id, d, n, pl, &pn);
            if (r == RQ_SECOC_OK) { handle(id, pl); continue; }
            if (!rq_time_synced()) continue;
            if (ids_in_window == 0u) ids_window = rq_ms();               /* first rejection opens a 1 s window */
            ids_in_window++; ids_win_reason[(unsigned)r & 7u]++;
            if (ids_in_window <= IDS_PRINT_PER_S)
                PRINTF("[%7u] IDS: rejected 0x%03X (%s)\r\n", rq_ms(), id, IDS[r < 8 ? r : 0]);
            if (ids_in_window >= IDS_FLOOD_PER_S && !flood_reported) {    /* flood: alert at once, bypassing the rate limit */
                flood_reported = true;
                PRINTF("[%7u] IDS: FLOOD - %u rejected frames within 1 s\r\n", rq_ms(), ids_in_window);
                rq_ids_alert_t a = {.reason = RQ_IDSREASON_FLOOD, .bad_can_id = id, .src_node = 0};
                rq_node_send(&node, RQ_CAN_ID_IDS_ALERT, &a, sizeof a); last_ids_tx = rq_ms();
            } else if (rq_ms() - last_ids_tx >= 100u) {                  /* rate-limit alerts to 10/s */
                rq_ids_alert_t a = {.reason = (uint8_t)r, .bad_can_id = id, .src_node = 0};
                rq_node_send(&node, RQ_CAN_ID_IDS_ALERT, &a, sizeof a); last_ids_tx = rq_ms();
            }
        }
        if (ids_in_window && rq_ms() - ids_window >= 1000u) {             /* close the window: one summary line */
            if (ids_in_window > IDS_PRINT_PER_S)
                PRINTF("[%7u] IDS: %u rejected in 1 s (BAD_MAC %u REPLAY %u LATE %u UNKNOWN_ID %u BAD_LEN %u SPOOFED_ID %u)\r\n", rq_ms(),
                       ids_in_window, ids_win_reason[1], ids_win_reason[2], ids_win_reason[3], ids_win_reason[4], ids_win_reason[6], ids_win_reason[7]);
            ids_in_window = 0; flood_reported = false; memset(ids_win_reason, 0, sizeof ids_win_reason);
        }
        rq_can_service();

        if (rq_time_synced() && !was_synced) { was_synced = true; PRINTF("[%7u] time synced with laptop\r\n", rq_ms()); }
        static uint32_t resyncs_seen;
        if (node.resyncs != resyncs_seen) { resyncs_seen = node.resyncs; PRINTF("[%7u] clock re-synced with the laptop after a gap\r\n", rq_ms()); }
        bool vgw = rq_node_alive(&node, RQ_NODEID_VGW);
        if (vgw != vgw_was_alive) { vgw_was_alive = vgw; PRINTF("[%7u] FRDM #2 %s\r\n", rq_ms(), vgw ? "alive" : "LOST"); }

        bool sw = rq_pin_read(P_SW2);                                  /* SW2 (debounced by the 1-step edge) */
        rq_sup_in_t si = {
            .med_age_ms = in.med_ms ? rq_ms() - in.med_ms : RQ_SUP_NEVER,
            .med_state = in.med_state, .med_class = in.med_class, .hands = in.hands, .speed_x10 = in.speed_x10,
            .ok_event = in.ok_event, .reset_event = in.reset_event, .manual_event = (uint8_t)(!sw && sw_prev)};
        sw_prev = sw; in.ok_event = in.reset_event = 0;
        uint8_t prev_phase = sup.phase;
        rq_sup_step(&sup, &si, rq_ms());
        if (sup.msg[0]) PRINTF("[%7u] MRM %s -> %s [%s] %s\r\n", rq_ms(), rq_sup_phase_name(prev_phase), rq_sup_phase_name(sup.phase),
                               rq_sup_reason_name(sup.reason), sup.msg);
        if (sup.send_stop) {
            rq_stop_cmd_t st = {.reason = sup.reason, .target_decel_mm_s2 = 0};
            PRINTF("[%7u] signed STOP_CMD %s\r\n", rq_ms(), rq_node_send(&node, RQ_CAN_ID_STOP_CMD, &st, sizeof st) ? "sent" : "NOT sent (no time sync)");
        }
        if (rq_ms() - t100 >= 100u || sup.changed) {                   /* 10 Hz MRM_PHASE, at once on a change */
            t100 = rq_ms();
            rq_mrm_phase_t m = {.phase = sup.phase, .target_speed_kmh_x10 = rq_sup_target_speed(&sup, rq_ms()),
                                .hazard_on = rq_sup_hazard(&sup), .reason = sup.reason};
            rq_node_send(&node, RQ_CAN_ID_MRM_PHASE, &m, sizeof m);
        }
        rq_node_tick(&node, sup.phase);

        bool blink = (rq_ms() / 250u) % 2u, ids_recent = node.ids_count && (rq_ms() - node.last_ids_ms) < 1000u;
        rq_pin_write(P_LED_B, !(!rq_time_synced() && blink));
        rq_pin_write(P_LED_G, !(rq_time_synced() && sup.phase == RQ_MRMPHASE_NONE && !ids_recent));
        rq_pin_write(P_LED_R, !((sup.phase != RQ_MRMPHASE_NONE) || (ids_recent && blink)));

        uint32_t dt = rq_ms() - loop_start;
        if (dt > loop_max) loop_max = dt;
        if (rq_ms() - t_stats >= 2000u) {
            uint8_t te, re; rq_can_errors(&te, &re); t_stats = rq_ms();
            PRINTF("[%7u] stats: loop_max %u ms | CAN rx %u/2s | tx_drop %u | tec %u rec %u | IDS %u (mac %u rep %u late %u unk %u spoof %u) | VGW age %u ms | synced %d | phase %s | driver %u age %u ms\r\n",
                   rq_ms(), loop_max, n_rx, rq_can_tx_dropped(), te, re, node.ids_count,
                   node.ids_by_reason[1], node.ids_by_reason[2], node.ids_by_reason[3], node.ids_by_reason[4], node.ids_by_reason[7],
                   rq_ms() - node.last_seen[RQ_NODEID_VGW], rq_time_synced(), rq_sup_phase_name(sup.phase),
                   in.med_state, in.med_ms ? rq_ms() - in.med_ms : 0u);
            loop_max = 0; n_rx = 0;
        }
    }
}
