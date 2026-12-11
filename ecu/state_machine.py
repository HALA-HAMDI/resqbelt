"""Driver-state machine with debouncing and hysteresis (no single window can raise an ALERT).

  NORMAL --(suspicion)--> CHECKING --(confirmed)--> ALERT --(life-threatening)--> UNRESPONSIVE
     ^                                                 |
     +------------------- evidence gone for CLEAR_S ---+
  any state --(sensor fault, no confirmed event)--> UNKNOWN --(2 s of good data)--> NORMAL

Evidence timers: each event type has a timer that grows by dt while its evidence is present and shrinks by
2*dt while absent (so a single noisy window cannot reset or trigger anything).
  CHECKING  when a timer > 0.3 s
  ALERT     when the timer >= CONFIRM_S[type]   (pause: the rule already waited 3 s)
  UNRESPONSIVE: pause >= 6 s, VF-like >= 6 s, seizure >= 20 s, or seizure/cardiac + no breathing motion
FRDM #1 owns the vehicle response (WARN 4 s -> HAZARD -> DECEL -> STOP -> ECALL); this machine only reports.
"""
from __future__ import annotations
from dataclasses import dataclass
from common.protocol import DriverState as S, EventClass as E

DT = 0.1
# seizure 2.5 s (was 1.5): on the real belt (11 Dec), strap adjustments gave ~2 s of rhythmic 3-4 Hz chest motion plus
# pectoral muscle noise = seizure-like evidence; a convulsion lasts much longer. 2.5 s removed 2 of 3 belt-adjust false
# alarms (3.5 s removed all 3 but detection took ~4.5 s); chosen for the faster demo. Detection ~3.2-3.7 s.
CONFIRM_S = {"pause": 0.0, "rhythm": 1.5, "seizure": 2.5}   # rhythm = fast / VF-like / model cardiac (one shared timer)
CHECK_S = 0.3
CLEAR_S = 5.0              # evidence must be gone this long before ALERT -> NORMAL
UNKNOWN_EXIT_S = 2.0
SEIZURE_SEVERE_S = 20.0
VF_SEVERE_S = 6.0


@dataclass
class Output:
    state: int
    event_class: int
    confidence: int
    reason: str
    sensor_ok: bool


class DriverStateMachine:
    def __init__(self):
        self.state, self.cls = S.NORMAL, E.NONE
        self.timer = {k: 0.0 for k in CONFIRM_S}
        self.active_s = {k: 0.0 for k in CONFIRM_S}     # continuous time with evidence (for severity)
        self.no_ev_s, self.good_s = 0.0, 0.0
        self.reason, self.conf = "starting", 0
        self.last_event = ""
        self.rhythm_kind = ""

    def step(self, ev) -> Output:
        # ---------------- evidence timers
        present = {k: False for k in self.timer}
        conf = {k: 0.0 for k in self.timer}
        if ev.cardiac:
            key = "pause" if ev.cardiac == "pause" else "rhythm"
            present[key] = True; conf[key] = ev.cardiac_conf
            if key == "rhythm": self.rhythm_kind = ev.cardiac
        if ev.seizure > 0:
            present["seizure"] = True; conf["seizure"] = ev.seizure
        for k in self.timer:
            self.timer[k] = self.timer[k] + DT if present[k] else max(0.0, self.timer[k] - 2 * DT)
            self.active_s[k] = self.active_s[k] + DT if present[k] else (self.active_s[k] if self.timer[k] > 0 else 0.0)
        confirmed = [k for k in self.timer if present[k] and self.timer[k] >= CONFIRM_S[k] - 1e-9]
        suspect = [k for k in self.timer if self.timer[k] > CHECK_S and k not in confirmed]
        sensor_ok = ev.ecg_ok and ev.imu_ok
        self.good_s = self.good_s + DT if (sensor_ok and ev.warm) else 0.0
        reason = "; ".join(ev.reasons)

        # ---------------- confirmed medical event (wins over sensor faults: never hide a real event)
        if confirmed:
            k = max(confirmed, key=lambda c: conf[c])
            cls = E.SEIZURE if k == "seizure" else E.CARDIAC
            vf = k == "rhythm" and self.rhythm_kind == "vf"
            severe = ((k == "pause" and ev.cardiac_severe) or (vf and self.active_s[k] >= VF_SEVERE_S)
                      or (k == "seizure" and self.active_s[k] >= SEIZURE_SEVERE_S) or ev.apnea)
            if severe or self.state == S.UNRESPONSIVE and self.cls == cls:
                st = S.UNRESPONSIVE
                if severe and ev.apnea: reason += "; no breathing motion"
                if k == "seizure" and self.active_s[k] >= SEIZURE_SEVERE_S: reason += f"; seizure > {SEIZURE_SEVERE_S:.0f} s"
                if vf and self.active_s[k] >= VF_SEVERE_S: reason += f"; VF-like > {VF_SEVERE_S:.0f} s (pulseless)"
            else:
                st = S.ALERT
            self.no_ev_s = 0.0
            self.last_event = k
            return self._set(st, cls, int(round(100 * max(conf[k], 0.5))), reason, sensor_ok)

        # ---------------- holding a previous alert (hysteresis)
        if self.state in (S.ALERT, S.UNRESPONSIVE):
            self.no_ev_s += DT
            if self.no_ev_s < CLEAR_S:
                return self._set(self.state, self.cls, self.conf, f"holding {S(self.state).name} ({self.last_event}); "
                                 f"evidence gone for {self.no_ev_s:.1f} s" + (f"; {reason}" if reason else ""), sensor_ok)
        # ---------------- sensor fault -> UNKNOWN (no emergency from a fault alone)
        if not sensor_ok or not ev.warm or (self.state == S.UNKNOWN and self.good_s < UNKNOWN_EXIT_S):
            why = ev.fault or f"waiting for {UNKNOWN_EXIT_S:.0f} s of good signal"
            return self._set(S.UNKNOWN, E.SENSOR_FAULT if ev.warm else E.NONE, 0, why + (f"; {reason}" if reason else ""), sensor_ok)
        # ---------------- suspicion
        if suspect:
            k = max(suspect, key=lambda c: self.timer[c])
            cls = E.SEIZURE if k == "seizure" else E.CARDIAC
            return self._set(S.CHECKING, cls, int(round(100 * min(0.69, max(conf[k], 0.3)))), "checking: " + (reason or k), sensor_ok)
        if ev.artefact:
            return self._set(S.NORMAL, E.ARTEFACT, 80, reason, sensor_ok)
        return self._set(S.NORMAL, E.NONE, 90, reason or "normal rhythm", sensor_ok)

    def _set(self, st, cls, conf, reason, ok):
        self.state, self.cls, self.conf, self.reason = S(st), E(cls), conf, reason
        return Output(int(st), int(cls), int(conf), reason, bool(ok))
