/* FRDM #1 safety supervisor: the decision logic, portable C (no hardware), unit-tested on the PC.
 * The same logic exists in Python (common/supervisor.py, used by the virtual boards); tests/test_supervisor.py
 * runs identical scenarios through both and checks they decide the same thing at every 10 ms step.
 *
 * Rules (timings in shared/protocol.yaml -> timing):
 *  - ALERT (cardiac / seizure)          -> WARN "Are you OK?" (ALERT_MS) -> no OK -> HAZARD -> DECEL -> STOPPED + signed STOP -> ECALL
 *  - UNRESPONSIVE (cardiac / seizure)   -> straight to HAZARD (no question)
 *  - UNKNOWN (sensor fault, warm-up)    -> never an emergency by itself; only if ALSO hands off / erratic for NO_SIGNS_MS -> WARN
 *  - ECU lost (no MEDICAL_STATE for ECU_LOST_MS) while moving -> HAZARD (controlled stop)
 *  - OK during WARN -> cancel; a cancelled MEDICAL alert is not asked again for OK_HOLD_MS (UNRESPONSIVE still escalates)
 *  - OK during HAZARD / DECEL -> abort only if the ECU sees the driver NORMAL / CHECKING (and the ECU is alive)
 *  - STOPPED / ECALL are latched: only a service reset (DRIVER_RESPONSE RESET or SW2) releases them
 *  - SW2 (manual): NONE -> WARN (bench test); during an MRM -> cancel; latched -> reset */
#ifndef RQ_SUPERVISOR_H
#define RQ_SUPERVISOR_H
#include <stdint.h>
#include "protocol.h"

#define RQ_SUP_NEVER 0xFFFFFFFFu

typedef struct {
    uint32_t med_age_ms;       /* ms since the last valid MEDICAL_STATE (RQ_SUP_NEVER = none yet) */
    uint8_t  med_state;        /* DriverState */
    uint8_t  med_class;        /* EventClass */
    uint8_t  hands;            /* HandsOn */
    uint16_t speed_x10;        /* from VEHICLE_STATUS */
    uint8_t  ok_event;         /* DRIVER_RESPONSE OK received since the last step */
    uint8_t  reset_event;      /* DRIVER_RESPONSE RESET received since the last step */
    uint8_t  manual_event;     /* SW2 pressed since the last step */
} rq_sup_in_t;

typedef struct {
    uint8_t  phase, reason;    /* MrmPhase, MrmReason */
    uint32_t phase_t0;
    uint16_t v_at_decel;
    uint8_t  stop_sent;
    uint8_t  ok_hold;          /* OK pressed recently: ignore the same ALERT until ok_hold_until */
    uint32_t ok_hold_until;
    uint8_t  nosigns_active;
    uint32_t nosigns_since;
    /* outputs of the last step */
    uint8_t  send_stop;        /* 1 = send the signed STOP_CMD now (once) */
    uint8_t  changed;          /* 1 = phase changed in this step */
    char     msg[112];         /* human-readable reason of the last decision ("" = nothing new) */
} rq_sup_t;

void     rq_sup_init(rq_sup_t *s, uint32_t now_ms);
void     rq_sup_step(rq_sup_t *s, const rq_sup_in_t *in, uint32_t now_ms);
uint16_t rq_sup_target_speed(const rq_sup_t *s, uint32_t now_ms);   /* 0xFFFF = no limit */
uint8_t  rq_sup_hazard(const rq_sup_t *s);
const char *rq_sup_phase_name(uint8_t phase);
const char *rq_sup_reason_name(uint8_t reason);
#endif
