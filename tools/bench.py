#!/usr/bin/env python3
"""Step 1 bench tool: talks to FRDM #2 over its MCU-Link serial port and plays the laptop (ECU) role.

  python tools/bench.py --port COM5            (Windows)   |   --port /dev/ttyACM0  (Linux)

Sends (all SecOC-protected):  TIME_SYNC 1 Hz (the laptop is the time master), ECU HEARTBEAT 5 Hz,
                              DRIVE_CMD 20 Hz, MEDICAL_STATE 10 Hz.
Shows: every node's heartbeat, MRM phase, car speed, IDS alerts, rejected frames, logs from FRDM #2.

Commands (type + Enter):
  speed 40     simulator speed in km/h (the real car follows)
  alert        driver state ALERT  -> FRDM #1 starts "Are you OK?" (4 s)
  ok           driver presses OK   -> cancels during WARN
  unresp       driver UNRESPONSIVE -> straight to hazards + slow down + stop
  normal       driver state back to NORMAL
  unknown      driver state UNKNOWN (sensor fault) - alone it must never stop the car
  nohands      hands off the wheel (with 'unknown': no signs of life -> "Are you OK?" after 10 s)   hands = hands back on
  reset        service reset after a stop (the car stays stopped until this, or SW2 on FRDM #1)
  stats        hide / show the FRDM #2 statistics line (every 2 s)
  attack NAME  cybersecurity attack (step 3), e.g. attack stop | attack flood | attack replay-reset   ("attack" = list)
  ids          IDS counters: alerts from FRDM #1 and frames rejected by FRDM #2, per reason
  quiet / loud hide / show every received frame
  quit
"""
import argparse, collections, csv, re, sys, threading, time, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from common import protocol as P
from common.keys import secoc_key
from common.secoc import SecocSender, SecocReceiver, SecocError
from common.usb_link import VgwLink, encode_frame

PHASES = {int(v): v.name for v in P.MrmPhase}


def now_ms():
    return int(time.time() * 1000) & 0xFFFFFFFF


