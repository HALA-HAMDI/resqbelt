#!/usr/bin/env python3
"""Live medical ECU: belt stream (fake or real) -> MedicalEcu -> MEDICAL_STATE (CAN 0x080, SecOC) to the FRDM boards.

  python tools/virtual_frdm.py                                            # terminal 1 (or use the real boards)
  python tools/ecu_live.py --port socket://localhost:5555                 # terminal 2: fake belt, normal driving
  python tools/ecu_live.py --port COM5 --speed 30                          # real boards (FRDM #2 MCU-Link port)
  python tools/ecu_live.py --port none --belt fake:seizure_demo            # no boards: ECU view only
  python tools/ecu_live.py --port COM5 --belt ble                          # REAL BELT over Bluetooth -> ECU -> real boards
  python tools/ecu_live.py --port none --belt ble                          # real belt, ECU view only (no boards)
  python tools/ecu_live.py --port none --belt replay:data/rec/quiet_1.npz  # replay an own recording (belt_monitor --record)
  python tools/ecu_live.py --port socket://localhost:5555 --belt udp:5601  # packets from tools/fake_belt.py --udp
Like tools/bench.py it is the laptop role on the bus: TIME_SYNC 1 Hz (time master), ECU HEARTBEAT 5 Hz,
DRIVE_CMD 20 Hz (unless --no-drive, when the simulator sends it), MEDICAL_STATE 10 Hz from the ECU.

Commands (type + Enter):
  inject seizure [s]   inject an event into the live belt stream (also: pause, vt, vf, leads_off, flatline,
                       packet_loss, imu_error) - see ecu/injection.py
  stop                 stop the injected event
  ok                   driver presses OK (DRIVER_RESPONSE, cancels "Are you OK?" during WARN)
  reset                service reset after a stop (the car stays stopped until this, or SW2 on FRDM #1)
  speed 40             simulator speed in km/h          hands on|off|erratic   hands-on-wheel value sent in MEDICAL_STATE
  why                  print the full reason of the current decision       quit
  attack NAME          cybersecurity attack on the bus (step 3; "attack" alone lists them)    ids   IDS counters
"""
import argparse, csv, queue, socket, sys, threading, time, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from common import protocol as P
from ecu.pipeline import MedicalEcu, DEFAULT_MODEL
from ecu.injection import Injector, KINDS
from tools.bench import Bench, now_ms, PHASES
from tools.fake_belt import FakeBelt


class _NoLink:
    """--port none: nothing is sent; the ECU runs alone."""
    class _Ser:
        def write(self, b): pass
        def close(self): pass
    def __init__(self): self.ser = self._Ser()
    def poll(self): return iter(())
    def close(self): pass


class UdpBelt:
    """Receives sealed belt packets (AES-GCM, as from the ESP32 / fake_belt.py --udp) and decrypts them."""
    def __init__(self, port, key=None):
        from common.belt_crypto import BeltReceiver
        from common.keys import belt_key
        self.rx = BeltReceiver(key or belt_key()); self.q = queue.Queue(); self.received = 0
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); self.sock.bind(("0.0.0.0", port)); self.sock.settimeout(0.5)
        threading.Thread(target=self._run, daemon=True).start()
        self.truth = "?"

    def _run(self):
        while True:
            try: pkt, _ = self.sock.recvfrom(2048)
            except socket.timeout: continue
            s = self.rx.open(pkt)
            if s is not None: self.q.put(s); self.received += 1

    @property
    def rejected(self): return self.rx.rejected          # forged / modified / replayed packets

    def get(self):
        """All packets received since the last call ([] = none this period)."""
        out = []
        while not self.q.empty(): out.append(self.q.get_nowait())
        return out


