"""FRDM #1 safety supervisor logic - Python twin of firmware/common/rq_supervisor.c (used by tools/virtual_frdm.py).

Same rules, same integer timings (shared/protocol.yaml). tests/test_supervisor.py runs identical scenarios through
this class and through the C code (compiled on the PC) and checks they decide the same thing at every step.
"""
from dataclasses import dataclass
from . import protocol as P

NEVER = 0xFFFFFFFF
Ph, R, D, E, H = P.MrmPhase, P.MrmReason, P.DriverState, P.EventClass, P.HandsOn


@dataclass
class SupIn:
    med_age_ms: int = NEVER
    med_state: int = D.UNKNOWN
    med_class: int = E.NONE
    hands: int = H.ON
    speed_x10: int = 0
    ok_event: bool = False
    reset_event: bool = False
    manual_event: bool = False


class Supervisor:
    def __init__(self, now_ms=0):
        self.phase, self.reason, self.phase_t0 = Ph.NONE, R.NONE, now_ms
        self.v_at_decel, self.stop_sent = 0, False
        self.ok_hold, self.ok_hold_until = False, 0
        self.nosigns_active, self.nosigns_since = False, 0
        self.send_stop, self.changed, self.msg = False, False, ""

    def _set(self, p, reason, speed, now, why):
        if p == self.phase: return
        self.phase, self.phase_t0, self.changed = Ph(p), now, True
        if reason is not None: self.reason = R(reason)
        if p == Ph.DECEL: self.v_at_decel = speed
        if p == Ph.NONE: self.reason, self.stop_sent = R.NONE, False
        self.msg = why

    def step(self, i: SupIn, now):
        self.send_stop, self.changed, self.msg = False, False, ""
        t = now - self.phase_t0
        if i.reset_event:
            if self.phase != Ph.NONE: self._set(Ph.NONE, None, i.speed_x10, now, "service reset")
            self.ok_hold = self.nosigns_active = False
            return
        if i.manual_event:
            if self.phase == Ph.NONE: self._set(Ph.WARN, R.MANUAL, i.speed_x10, now, "SW2: manual test")
            else: self._set(Ph.NONE, None, i.speed_x10, now, "SW2: reset after stop" if self.phase >= Ph.STOPPED else "SW2: cancelled")
            return
        if self.phase == Ph.STOPPED:
            if not self.stop_sent: self.send_stop = self.stop_sent = True
            if t >= P.ECALL_DELAY_MS: self._set(Ph.ECALL, None, i.speed_x10, now, "stopped: request emergency call")
            return
        if self.phase == Ph.ECALL: return

        ecu_lost = i.med_age_ms > P.ECU_LOST_MS
        emergency = i.med_class in (E.CARDIAC, E.SEIZURE)
        if ecu_lost:
            self.nosigns_active = False
            if self.phase <= Ph.WARN and i.speed_x10 > 0:
                self._set(Ph.HAZARD, R.ECU_LOST, i.speed_x10, now, "medical ECU lost while moving: controlled stop")
        else:
            if i.med_state == D.UNRESPONSIVE and emergency and self.phase <= Ph.WARN:
                self._set(Ph.HAZARD, R.UNRESPONSIVE, i.speed_x10, now, "driver UNRESPONSIVE: no question, hazards + stop")
            elif (i.med_state == D.ALERT and emergency and self.phase == Ph.NONE
                  and not (self.ok_hold and now - self.ok_hold_until < 0)):
                self._set(Ph.WARN, R.MEDICAL_ALERT, i.speed_x10, now,
                          "seizure ALERT: Are you OK?" if i.med_class == E.SEIZURE else "cardiac ALERT: Are you OK?")
            if i.med_state == D.UNKNOWN and i.hands in (H.OFF, H.ERRATIC):
                if not self.nosigns_active: self.nosigns_active, self.nosigns_since = True, now
                elif now - self.nosigns_since >= P.NO_SIGNS_MS and self.phase == Ph.NONE:
                    self._set(Ph.WARN, R.NO_SIGNS_OF_LIFE, i.speed_x10, now, "sensors UNKNOWN and no hands on the wheel for 10 s: Are you OK?")
            else:
                self.nosigns_active = False
        t = now - self.phase_t0

        fine = (not ecu_lost) and i.med_state in (D.NORMAL, D.CHECKING)
        if self.phase == Ph.WARN:
            if i.ok_event:
                medical = self.reason == R.MEDICAL_ALERT              # the hold only covers the same medical alert
                self._set(Ph.NONE, None, i.speed_x10, now, "driver pressed OK: cancelled")
                if medical: self.ok_hold, self.ok_hold_until = True, now + P.OK_HOLD_MS
                self.nosigns_active = False                       # the driver answered: restart the 10 s no-signs timer
            elif t >= P.ALERT_MS:
                self._set(Ph.HAZARD, None, i.speed_x10, now, "no answer in 4 s: hazards on")
        elif self.phase in (Ph.HAZARD, Ph.DECEL):
            if i.ok_event:
                if fine and self.reason != R.ECU_LOST:
                    medical = self.reason in (R.MEDICAL_ALERT, R.UNRESPONSIVE)
                    self._set(Ph.NONE, None, i.speed_x10, now, "driver OK and sensors normal: MRM aborted")
                    if medical: self.ok_hold, self.ok_hold_until = True, now + P.OK_HOLD_MS
                    return
                self.msg = "OK ignored: driver state " + ("ECU LOST" if ecu_lost else D(i.med_state).name)
            if self.phase == Ph.HAZARD and t >= P.HAZARD_MS:
                self._set(Ph.DECEL, None, i.speed_x10, now, "hazards on: slowing down in lane")
            elif self.phase == Ph.DECEL and (t >= P.DECEL_MS or i.speed_x10 == 0):
                self._set(Ph.STOPPED, None, i.speed_x10, now, "car stopped: signed STOP")

    def target_speed(self, now):
        if self.phase < Ph.DECEL: return 0xFFFF
        if self.phase > Ph.DECEL: return 0
        t = now - self.phase_t0
        return 0 if t >= P.DECEL_MS else self.v_at_decel * (P.DECEL_MS - t) // P.DECEL_MS

    @property
    def hazard(self): return int(self.phase >= Ph.HAZARD)
