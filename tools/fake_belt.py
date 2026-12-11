#!/usr/bin/env python3
"""Fake belt: generates the belt packet stream (BeltSample, exact protocol units) before the real belt exists.

  python tools/fake_belt.py --scenario normal:20,laugh:4,normal:10,seizure:30            # prints a summary
  python tools/fake_belt.py --scenario seizure_demo --udp 127.0.0.1:5601                  # real-time, encrypted
  python tools/fake_belt.py --scenario normal:60 --save data/fake_normal.npz             # save for offline use

Scenario = comma-separated kind:seconds. Kinds:
  normal talk stress laugh cough bump belt_adjust rough_road        (must NOT alarm)
  seizure pause vt vf                                                (medical events)
  leads_off flatline saturation packet_loss imu_error               (sensor faults -> UNKNOWN)
Named demos: see PRESETS below (e.g. --scenario cardiac_demo).

With --udp, every 100 ms one packet is sealed exactly like the ESP32 does (AES-128-GCM with keys/belt.key, header
as AAD) and sent as one UDP datagram; tools/ecu_live.py --belt udp:5601 decrypts it with common.belt_crypto.

Step 3 - fake-belt attacks (with --udp; the ECU must reject the bad packets and never raise a false alarm):
  --attack wrongkey   every packet sealed with a key that is not the belt key (an impostor belt)
  --attack inject     real belt stream + a second, forged stream (wrong key) carrying a fake seizure
  --attack tamper     real packets with one encrypted byte changed in transit
  --attack replay     real stream + packets recorded 5 s earlier sent again
  python tools/fake_belt.py --scenario normal:60 --udp 127.0.0.1:5601 --attack inject
"""
import argparse, socket, sys, time, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
import numpy as np
from ml.synth import make_episode, Subject, parse_scenario

PRESETS = {
    "normal_demo":   "normal:30,talk:10,normal:20,laugh:4,normal:15,cough:3,normal:15,bump:2,normal:15,belt_adjust:3,normal:20",
    "laugh_demo":    "normal:25,laugh:5,normal:15,laugh:3,normal:20",
    "seizure_demo":  "normal:25,seizure:40,normal:20",
    "cardiac_demo":  "normal:25,pause:12,normal:30",
    "vt_demo":       "normal:25,vt:20,normal:20",
    "vf_demo":       "normal:25,vf:20,normal:20",
    "fault_demo":    "normal:25,leads_off:5,normal:15,packet_loss:1,normal:15,flatline:4,normal:15",
}


def expand(s): return PRESETS.get(s, s)


class FakeBelt:
    """Iterator of BeltSample (or None for a lost packet). loop=True restarts with a new seed when finished."""
    def __init__(self, scenario="normal:600", subject=0, seed=0, loop=False, node_id=1):
        self.scenario, self.subject, self.seed, self.loop, self.node_id = expand(scenario), subject, seed, loop, node_id
        self.seq, self.t_ms = 0, 0
        self._new()

    def _new(self):
        self.ep = make_episode(self.scenario, Subject.random(self.subject), seed=self.seed); self.i = 0

    def __iter__(self): return self

    def __next__(self):
        if self.i >= self.ep.n:
            if not self.loop: raise StopIteration
            self.seed += 1; self._new()
        from common.belt_crypto import BeltSample
        i = self.i; self.i += 1; self.seq += 1; self.t_ms = (self.t_ms + 100) & 0xFFFFFFFF
        if self.ep.drop[i]: return None
        e, m, f = self.ep.packet(i)
        return BeltSample(self.node_id, self.seq, self.t_ms, e, m, f)

    @property
    def truth(self):
        """Current ground-truth kind (for the live view)."""
        return self.ep.kind[max(0, self.i - 1)]


