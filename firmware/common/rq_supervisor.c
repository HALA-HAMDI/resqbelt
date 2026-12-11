#include "rq_supervisor.h"
#include <string.h>

static const char *PHASE[] = {"NONE", "WARN", "HAZARD", "DECEL", "STOPPED", "ECALL"};
static const char *REASON[] = {"NONE", "MEDICAL_ALERT", "UNRESPONSIVE", "NO_SIGNS_OF_LIFE", "ECU_LOST", "MANUAL"};
static const char *DSTATE[] = {"NORMAL", "CHECKING", "ALERT", "UNRESPONSIVE", "UNKNOWN", "STOPPED"};

const char *rq_sup_phase_name(uint8_t p) { return p < 6 ? PHASE[p] : "?"; }
const char *rq_sup_reason_name(uint8_t r) { return r < 6 ? REASON[r] : "?"; }

static void say(rq_sup_t *s, const char *a, const char *b) {         /* msg = a + b (no printf: tiny + portable) */
    size_t n = 0;
    for (; a && *a && n < sizeof s->msg - 1; a++) s->msg[n++] = *a;
    for (; b && *b && n < sizeof s->msg - 1; b++) s->msg[n++] = *b;
    s->msg[n] = 0;
}

static void set_phase(rq_sup_t *s, uint8_t p, uint8_t reason, uint16_t speed, uint32_t now, const char *why) {
    if (p == s->phase) return;
    s->phase = p; s->phase_t0 = now; s->changed = 1;
    if (reason != 0xFF) s->reason = reason;
    if (p == RQ_MRMPHASE_DECEL) s->v_at_decel = speed;
    if (p == RQ_MRMPHASE_NONE) { s->reason = RQ_MRMREASON_NONE; s->stop_sent = 0; }
    say(s, why, "");
}

void rq_sup_init(rq_sup_t *s, uint32_t now) {
    memset(s, 0, sizeof *s);
    s->phase_t0 = now;
}