class Bench:
    def __init__(self, port, speed):
        key = secoc_key()
        self.tx, self.rx = SecocSender(key), SecocReceiver(key)
        self.link = VgwLink(port, on_status=lambda m: self.log(f"!!! {m}"))
        self.speed_x10, self.state, self.ok_pending = int(speed * 10), P.DriverState.NORMAL, False
        self.seen, self.phase, self.car_speed, self.ids, self.rejected = {}, 0, 0, 0, 0
        self.verbose, self.running, self.lock = False, True, threading.Lock()
        self.t0, self.logbuf, self.show_stats = time.time(), "", True
        self.init_security()

    def init_security(self, ids_log=None):
        """Step 3 state: attack send queue, frames recorded from the bus, IDS counters, optional CSV event log."""
        self.injectq, self.inject_lock = [], threading.Lock()
        self.captured = {}                              # name -> (can_id, secured frame) of real frames seen on the bus
        self.ids_by_reason = collections.Counter()      # IDS_ALERTs from FRDM #1, per reason
        self.vgw_rej = {}                               # FRDM #2 rejected frames per reason (from its stats line)
        self.failsafe_events, self.attack_sent = 0, collections.Counter()
        self._ids_last_print, self._ids_quiet = 0.0, 0
        self.ids_csv = None
        self.phase_t, self.mrm_reason, self.mrm_limit, self.hazard, self.last_ids = time.monotonic(), 0, 0xFFFF, False, None
        if ids_log:
            pathlib.Path(ids_log).parent.mkdir(parents=True, exist_ok=True)
            f = open(ids_log, "w", newline=""); self.ids_csv = csv.writer(f); self._ids_file = f
            self.ids_csv.writerow(["t_s", "source", "event", "detail", "mrm_phase", "car_kmh"])

    def event(self, source, ev, detail=""):
        if self.ids_csv:
            self.ids_csv.writerow([f"{time.time() - self.t0:.3f}", source, ev, detail, PHASES.get(self.phase, self.phase), f"{self.car_speed:.1f}"])
            self._ids_file.flush()

    def inject(self, due_s, usb_bytes, label):
        """Queue one attack frame (already USB-encoded) to go out with the first send cycle after time.monotonic() >= due_s."""
        with self.inject_lock:
            self.injectq.append((due_s, usb_bytes, label))

    def drain_inject(self, out, budget=40):
        """Add due attack frames to this 50 ms cycle (max `budget` = 800 frames/s, the serial link stays below ~75 %)."""
        if not self.injectq: return
        now = time.monotonic()
        with self.inject_lock:
            self.injectq.sort(key=lambda x: x[0])
            k = 0
            while k < len(self.injectq) and k < budget and self.injectq[k][0] <= now: k += 1
            due, self.injectq = self.injectq[:k], self.injectq[k:]
        for _, b, label in due:
            out.append(b); self.attack_sent[label] += 1

    def attack(self, name):
        from tools.attacks import Attacker, CATALOG
        if name not in CATALOG:
            print("  attacks:"); [print(f"    {k:13s} {v[0]}  -> expected: {v[1]}") for k, v in CATALOG.items()]; return 0
        try:
            n = Attacker(self, now_ms).run(name)
        except LookupError as e:
            print(f"  {e}"); return 0
        self.log(f"### ATTACK {name}: {CATALOG[name][0]} ({n} frames)"); self.event("attacker", "attack", f"{name} ({n} frames)")
        return n

    def frame(self, msg):
        cid = 0x200 + msg.node if isinstance(msg, P.HeartbeatMsg) else msg.CAN_ID
        sec = self.tx.protect(cid, msg.pack(), now_ms())
        # what an attacker on the bus would record (for the replay attacks)
        if isinstance(msg, P.MedicalStateMsg) and msg.state == P.DriverState.ALERT: self.captured["med_alert"] = (cid, sec)
        if isinstance(msg, P.DriverResponseMsg) and msg.ok_pressed == P.DriverResponse.RESET: self.captured["reset"] = (cid, sec)
        return encode_frame(P.UsbType.CAN_TX, cid, sec)

    def log(self, text):
        print(f"\n  [{time.time() - self.t0:7.2f} s] {text}", flush=True)

    def writer(self):
        k = 0; next_t = time.monotonic(); last = next_t
        while self.running:
            out = []
            # snapshot BEFORE building MEDICAL_STATE: a RESET must reach FRDM #1 after a medical frame that already shows
            # the new driver state, otherwise FRDM #1 resets and at once asks again (it still sees the old ALERT)
            rp = getattr(self, "reset_pending", False) and k % 2 == 0
            if k % 20 == 0: out.append(self.frame(P.TimeSyncMsg(master_time_ms=now_ms())))
            if k % 4 == 0: out.append(self.frame(P.HeartbeatMsg(node=P.NodeId.ECU, uptime_ms=int((time.time() - self.t0) * 1000), status=0)))
            if k % 2 == 0: out.append(self.frame(P.MedicalStateMsg(state=self.state, event_class=(P.EventClass.SEIZURE if self.state in (P.DriverState.ALERT, P.DriverState.UNRESPONSIVE) else P.EventClass.SENSOR_FAULT if self.state == P.DriverState.UNKNOWN else 0),
                                                                   confidence_pct=90 if self.state in (P.DriverState.ALERT, P.DriverState.UNRESPONSIVE) else 0, hands=getattr(self, "hands", P.HandsOn.ON),
                                                                   sensor_ok=int(self.state != P.DriverState.UNKNOWN), hr_bpm=72, resp_rpm=15)))
            out.append(self.frame(P.DriveCmdMsg(speed_kmh_x10=self.speed_x10, steer_pct=0)))
            if self.ok_pending: out.append(self.frame(P.DriverResponseMsg(ok_pressed=P.DriverResponse.OK))); self.ok_pending = False
            if rp: out.append(self.frame(P.DriverResponseMsg(ok_pressed=P.DriverResponse.RESET))); self.reset_pending = False
            self.drain_inject(out)                              # step 3: attack frames, if any
            self.link.write(b"".join(out))                  # one USB write per 50 ms cycle
            now = time.monotonic()
            if now - last > 0.25: self.log(f"[bench] laptop send loop paused {int((now - last) * 1000)} ms (laptop side, not the boards)")
            last = now; k += 1
            next_t += 0.05
            time.sleep(max(0.0, next_t - time.monotonic()))
            if time.monotonic() - next_t > 0.5: next_t = time.monotonic()   # do not try to "catch up" after a long pause

    def reader(self):
        while self.running:
            try:
                self._read_once()
            except Exception as e:                       # never let the reader thread die silently
                print(f"\n  [bench] reader error: {type(e).__name__}: {e}")
            time.sleep(0.005)

    def _read_once(self):
        if True:
            for ftype, cid, data in self.link.poll():
                if ftype == P.UsbType.LOG:                       # long messages arrive in several chunks ending with \n
                    self.logbuf += data.decode(errors="replace")
                    if self.logbuf.endswith("\n") or len(data) < 60:
                        txt = self.logbuf.strip(); self.logbuf = ""
                        self.parse_vgw(txt)
                        if txt.startswith("VGW stats") and not self.show_stats: continue
                        self.log(f"[FRDM#2] {txt}")
                    continue
                cls = P.message_class(cid)
                if cls is None:
                    print(f"\n  unknown id 0x{cid:03X}"); continue
                if not cls.SECURED:
                    continue
                try:
                    pl = self.rx.verify(cid, data[:cls.SIZE + P.SECOC_TRAILER_LEN], now_ms())
                except SecocError as e:
                    self.rejected += 1
                    if self.verbose: print(f"\n  laptop rejected {e}")
                    continue
                m = cls.unpack(pl)
                if isinstance(m, P.HeartbeatMsg): self.seen[P.NodeId(m.node).name] = time.time()
                elif isinstance(m, P.MrmPhaseMsg):
                    if m.phase != self.phase:
                        lim = "none" if m.target_speed_kmh_x10 == 0xFFFF else "%.0f km/h" % (m.target_speed_kmh_x10 / 10)
                        haz = "ON" if m.hazard_on else "off"
                        why = P.MrmReason(m.reason).name if m.reason in P.MrmReason._value2member_map_ else m.reason
                        self.log(f">>> MRM {PHASES[self.phase]} -> {PHASES[m.phase]}  [{why}]  (limit {lim}, hazards {haz})")
                    if m.phase != self.phase: self.event("FRDM#1", "MRM", f"{PHASES[self.phase]}->{PHASES.get(m.phase, m.phase)}")
                    if m.phase != self.phase: self.phase_t = time.monotonic()
                    self.mrm_reason, self.mrm_limit, self.hazard = m.reason, m.target_speed_kmh_x10, bool(m.hazard_on)
                    if m.phase == P.MrmPhase.ECALL: self.captured["mrm_ecall"] = (cid, bytes(data[:cls.SIZE + P.SECOC_TRAILER_LEN]))
                    self.phase = m.phase
                elif isinstance(m, P.VehicleStatusMsg): self.car_speed, self.wheel_rpm = m.speed_kmh_x10 / 10, m.wheel_rpm
                elif isinstance(m, P.IdsAlertMsg):
                    self.ids += 1
                    why = P.IdsReason(m.reason).name if m.reason in P.IdsReason._value2member_map_ else str(m.reason)
                    self.ids_by_reason[why] += 1; self.event("FRDM#1", "IDS_ALERT", f"{why} 0x{m.bad_can_id:03X}")
                    self.last_ids = (time.monotonic(), why, m.bad_can_id)
                    if time.time() - self._ids_last_print >= 1.0 or why == "FLOOD":     # a flood must not flood the console
                        more = f"  (+{self._ids_quiet} more alerts)" if self._ids_quiet else ""
                        self.log(f"!!! IDS_ALERT from FRDM #1: {why} on 0x{m.bad_can_id:03X}{more}")
                        self._ids_last_print, self._ids_quiet = time.time(), 0
                    else:
                        self._ids_quiet += 1
                elif isinstance(m, P.StopCmdMsg):
                    self.captured["stop"] = (cid, bytes(data[:cls.SIZE + P.SECOC_TRAILER_LEN]))
                    self.log(">>> signed STOP_CMD seen on the bus")
                if self.verbose: print(f"  rx 0x{cid:03X} {m}")

    def parse_vgw(self, txt):
        """Pick the security counters out of FRDM #2's log lines."""
        if txt.startswith("VGW FAILSAFE"):
            self.failsafe_events += 1; self.event("FRDM#2", "FAILSAFE", txt)
        m = re.search(r"rejects (\d+) \(mac (\d+) rep (\d+) late (\d+) unk (\d+) spoof (\d+)\)", txt)
        if m:
            new = dict(zip(("total", "BAD_MAC", "REPLAY", "LATE", "UNKNOWN_ID", "SPOOFED_ID"), map(int, m.groups())))
            if new != self.vgw_rej: self.event("FRDM#2", "rejected", " ".join(f"{k} {v}" for k, v in new.items()))
            self.vgw_rej = new

    def print_ids(self):
        print("  IDS alerts from FRDM #1: " + (", ".join(f"{k} {v}" for k, v in sorted(self.ids_by_reason.items())) or "none"))
        print("  rejected by FRDM #2 (since its boot, updated every 2 s): " + (", ".join(f"{k} {v}" for k, v in self.vgw_rej.items()) or "no stats yet"))
        print("  attack frames sent: " + (", ".join(f"{k} {v}" for k, v in self.attack_sent.items()) or "none"))

    def status(self):
        """Print a short status line (fits an 80-column window) only when something changes."""
        last = None
        while self.running:
            alive = " ".join(f"{n}:{'OK' if time.time() - self.seen.get(n, 0) < 0.6 else '--'}" for n in ("SUP", "VGW"))
            line = (f"{alive} | {PHASES[self.phase]:7s} | car {self.car_speed:3.0f}/{self.speed_x10/10:.0f} km/h "
                    f"| {self.state.name:12s} | IDS {self.ids} rej {self.rejected}")
            if line != last:
                print("  " + line, flush=True); last = line
            time.sleep(0.5)

    def run(self):
        for f in (self.writer, self.reader, self.status):
            threading.Thread(target=f, daemon=True).start()
        print("Commands" + __doc__.split("Commands")[1])
        print("Status: nodes alive | MRM phase | car speed / commanded speed | driver state | IDS alerts, rejected frames\n")
        try:
            for line in sys.stdin:
                c = line.split()
                if not c: continue
                if c[0] == "speed": self.speed_x10 = int(float(c[1]) * 10)
                elif c[0] == "alert": self.state = P.DriverState.ALERT
                elif c[0] == "unresp": self.state = P.DriverState.UNRESPONSIVE
                elif c[0] == "normal": self.state = P.DriverState.NORMAL
                elif c[0] == "unknown": self.state = P.DriverState.UNKNOWN
                elif c[0] == "nohands": self.hands = P.HandsOn.OFF
                elif c[0] == "hands": self.hands = P.HandsOn.ON
                elif c[0] == "ok": self.ok_pending = True; self.state = P.DriverState.NORMAL
                elif c[0] == "reset": self.reset_pending = True; self.state = P.DriverState.NORMAL
                elif c[0] == "loud": self.verbose = True
                elif c[0] == "quiet": self.verbose = False
                elif c[0] == "attack": self.attack(c[1] if len(c) > 1 else "")
                elif c[0] == "ids": self.print_ids()
                elif c[0] == "stats": self.show_stats = not self.show_stats; print(f"  stats lines {'ON' if self.show_stats else 'OFF'}")
                elif c[0] == "quit": break
        except KeyboardInterrupt:
            pass
        self.running = False; time.sleep(0.1); self.link.close()


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", required=True, help="FRDM #2 serial port (COM5, /dev/ttyACM0) or socket://localhost:5555 for tools/virtual_frdm.py")
    ap.add_argument("--speed", type=float, default=0, help="initial simulator speed, km/h")
    ap.add_argument("--ids-log", help="CSV log of attacks, IDS alerts, rejections and MRM changes (e.g. results/attacks/ids_log.csv)")
    a = ap.parse_args()
    b = Bench(a.port, a.speed)
    if a.ids_log: b.init_security(a.ids_log)
    b.run()