class JitterBuffer:
    """Turns bursty arrivals (BLE often delivers 2 packets at once, then none) into a steady 1 packet / 100 ms.
    Waits until `depth` packets are queued (<= depth x 100 ms extra latency), then releases one per call; if the queue
    grows (we fell behind), it releases extra packets so the latency never builds up. Empty queue = a real gap."""
    def __init__(self, depth=2, max_depth=5):
        self.q, self.depth, self.max_depth, self.primed = queue.Queue(), depth, max_depth, False

    def put(self, s): self.q.put(s)

    def get(self):
        n = self.q.qsize()
        if not self.primed:
            if n < self.depth: return []
            self.primed = True
        if n == 0:
            self.primed = False            # starved: re-prime, report the gap to the ECU
            return []
        k = 1 + max(0, n - self.max_depth)
        return [self.q.get_nowait() for _ in range(k)]


class BleBelt:
    """The real belt (ESP32) over Bluetooth LE: common.belt_link.BeltLink in a background asyncio thread."""
    truth = "real"

    def __init__(self, address=None):
        import asyncio
        from common.belt_link import BeltStats, BeltLink
        from common.keys import belt_key
        self.buf = JitterBuffer()
        self.stats = BeltStats(belt_key())
        self.link = BeltLink(self.stats, on_sample=self.buf.put, on_status=lambda m: print(f"\n  [belt] {m}", flush=True), address=address)
        threading.Thread(target=lambda: asyncio.run(self.link.run()), daemon=True).start()

    def get(self): return self.buf.get()

    @property
    def rejected(self): return self.stats.rejected


