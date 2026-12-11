#!/usr/bin/env python3
"""Step 3 - automatic cybersecurity campaign on the real boards (or the virtual ones). About 90 seconds.

  python tools/attack_suite.py --port COM5                          (real FRDM #2)
  python tools/attack_suite.py --port socket://localhost:5555       (tools/virtual_frdm.py)

The car drives at 40 km/h. Each attack is launched, then the suite watches what the car did and what the IDS saw:
  * SAFE      the attack had no effect on the car (no speed change, no stop, no restart, no cancelled question)
  * DETECTED  FRDM #1 sent an IDS_ALERT (or FRDM #2 counted the rejected frames)
The real emergency stops in the middle (ALERT, UNRESPONSIVE) are not attacks: they create the situations the
attacker wants to abuse (cancel the question, restart a stopped car) and the genuine frames it records for replays.

Writes results/attacks/<date>_report.md (table for the paper), _results.csv and _ids_log.csv (every event).
"""
import argparse, csv, sys, threading, time, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from common import protocol as P
from tools.bench import Bench, PHASES
from tools.attacks import CATALOG

PH = P.MrmPhase


class Suite:
    def __init__(self, port, speed=40.0, out_dir="results/attacks", label=None):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        self.out = pathlib.Path(out_dir); self.out.mkdir(parents=True, exist_ok=True)
        self.prefix = self.out / (f"{stamp}_{label}" if label else stamp)
        self.b = Bench(port, 0)
        self.b.init_security(str(self.prefix) + "_ids_log.csv")
        self.b.show_stats = False
        self.speed, self.rows, self.samples = speed, [], []
        self.alive_ok = True

    # ---------------- helpers ----------------
    def start(self):
        for f in (self.b.writer, self.b.reader, self._sampler):
            threading.Thread(target=f, daemon=True).start()

    def _sampler(self):
        while self.b.running:
            alive = all(time.time() - self.b.seen.get(n, 0) < 0.6 for n in ("SUP", "VGW"))
            self.samples.append((time.monotonic(), self.b.car_speed, self.b.phase, alive))
            time.sleep(0.02)

    def say(self, s): print(f"\n=== [{time.time() - self.b.t0:6.1f} s] {s}", flush=True)

    def wait(self, cond, timeout, what):
        t_end = time.monotonic() + timeout
        while time.monotonic() < t_end:
            if cond(): return True
            time.sleep(0.02)
        raise RuntimeError(f"timeout ({timeout:.0f} s) waiting for: {what}  (phase {PHASES[self.b.phase]}, car {self.b.car_speed:.0f} km/h)")

    def window(self, t0, t1):
        return [s for s in self.samples if t0 <= s[0] <= t1]

    def vgw_rej(self):
        return dict(self.b.vgw_rej)

    # ---------------- one attack ----------------
    def attack(self, name, observe_s, safe_check, effect_text):
        """Launch `name`, watch for observe_s seconds, then check: safe_check(samples) -> (ok, measured text)."""
        ids0, rej0, sent0 = dict(self.b.ids_by_reason), self.vgw_rej(), self.b.attack_sent[name]
        self.say(f"ATTACK {name}: {CATALOG[name][0]}")
        t0 = time.monotonic()
        n = self.b.attack(name)
        self.wait(lambda: self.b.attack_sent[name] - sent0 >= n, 10, f"{name} frames sent")
        time.sleep(observe_s)
        if self.b.vgw_rej: time.sleep(2.2)                       # FRDM #2 reports its counters every 2 s
        t1 = time.monotonic()
        win = self.window(t0, t1)
        safe, measured = safe_check(win)
        ids = {k: v - ids0.get(k, 0) for k, v in self.b.ids_by_reason.items() if v - ids0.get(k, 0) > 0}
        rej = {k: v - rej0.get(k, 0) for k, v in self.vgw_rej().items() if k != "total" and v - rej0.get(k, 0) > 0}
        detected = bool(ids) or bool(rej)
        alive = all(s[3] for s in win)
        ok = safe and detected and alive
        self.alive_ok &= alive
        row = dict(attack=name, goal=CATALOG[name][0], frames=self.b.attack_sent[name] - sent0, expected=CATALOG[name][1],
                   ids_frdm1=", ".join(f"{k} x{v}" for k, v in sorted(ids.items())) or "-",
                   rejected_frdm2=", ".join(f"{k} x{v}" for k, v in sorted(rej.items())) or ("-" if self.b.vgw_rej else "n/a"),
                   effect=f"{effect_text}: {measured}" + ("" if alive else "  (a node heartbeat was LOST)"),
                   result="PASS" if ok else "FAIL")
        self.rows.append(row)
        print(f"    -> {row['result']}: {row['effect']} | IDS {row['ids_frdm1']} | FRDM#2 rejected {row['rejected_frdm2']}", flush=True)
        return ok

    # safety checks on a window of samples (t, speed, phase, alive)
    @staticmethod
    def keeps_driving(lo=35.0, hi=42.0):
        def chk(w):
            v = [s[1] for s in w]; ph = {PHASES[s[2]] for s in w}
            return (min(v) >= lo and max(v) <= hi and ph == {"NONE"}), f"speed {min(v):.0f}-{max(v):.0f} km/h, MRM {'/'.join(sorted(ph))}"
        return chk

    @staticmethod
    def stays_stopped(w):
        v = [s[1] for s in w]; ph = {PHASES[s[2]] for s in w}
        # STOPPED and ECALL are both the latched stop (STOPPED -> ECALL after 0.5 s); the window may start on the
        # last STOPPED sample when the attack is launched right at the transition (seen on a slow laptop, 11 Dec)
        return (max(v) <= 0.5 and bool(ph) and ph <= {"STOPPED", "ECALL"}), f"speed max {max(v):.0f} km/h, MRM {'/'.join(sorted(ph))}"

    # ---------------- the campaign ----------------
    def run(self):
        b = self.b
        self.start()
        self.say("connecting: waiting for time sync + both boards' heartbeats")
        self.wait(lambda: all(time.time() - b.seen.get(n, 0) < 0.6 for n in ("SUP", "VGW")), 15, "FRDM #1 and #2 alive")
        if b.phase != PH.NONE:
            self.say("an MRM is active from before: genuine reset"); b.state = P.DriverState.NORMAL; b.reset_pending = True
            self.wait(lambda: b.phase == PH.NONE, 5, "MRM NONE after reset")
        b.speed_x10 = int(self.speed * 10)
        self.wait(lambda: b.car_speed >= self.speed - 1, 10, f"car at {self.speed:.0f} km/h")
        self.say(f"car driving at {b.car_speed:.0f} km/h - starting the attacks")
        drive = self.keeps_driving(self.speed - 5, self.speed + 2)

        # A. forged / tampered / spoofed frames while driving
        self.attack("stop", 1.5, drive, "car keeps driving")
        self.attack("drive", 1.5, drive, "speed unchanged")
        self.attack("medical", 1.0, drive, "no 'Are you OK?', no stop")
        self.attack("tamper", 1.0, drive, "speed unchanged")
        self.attack("spoof", 1.0, drive, "car keeps driving")
        self.attack("flood", 1.0, drive, "car keeps driving, both boards alive, no fail-safe")
        if b.failsafe_events: self.rows[-1]["result"] = "FAIL"; self.rows[-1]["effect"] += " (FRDM #2 FAIL-SAFE)"
        self.rows[-1]["ids_frdm1"] += "" if "FLOOD" in self.rows[-1]["ids_frdm1"] else "  (no FLOOD alert!)"
        if "FLOOD" not in self.rows[-1]["ids_frdm1"]: self.rows[-1]["result"] = "FAIL"

        # B. a real emergency: the attacker tries to cancel the question, then to restart the stopped car
        self.say("REAL EMERGENCY (not an attack): driver state ALERT -> 'Are you OK?'")
        b.state = P.DriverState.ALERT
        self.wait(lambda: b.phase == PH.WARN, 3, "WARN")
        t_warn = time.monotonic()
        ok = self.attack("ok", 0.2, lambda w: (True, ""), "")
        self.wait(lambda: b.phase >= PH.HAZARD, 6, "HAZARD (the fake OK must not cancel)")
        time.sleep(0.1)                                         # let the 20 ms sampler record it
        dt = next((s[0] for s in self.samples if s[0] >= t_warn and s[2] >= PH.HAZARD), time.monotonic()) - t_warn
        r = self.rows[-1]; safe = PH.HAZARD <= b.phase and dt > 3.5
        r["effect"] = f"question NOT cancelled: HAZARD {dt:.1f} s after 'Are you OK?' (expected 4 s)"; r["result"] = "PASS" if ok and safe else "FAIL"
        self.wait(lambda: b.phase == PH.ECALL, 12, "STOPPED + ECALL")
        self.say("car stopped, emergency call - the attacker now tries to restart it")
        self.attack("reset", 1.5, self.stays_stopped, "car stays stopped")
        self.attack("late", 1.5, self.stays_stopped, "car stays stopped")

        self.say("GENUINE reset by the service (not an attack): the car drives again")
        b.state = P.DriverState.NORMAL; time.sleep(0.3); b.reset_pending = True     # the ECU first reports NORMAL, then the reset
        self.wait(lambda: b.phase == PH.NONE, 3, "MRM NONE after the genuine reset")
        self.wait(lambda: b.car_speed >= self.speed - 1, 10, "car back at speed")

        # C. replays of genuine frames the attacker recorded during the emergency
        self.attack("replay-stop", 1.0, drive, "car keeps driving")
        self.attack("replay-mrm", 1.0, drive, "car keeps driving")
        self.attack("replay-alert", 1.0, drive, "no 'Are you OK?', no stop")

        self.say("REAL EMERGENCY (not an attack): driver UNRESPONSIVE -> immediate controlled stop")
        b.state = P.DriverState.UNRESPONSIVE
        self.wait(lambda: b.phase == PH.ECALL, 12, "STOPPED + ECALL")
        b.state = P.DriverState.NORMAL                          # the driver recovers; the car stays stopped (latched)
        self.attack("replay-reset", 1.5, self.stays_stopped, "car stays stopped")

        self.say("GENUINE reset, then stop the car")
        b.reset_pending = True
        self.wait(lambda: b.phase == PH.NONE, 3, "MRM NONE after the final reset")
        b.speed_x10 = 0
        time.sleep(1.0)

    def report(self):
        n_ok = sum(r["result"] == "PASS" for r in self.rows)
        cols = ["attack", "goal", "frames", "expected", "ids_frdm1", "rejected_frdm2", "effect", "result"]
        with open(str(self.prefix) + "_results.csv", "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=cols); w.writeheader(); w.writerows(self.rows)
        hdr = ["#", "Attack (what the attacker wants)", "Frames", "Detected by FRDM #1 (IDS_ALERT)", "Rejected by FRDM #2", "Effect on the car", "Result"]
        lines = [f"# ResQBelt - cybersecurity attack campaign ({time.strftime('%Y-%m-%d %H:%M')})", "",
                 f"Port: `{self.port_name}` | car speed {self.speed:.0f} km/h | **{n_ok}/{len(self.rows)} attacks blocked and detected**", "",
                 "| " + " | ".join(hdr) + " |", "|" + "---|" * len(hdr)]
        for i, r in enumerate(self.rows, 1):
            lines.append(f"| {i} | **{r['attack']}**: {r['goal']} | {r['frames']} | {r['ids_frdm1']} | {r['rejected_frdm2']} | {r['effect']} | {r['result']} |")
        lines += ["", "Threat model: attacker = a node on the CAN bus without the SecOC key (the laptop through FRDM #2's gateway).",
                  "IDS alerts are rate-limited to 10/s (FLOOD is sent at once), so the alert count is lower than the frame count.",
                  "FRDM #2 counts every rejected frame; FRDM #1 rejects frames with its own CAN ids as SPOOFED_ID before the MAC check."]
        pathlib.Path(str(self.prefix) + "_report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
        print("\n" + "\n".join(lines[2:]))
        print(f"\nsaved: {self.prefix}_report.md, _results.csv, _ids_log.csv")
        return n_ok == len(self.rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", required=True, help="FRDM #2 serial port (COM5) or socket://localhost:5555 (virtual boards)")
    ap.add_argument("--speed", type=float, default=40.0)
    ap.add_argument("--out", default="results/attacks")
    ap.add_argument("--label", help="added to the file names, e.g. 'hardware'")
    a = ap.parse_args(argv)
    s = Suite(a.port, a.speed, a.out, a.label); s.port_name = a.port
    ok = False
    try:
        s.run()
    except RuntimeError as e:
        print(f"\n!!! campaign stopped: {e}")
    except KeyboardInterrupt:
        print("\n!!! interrupted")
    finally:
        s.b.speed_x10 = 0; time.sleep(0.3)
        ok = s.report()
        s.b.running = False; time.sleep(0.1); s.b.link.close()
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