class BeltAttack:
    """Packets an attacker near the car can send to the laptop. It does not know keys/belt.key."""
    WHAT = {"wrongkey": "impostor belt: every packet sealed with a wrong key",
            "inject": "real belt + forged seizure packets (wrong key) mixed in",
            "tamper": "real packets with one encrypted byte flipped in transit",
            "replay": "real packets + packets recorded 5 s earlier sent again"}

    def __init__(self, kind, subject=0, seed=0):
        import os
        self.kind, self.fake_key, self.recorded = kind, os.urandom(16), []
        self.fake = FakeBelt("seizure:600", subject=subject, seed=seed + 99, loop=True) if kind == "inject" else None
        self.sent = self.rejected_expected = 0

    def packets(self, key, s):
        """Packets to send for one 100 ms period, given the real belt sample s (None = lost)."""
        from dataclasses import replace
        from common.belt_crypto import seal
        out = []
        if self.kind == "wrongkey":
            if s is not None: out.append(seal(self.fake_key, s)); self.rejected_expected += 1
            return out
        if s is not None:
            real = seal(key, s)
            self.recorded.append(real)
            if self.kind == "tamper" and s.seq % 5 == 0:           # every 5th real packet modified in transit
                b = bytearray(real); b[20] ^= 0x01; out.append(bytes(b)); self.rejected_expected += 1
            else:
                out.append(real)
        if self.kind == "replay" and len(self.recorded) > 50 and s is not None and s.seq % 3 == 0:
            out.append(self.recorded[-50]); self.rejected_expected += 1    # a real packet from 5 s ago
        if self.kind == "inject":
            f = next(self.fake)
            if f is not None and s is not None:                      # same node id, newer seq: still rejected (tag)
                out.append(seal(self.fake_key, replace(f, seq=s.seq + 1, node_id=s.node_id))); self.rejected_expected += 1
        self.recorded = self.recorded[-60:]
        return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", default="normal_demo", help="kind:seconds,... or a preset: " + ", ".join(PRESETS))
    ap.add_argument("--subject", type=int, default=0, help="simulated driver (changes HR, amplitudes, posture...)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--udp", help="host:port -> send sealed packets in real time (10 per second)")
    ap.add_argument("--save", help="write the episode to an .npz file")
    ap.add_argument("--loop", action="store_true", help="repeat forever (with --udp)")
    ap.add_argument("--attack", choices=["wrongkey", "inject", "tamper", "replay"], help="fake-belt attack (with --udp), see above")
    a = ap.parse_args()
    sc = expand(a.scenario); parse_scenario(sc)
    fb = FakeBelt(sc, a.subject, a.seed, loop=a.loop)
    ep = fb.ep
    print(f"scenario: {sc}\nsubject {a.subject}: HR {ep.subject.hr0:.0f} bpm, R {ep.subject.r_mv:.2f} mV, breathing {ep.subject.resp_rpm:.0f}/min; {ep.n} packets = {ep.n / 10:.1f} s")
    for e in ep.events: print(f"  event {e.kind:12s} {e.t_on:6.1f} -> {e.t_off:6.1f} s  (class {e.label})")
    if a.save:
        pathlib.Path(a.save).parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(a.save, ecg=ep.ecg, imu=ep.imu, flags=ep.flags, drop=ep.drop, kind=ep.kind.astype(str), label=ep.label.astype(str))
        print("saved", a.save)
    if not a.udp:
        e = ep.ecg.astype(float); print(f"ECG counts min/mean/max {e.min():.0f}/{e.mean():.0f}/{e.max():.0f}; "
                                       f"acc mean (g) {np.round(ep.imu[:, :3].mean(0) / 8192, 2)}")
        return
    from common.keys import belt_key
    from common.belt_crypto import seal
    host, port = a.udp.rsplit(":", 1); dst = (host, int(port))
    sock, key = socket.socket(socket.AF_INET, socket.SOCK_DGRAM), belt_key()
    print(f"sending to udp://{host}:{port} (Ctrl+C to stop)")
    t_next, last = time.monotonic(), None
    att = BeltAttack(a.attack, a.subject, a.seed) if a.attack else None
    if att: print(f"ATTACK {a.attack}: {BeltAttack.WHAT[a.attack]}")
    try:
        for s in fb:
            if att: [sock.sendto(p, dst) for p in att.packets(key, s)]
            elif s is not None: sock.sendto(seal(key, s), dst)
            if fb.truth != last: print(f"  [{fb.i / 10:6.1f} s] {fb.truth}"); last = fb.truth
            t_next += 0.1; time.sleep(max(0, t_next - time.monotonic()))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