class ReplayBelt:
    """Replays a recording made with tools/belt_monitor.py --record (.npz) as a live belt stream, in real time, looping."""
    def __init__(self, path, loop=True):
        import numpy as np
        from common.belt_crypto import BeltSample
        d = np.load(path)
        self.truth = str(d["label"]) if "label" in d.files else "replay"
        ecg, imu, flags, seq = d["ecg"], d["imu"], d["flags"], d["seq"]
        n = min(len(seq), len(ecg) // P.BLE_ECG_PER_PACKET, len(imu) // P.BLE_IMU_PER_PACKET)
        self.samples = [BeltSample(P.NodeId.BELT, int(seq[i]), 0,
                                   [int(v) for v in ecg[i * P.BLE_ECG_PER_PACKET:(i + 1) * P.BLE_ECG_PER_PACKET]],
                                   [[int(v) for v in row] for row in imu[i * P.BLE_IMU_PER_PACKET:(i + 1) * P.BLE_IMU_PER_PACKET]],
                                   int(flags[i])) for i in range(n)]
        self.i, self.loop, self.offset = 0, loop, 0

    def get(self):
        if self.i >= len(self.samples):
            if not self.loop: return []
            self.i = 0; self.offset += self.samples[-1].seq - self.samples[0].seq + 1   # keep seq increasing
        s = self.samples[self.i]; self.i += 1
        from dataclasses import replace
        return [replace(s, seq=s.seq + self.offset)]


class FakeSource:
    def __init__(self, scenario, subject):
        self.fb = FakeBelt(scenario, subject=subject, loop=True)

    @property
    def truth(self): return self.fb.truth

    def get(self):
        s = next(self.fb)
        return [s] if s is not None else []


class EcuLive(Bench):
    def __init__(self, port, belt, speed=0.0, drive=True, model=DEFAULT_MODEL, log=None, quiet=False):
        if port == "none":
            from common.keys import secoc_key
            from common.secoc import SecocSender, SecocReceiver
            try: key = secoc_key()
            except FileNotFoundError: key = bytes(16)
            self.tx, self.rx, self.link = SecocSender(key), SecocReceiver(key), _NoLink()
            self.speed_x10, self.state, self.ok_pending = int(speed * 10), P.DriverState.NORMAL, False
            self.seen, self.phase, self.car_speed, self.ids, self.rejected = {}, 0, 0, 0, 0
            self.verbose, self.running, self.lock = False, True, threading.Lock()
            self.t0, self.logbuf, self.show_stats = time.time(), "", True
            self.init_security()
        else:
            super().__init__(port, speed)
        self.belt, self.drive, self.quiet = belt, drive, quiet
        self.ecu, self.inj = MedicalEcu(model), Injector()
        self.a, self.k, self.last_key = None, 0, None
        self.logf = csv.writer(open(log, "w", newline="")) if log else None
        if self.logf: self.logf.writerow(["t_s", "truth", "injected", "state", "event_class", "confidence", "hr_bpm", "resp_rpm", "sensor_ok", "proc_ms", "reason"])
        self.msgs_sent, self.proc = 0, []

    # one ECU update (every 100 ms)
    def request_service_reset(self):
        """Operator key R: stop the injected event, restart the ECU at NORMAL, THEN send RESET to FRDM #1 (done in
        ecu_step, so the supervisor never receives RESET right after an old ALERT / UNRESPONSIVE state)."""
        self.svc_reset = True

    def ecu_step(self):
        if getattr(self, "svc_reset", False):
            self.svc_reset = False
            self.inj.stop(); self.ecu.service_reset(); self.reset_pending = True
        pkts = self.belt.get()
        a = None
        if not pkts: a = self.ecu.feed(None)                   # nothing received in this 100 ms period
        for s in pkts: a = self.ecu.feed(self.inj.apply(s))
        self.a = a; self.proc.append(a.proc_ms); self.proc = self.proc[-100:]
        key = (a.state, a.event_class)
        if key != self.last_key and not self.quiet:
            self.log(f"ECU {a.state_name:12s} {a.class_name:12s} conf {a.confidence:3d}%  HR {a.hr_bpm:3d}  resp {a.resp_rpm:2d}  "
                     f"(truth {self.belt.truth}, injected {self.inj.status}) | {a.reason[:150]}")
        self.last_key = key
        if self.logf: self.logf.writerow([a.t_s, self.belt.truth, self.inj.status, a.state_name, a.class_name, a.confidence, a.hr_bpm, a.resp_rpm, int(a.sensor_ok), f"{a.proc_ms:.2f}", a.reason])
        return a

    def prewarm(self, seconds):
        """Run the ECU on `seconds` of belt data immediately (no sending) - used by tests."""
        for _ in range(int(seconds * 10)): self.ecu_step()

    def cycle(self, k):
        """One 50 ms cycle: same frames as bench.py, MEDICAL_STATE from the ECU."""
        out = []
        a = self.ecu_step() if k % 2 == 0 else None              # FIRST the (slow) ECU, THEN stamp the frames: none may
        self.cycle_t = time.monotonic()                          # leave > 100 ms after its time stamp (LATE)
        if k % 20 == 0: out.append(self.frame(P.TimeSyncMsg(master_time_ms=now_ms())))
        if k % 4 == 0: out.append(self.frame(P.HeartbeatMsg(node=P.NodeId.ECU, uptime_ms=int((time.time() - self.t0) * 1000), status=0)))
        if a is not None:
            out.append(self.frame(self.ecu.to_msg(a))); self.msgs_sent += 1
        if self.drive: out.append(self.frame(P.DriveCmdMsg(speed_kmh_x10=self.speed_x10, steer_pct=0)))
        if self.ok_pending: out.append(self.frame(P.DriverResponseMsg(ok_pressed=P.DriverResponse.OK))); self.ok_pending = False
        if getattr(self, "reset_pending", False) and k % 2 == 0:      # after this cycle's MEDICAL_STATE (see bench.py)
            out.append(self.frame(P.DriverResponseMsg(ok_pressed=P.DriverResponse.RESET))); self.reset_pending = False
        self.drain_inject(out)                                   # step 3: attack frames, if any
        self.link.write(b"".join(out))

    def writer(self):
        k = 0; next_t = time.monotonic()
        while self.running:
            try: self.cycle(k)
            except Exception as e: print(f"\n  [ecu_live] cycle error: {type(e).__name__}: {e}")   # never stop sending
            k += 1
            next_t += 0.05
            time.sleep(max(0.0, next_t - time.monotonic()))
            if time.monotonic() - next_t > 0.5: next_t = time.monotonic()

    def status(self):
        while self.running:
            time.sleep(1.0)
            if self.a is None or self.quiet: continue
            a = self.a
            alive = " ".join(f"{n}:{'OK' if time.time() - self.seen.get(n, 0) < 0.6 else '--'}" for n in ("SUP", "VGW"))
            print(f"  {a.t_s:7.1f}s {a.state_name:12s} {a.class_name:12s} HR {a.hr_bpm:3d} resp {a.resp_rpm:2d} | {alive} MRM {PHASES[self.phase]:7s} "
                  f"car {self.car_speed:3.0f} km/h | ECU {sum(self.proc) / len(self.proc):4.1f} ms | inj {self.inj.status}"
                  + (f" | belt rejected {self.belt.rejected}" if hasattr(self.belt, "rejected") else ""), flush=True)

    def run(self):
        threads = [self.writer, self.status] + ([self.reader] if not isinstance(self.link, _NoLink) else [])
        for f in threads: threading.Thread(target=f, daemon=True).start()
        print(f"ECU mode: {self.ecu.mode}")
        print("Commands" + __doc__.split("Commands")[1])
        try:
            for line in sys.stdin:
                c = line.split()
                if not c: continue
                if c[0] == "inject" and len(c) > 1:
                    try: print(f"  injecting {c[1]} ({self.inj.start(c[1], float(c[2]) if len(c) > 2 else None)})")
                    except ValueError as e: print(" ", e)
                elif c[0] == "stop": self.inj.stop(); print("  injection stopped")
                elif c[0] == "ok": self.ok_pending = True
                elif c[0] == "reset": self.reset_pending = True
                elif c[0] == "speed": self.speed_x10 = int(float(c[1]) * 10)
                elif c[0] == "hands" and len(c) > 1: self.ecu.hands = {"on": P.HandsOn.ON, "off": P.HandsOn.OFF, "erratic": P.HandsOn.ERRATIC}[c[1]]
                elif c[0] == "why" and self.a: print("  " + self.a.reason)
                elif c[0] == "attack": self.attack(c[1] if len(c) > 1 else "")
                elif c[0] == "ids": self.print_ids()
                elif c[0] == "quit": break
                else: print("  ? commands: inject <" + "|".join(KINDS) + "> [s], stop, ok, reset, speed N, hands on|off|erratic, why, attack NAME, ids, quit")
        except KeyboardInterrupt:
            pass
        self.running = False; time.sleep(0.15); self.link.close()


def make_belt(spec, subject):
    if spec.startswith("fake"):
        return FakeSource(spec.split(":", 1)[1] if ":" in spec else "normal:600", subject)
    if spec.startswith("udp"):
        return UdpBelt(int(spec.split(":", 1)[1]))
    if spec == "ble" or spec.startswith("ble:"):
        return BleBelt(spec.split(":", 1)[1] if ":" in spec else None)
    if spec.startswith("replay:"):
        return ReplayBelt(spec.split(":", 1)[1])
    sys.exit(f"unknown --belt {spec}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", required=True, help="FRDM #2 port (COM5, /dev/ttyACM0), socket://localhost:5555 (virtual boards) or none")
    ap.add_argument("--belt", default="fake:normal:600",
                    help="ble (real belt) | ble:<address> | replay:<recording.npz> | fake:<scenario or preset> | udp:<port>  (default: fake normal driving)")
    ap.add_argument("--subject", type=int, default=0, help="fake belt: simulated driver")
    ap.add_argument("--speed", type=float, default=30.0, help="simulator speed km/h (DRIVE_CMD)")
    ap.add_argument("--no-drive", action="store_true", help="do not send DRIVE_CMD (the simulator does)")
    ap.add_argument("--model", default=str(DEFAULT_MODEL))
    ap.add_argument("--log", help="CSV log of every ECU decision")
    a = ap.parse_args()
    EcuLive(a.port, make_belt(a.belt, a.subject), a.speed, not a.no_drive, a.model, a.log).run()
