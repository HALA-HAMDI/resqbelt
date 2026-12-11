#!/usr/bin/env python3
"""Step 7: live V2X of the car = signed hazard warning by radio (ESP-NOW) + eCall over MQTT/TLS.

  laptop (signs) --USB--> GATEWAY ESP32 --ESP-NOW--> NEARBY-CAR ESP32 (verifies, warns)      [hazard warning]
  laptop --MQTT/TLS (client certificate)--> broker --> emergency-centre screen, ack back        [eCall]

What is sent, driven by the supervisor's MRM phase (the same phase the car shows):
  always               TIME_BEACON once per second (signed laptop clock: the nearby car has no clock of its own)
  WARN                 nothing ("Are you OK?" is a question to the driver, not a danger for others)
  HAZARD / DECEL       HAZARD_WARNING "medical stop" twice per second (the car is slowing down and pulling over)
  STOPPED / ECALL      HAZARD_WARNING once per second; on entering ECALL the eCall is queued ONCE (the client retries it)
  back to NONE         3 x CANCEL (0.5 s apart) after a warning had been sent, so the nearby car clears its warning

Used by sim/simulator.py (--v2x COMx --ecall host). Standalone radio test without the boards:
  python tools/v2x_live.py --gateway COM8 --demo        (beacons, 10 s warning, cancel - watch the nearby car)
  python tools/v2x_live.py --ecall localhost --demo     (one eCall to the emergency centre)
"""
import argparse, json, pathlib, queue, sys, threading, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from common import protocol as P
from common.v2x_link import make_hazard, sign_beacon, wall_ms, SeqCounter, GatewayLink, DEMO_LAT, DEMO_LON, DEMO_HEADING
from common.v2x_msgs import make_ecall

VEHICLE_ID = "RQ-DEMO-01"
BEACON_S, FAST_S, SLOW_S, CANCELS, CANCEL_S = 1.0, 0.5, 1.0, 3, 0.5
Ph = P.MrmPhase


class ThreadedGateway:
    """Wraps GatewayLink so that a slow USB port never stalls the caller (the simulator's frame loop)."""
    def __init__(self, link, maxlen=20):
        self.link, self.q, self.dropped = link, queue.Queue(maxlen), 0
        threading.Thread(target=self._run, daemon=True, name="v2x-gateway").start()

    def send(self, frame):
        try: self.q.put_nowait(frame); return True
        except queue.Full: self.dropped += 1; return False

    def _run(self):
        while True:
            f = self.q.get()
            if f is None: return
            self.link.send(f)

    def close(self):
        try: self.q.put_nowait(None)
        except queue.Full: pass
        self.link.close()