void rq_sup_step(rq_sup_t *s, const rq_sup_in_t *in, uint32_t now) {
    s->send_stop = 0; s->changed = 0; s->msg[0] = 0;
    uint32_t t = now - s->phase_t0;

    /* 1. service reset / manual button */
    if (in->reset_event) {
        if (s->phase != RQ_MRMPHASE_NONE) set_phase(s, RQ_MRMPHASE_NONE, 0xFF, in->speed_x10, now, "service reset");
        s->ok_hold = 0; s->nosigns_active = 0;
        return;
    }
    if (in->manual_event) {
        if (s->phase == RQ_MRMPHASE_NONE) set_phase(s, RQ_MRMPHASE_WARN, RQ_MRMREASON_MANUAL, in->speed_x10, now, "SW2: manual test");
        else set_phase(s, RQ_MRMPHASE_NONE, 0xFF, in->speed_x10, now, s->phase >= RQ_MRMPHASE_STOPPED ? "SW2: reset after stop" : "SW2: cancelled");
        return;
    }

    /* 2. latched end of an MRM */
    if (s->phase == RQ_MRMPHASE_STOPPED) {
        if (!s->stop_sent) { s->send_stop = 1; s->stop_sent = 1; }
        if (t >= RQ_ECALL_DELAY_MS) set_phase(s, RQ_MRMPHASE_ECALL, 0xFF, in->speed_x10, now, "stopped: request emergency call");
        return;
    }
    if (s->phase == RQ_MRMPHASE_ECALL) return;

    /* 3. what the medical ECU says */
    uint8_t ecu_lost = in->med_age_ms > RQ_ECU_LOST_MS;
    uint8_t emergency_class = in->med_class == RQ_EVENTCLASS_CARDIAC || in->med_class == RQ_EVENTCLASS_SEIZURE;
    if (ecu_lost) {
        s->nosigns_active = 0;
        if (s->phase <= RQ_MRMPHASE_WARN && in->speed_x10 > 0)
            set_phase(s, RQ_MRMPHASE_HAZARD, RQ_MRMREASON_ECU_LOST, in->speed_x10, now, "medical ECU lost while moving: controlled stop");
    } else {
        if (in->med_state == RQ_DRIVERSTATE_UNRESPONSIVE && emergency_class && s->phase <= RQ_MRMPHASE_WARN)
            set_phase(s, RQ_MRMPHASE_HAZARD, RQ_MRMREASON_UNRESPONSIVE, in->speed_x10, now, "driver UNRESPONSIVE: no question, hazards + stop");
        else if (in->med_state == RQ_DRIVERSTATE_ALERT && emergency_class && s->phase == RQ_MRMPHASE_NONE
                 && !(s->ok_hold && (int32_t)(now - s->ok_hold_until) < 0))
            set_phase(s, RQ_MRMPHASE_WARN, RQ_MRMREASON_MEDICAL_ALERT, in->speed_x10, now,
                      in->med_class == RQ_EVENTCLASS_SEIZURE ? "seizure ALERT: Are you OK?" : "cardiac ALERT: Are you OK?");
        /* UNKNOWN = sensors cannot see the driver: look for signs of life from the car (hands on the wheel) */
        if (in->med_state == RQ_DRIVERSTATE_UNKNOWN && (in->hands == RQ_HANDSON_OFF || in->hands == RQ_HANDSON_ERRATIC)) {
            if (!s->nosigns_active) { s->nosigns_active = 1; s->nosigns_since = now; }
            else if (now - s->nosigns_since >= RQ_NO_SIGNS_MS && s->phase == RQ_MRMPHASE_NONE)
                set_phase(s, RQ_MRMPHASE_WARN, RQ_MRMREASON_NO_SIGNS_OF_LIFE, in->speed_x10, now,
                          "sensors UNKNOWN and no hands on the wheel for 10 s: Are you OK?");
        } else s->nosigns_active = 0;
    }
    t = now - s->phase_t0;

    /* 4. phase timers + the driver's OK button */
    uint8_t driver_fine = !ecu_lost && (in->med_state == RQ_DRIVERSTATE_NORMAL || in->med_state == RQ_DRIVERSTATE_CHECKING);
    switch (s->phase) {
    case RQ_MRMPHASE_WARN:
        if (in->ok_event) {
            uint8_t medical = s->reason == RQ_MRMREASON_MEDICAL_ALERT;   /* the hold only covers the same medical alert */
            set_phase(s, RQ_MRMPHASE_NONE, 0xFF, in->speed_x10, now, "driver pressed OK: cancelled");
            if (medical) { s->ok_hold = 1; s->ok_hold_until = now + RQ_OK_HOLD_MS; }
            s->nosigns_active = 0;                                  /* the driver answered: restart the 10 s no-signs timer */
        } else if (t >= RQ_ALERT_MS) set_phase(s, RQ_MRMPHASE_HAZARD, 0xFF, in->speed_x10, now, "no answer in 4 s: hazards on");
        break;
    case RQ_MRMPHASE_HAZARD:
    case RQ_MRMPHASE_DECEL:
        if (in->ok_event) {
            if (driver_fine && s->reason != RQ_MRMREASON_ECU_LOST) {
                uint8_t medical = s->reason == RQ_MRMREASON_MEDICAL_ALERT || s->reason == RQ_MRMREASON_UNRESPONSIVE;
                set_phase(s, RQ_MRMPHASE_NONE, 0xFF, in->speed_x10, now, "driver OK and sensors normal: MRM aborted");
                if (medical) { s->ok_hold = 1; s->ok_hold_until = now + RQ_OK_HOLD_MS; }
                break;
            }
            say(s, "OK ignored: driver state ", ecu_lost ? "ECU LOST" : DSTATE[in->med_state < 6 ? in->med_state : 0]);
        }
        if (s->phase == RQ_MRMPHASE_HAZARD && t >= RQ_HAZARD_MS)
            set_phase(s, RQ_MRMPHASE_DECEL, 0xFF, in->speed_x10, now, "hazards on: slowing down in lane");
        else if (s->phase == RQ_MRMPHASE_DECEL && (t >= RQ_DECEL_MS || in->speed_x10 == 0))
            set_phase(s, RQ_MRMPHASE_STOPPED, 0xFF, in->speed_x10, now, "car stopped: signed STOP");
        break;
    default: break;
    }
}

uint16_t rq_sup_target_speed(const rq_sup_t *s, uint32_t now) {
    if (s->phase < RQ_MRMPHASE_DECEL) return 0xFFFF;
    if (s->phase > RQ_MRMPHASE_DECEL) return 0;
    uint32_t t = now - s->phase_t0;
    return t >= RQ_DECEL_MS ? 0 : (uint16_t)((uint32_t)s->v_at_decel * (RQ_DECEL_MS - t) / RQ_DECEL_MS);
}

uint8_t rq_sup_hazard(const rq_sup_t *s) { return s->phase >= RQ_MRMPHASE_HAZARD; }
