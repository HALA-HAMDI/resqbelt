#!/usr/bin/env python3
"""Step 7 security test: attacks on the radio hazard warning, sent through the gateway ESP32 to the nearby car.

  python tools/v2x_attack.py --gateway COM5

The attacker has a radio (the gateway relays any bytes: it holds no key) and has RECORDED genuine traffic earlier, but does
not have the vehicle's private key. Genuine clock beacons keep running so the car has a trusted clock during the test.
Watch the nearby car: its OLED must stay on ROAD CLEAR during attacks 1-7; its stats line counts every rejection.
Only step 8 shows a (genuine) warning on purpose, then cancels it.
"""
import argparse, pathlib, sys, time
from cryptography.hazmat.primitives.asymmetric import ec

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from common import protocol as P
from common.v2x_link import make_hazard, sign_beacon, wall_ms, SeqCounter, GatewayLink
from common.keys import v2x_private

STATION = 1001


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--gateway", required=True, help="COM port of the gateway ESP32")
    a = ap.parse_args(argv)
    gw, priv, evil, seq = GatewayLink(a.gateway), v2x_private(), ec.generate_private_key(ec.SECP256R1()), SeqCounter()
    last_beacon = [0.0]

    def beacons(sec):                       # the genuine vehicle keeps sending its signed clock (1/s)
        t_end = time.monotonic() + sec
        while time.monotonic() < t_end:
            if time.monotonic() - last_beacon[0] >= 1.0:
                gw.send(sign_beacon(priv, wall_ms())); last_beacon[0] = time.monotonic()
            time.sleep(0.02)

    def step(n, name, expect, frames):
        print(f"{n}. {name:<52} x{len(frames):<4} car must reject: {expect}")
        for f in frames:
            gw.send(f); time.sleep(0.01)
        beacons(2.0)

    print("recording genuine traffic for the replay attacks (not sent now) ...")
    old_hazard = make_hazard(priv, seq.next(), P.HazardEvent.MEDICAL_STOP, 30.0, 10, STATION)
    old_beacon = sign_beacon(priv, wall_ms())
    beacons(6.0)                             # car gets a clock; the recordings become > 5 s old
    exp = {}

    def add(k, n): exp[k] = exp.get(k, 0) + n

    f = make_hazard(evil, seq.next(), P.HazardEvent.MEDICAL_STOP, 30.0, 10, STATION)
    step(1, "forged warning (signed with the attacker's own key)", "BAD_SIG", [f]); add("sig", 1)
    g = bytearray(make_hazard(priv, seq.next(), P.HazardEvent.MEDICAL_STOP, 30.0, 10, STATION)); g[24] ^= 0x7F
    step(2, "genuine warning with the speed field modified", "BAD_SIG", [bytes(g)]); add("sig", 1)
    c = bytearray(make_hazard(priv, seq.next(), P.HazardEvent.CANCEL, 0, 10, STATION)); c[13] = P.HazardEvent.MEDICAL_STOP
    step(3, "genuine CANCEL turned into a warning", "BAD_SIG", [bytes(c)]); add("sig", 1)
    step(4, "replay of a warning recorded > 5 s ago", "STALE", [old_hazard]); add("stale", 1)
    step(5, "replay of an old clock beacon (to turn the clock back)", "BEACON_OLD", [old_beacon]); add("old", 1)
    step(6, "malformed frames (wrong length, unknown type)", "BAD_LEN / BAD_TYPE",
         [old_hazard[:60], bytes([9]) + old_hazard[1:]]); add("len", 2)
    flood = [make_hazard(evil, seq.next(), P.HazardEvent.MEDICAL_STOP, 30.0, 10, STATION) for _ in range(150)]
    step(7, "flood of forged warnings (150 frames)", "BAD_SIG (+ some dropped)", flood); add("sig", 150)
    h = make_hazard(priv, seq.next(), P.HazardEvent.MEDICAL_STOP, 30.0, 10, STATION)
    print("8. GENUINE warning, then the same frame replayed 3 times    car: 1 warning shown + 3 x REPLAY")
    for _ in range(4): gw.send(h); time.sleep(0.2)
    add("replay", 3)
    beacons(3.0)
    gw.send(make_hazard(priv, seq.next(), P.HazardEvent.CANCEL, 0, 10, STATION))
    print("   genuine CANCEL sent: the car goes back to ROAD CLEAR")
    beacons(6.0)
    print("\nexpected on the car's stats line (added to what it had before): "
          f"sig +{exp['sig']} (minus 'dropped'), replay +{exp['replay']}, stale +{exp['stale']}, old-beacon +{exp['old']}, len/type +{exp['len']}")
    gw.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