class V2XUplink:
    def __init__(self, gw, ecall, priv=None, log=print, station_id=None):
        if priv is None:
            from common.keys import v2x_private
            priv = v2x_private()
        self.gw, self.ecall, self.priv, self.log = gw, ecall, priv, log
        self.seq = SeqCounter()
        self.station = station_id or 1001
        self.phase, self.speed = Ph.NONE, 0.0
        self.info = {"driver_state": "UNKNOWN", "event_class": "UNKNOWN", "hr_bpm": 0, "resp_rpm": 0}
        self.next_beacon = self.next_hazard = 0.0
        self.warned = False            # a warning was sent in this emergency (-> cancel when it is over)
        self.cancels_left, self.next_cancel = 0, 0.0
        self.ecall_sent = False
        self.n_hazard = self.n_beacon = self.n_cancel = 0

    def set_state(self, phase, speed_kmh, driver_state=None, event_class=None, hr_bpm=None, resp_rpm=None):
        phase = Ph(phase) if int(phase) in Ph._value2member_map_ else Ph.NONE
        for k, v in (("driver_state", driver_state), ("event_class", event_class), ("hr_bpm", hr_bpm), ("resp_rpm", resp_rpm)):
            if v is not None: self.info[k] = v
        if phase != self.phase:
            if phase == Ph.ECALL and not self.ecall_sent and self.ecall is not None:
                self._send_ecall(speed_kmh); self.ecall_sent = True
            if phase == Ph.NONE:
                if self.warned:
                    self.cancels_left, self.next_cancel = CANCELS, 0.0
                    self.log("V2X: emergency over - sending CANCEL to nearby vehicles")
                self.warned, self.ecall_sent = False, False
            if phase in (Ph.HAZARD, Ph.DECEL) and self.phase not in (Ph.HAZARD, Ph.DECEL) and self.gw is not None:
                self.log("V2X: broadcasting signed hazard warning (medical stop)")
            if phase >= Ph.HAZARD: self.cancels_left = 0
            self.phase, self.next_hazard = phase, 0.0
        self.speed = speed_kmh

    def _send_ecall(self, speed):
        payload = make_ecall(vehicle_id=VEHICLE_ID, timestamp_ms=int(time.time() * 1000), lat=DEMO_LAT, lon=DEMO_LON,
                             heading_deg=DEMO_HEADING, speed_kmh=round(float(speed), 1), driver_state=str(self.info["driver_state"]),
                             event_class=str(self.info["event_class"]), hr_bpm=int(self.info["hr_bpm"] or 0),
                             resp_rpm=int(self.info["resp_rpm"] or 0), mrm_phase="ECALL", occupants=1)
        try:
            self.ecall.send(payload)
        except Exception as ex:
            self.log(f"eCall: could not queue the call ({ex!r})")

    def _tx(self, frame):
        if self.gw is None: return
        try: self.gw.send(frame)
        except Exception as ex: self.log(f"V2X: send failed ({ex!r})")

    def _hazard(self, event):
        return make_hazard(self.priv, self.seq.next(), event, self.speed, 10, self.station)

    def tick(self, now=None):
        now = time.monotonic() if now is None else now
        if self.gw is None: return
        if now >= self.next_beacon - 1e-9:
            self._tx(sign_beacon(self.priv, wall_ms())); self.n_beacon += 1; self.next_beacon = now + BEACON_S
        if self.phase >= Ph.HAZARD and now >= self.next_hazard - 1e-9:
            self._tx(self._hazard(P.HazardEvent.MEDICAL_STOP)); self.n_hazard += 1; self.warned = True
            self.next_hazard = now + (FAST_S if self.phase in (Ph.HAZARD, Ph.DECEL) else SLOW_S)
        if self.cancels_left and now >= self.next_cancel - 1e-9:
            self._tx(self._hazard(P.HazardEvent.CANCEL)); self.n_cancel += 1
            self.cancels_left -= 1; self.next_cancel = now + CANCEL_S

    def close(self):
        for x in (self.gw, self.ecall):
            try:
                if x is not None: x.close()
            except Exception:
                pass


def make_uplink(gateway_port=None, ecall_host=None, ecall_port=8883, log=print):
    """Build the uplink for the simulator. Any part may be missing; nothing here blocks."""
    if not gateway_port and not ecall_host: return None
    gw = ThreadedGateway(GatewayLink(gateway_port, log=log)) if gateway_port else None
    ec_ = None
    if ecall_host:
        from common.ecall_mqtt import EcallClient
        from common.keys import tls_paths
        if all(pathlib.Path(f).exists() for f in tls_paths("vehicle")):
            ec_ = EcallClient(ecall_host, ecall_port, log=log).start()
        else:
            log("eCall: no certificates in keys/tls - run tools/make_certs.py first (eCall disabled)")
    return V2XUplink(gw, ec_, log=log)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gateway", help="COM port of the gateway ESP32 (e.g. COM8)")
    ap.add_argument("--ecall", help="broker host for the eCall (e.g. localhost)")
    ap.add_argument("--ecall-port", type=int, default=8883)
    ap.add_argument("--demo", action="store_true", help="run a demo sequence: 3 s normal, 10 s warning, eCall, cancel")
    a = ap.parse_args(argv)
    u = make_uplink(a.gateway, a.ecall, a.ecall_port)
    if u is None: ap.error("give --gateway and/or --ecall")
    plan = [(3, Ph.NONE, 0), (4, Ph.DECEL, 30), (3, Ph.STOPPED, 0), (6, Ph.ECALL, 0), (4, Ph.NONE, 0)] if a.demo else [(10**9, Ph.NONE, 0)]
    try:
        for secs, phase, speed in plan:
            print(f"-- phase {phase.name} for {secs} s")
            u.set_state(phase, speed, "UNRESPONSIVE", "SEIZURE", 112, 9)
            t_end = time.monotonic() + secs
            while time.monotonic() < t_end:
                u.tick(); time.sleep(0.05)
            print(f"   sent so far: {u.n_beacon} beacons, {u.n_hazard} warnings, {u.n_cancel} cancels")
        if a.ecall and u.ecall is not None:
            for _ in range(60):
                if u.ecall.results: break
                time.sleep(0.1)
            if not u.ecall.results: print("eCall: no acknowledgement yet (is the broker and tools/psap_screen.py running?)")
    except KeyboardInterrupt:
        pass
    u.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
