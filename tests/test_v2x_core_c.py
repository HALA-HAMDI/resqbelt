"""The nearby-car firmware core (C++, real mbedTLS) must accept/reject exactly what the Python side signs and expects."""
import pathlib, shutil, subprocess, sys
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P
from common.v2x_link import make_hazard, sign_beacon

FW = ROOT / "firmware"
pytestmark = pytest.mark.skipif(shutil.which("g++") is None or shutil.which("make") is None or not pathlib.Path("/usr/include/mbedtls/ecdsa.h").exists(),
                                reason="needs g++, make and libmbedtls-dev")
MS, CANCEL = P.HazardEvent.MEDICAL_STOP, P.HazardEvent.CANCEL


def pub65(priv):
    return priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint).hex()


def run_scenario(tmp_path, lines):
    f = tmp_path / "vectors.txt"; f.write_text("\n".join(lines) + "\n")
    subprocess.run(["make", "-s", "build/v2x_core_test"], cwd=FW, check=True)
    return subprocess.run([str(FW / "build" / "v2x_core_test"), str(f)], capture_output=True, text=True)


def L(local_ms, expect, frame=b""):
    return f"{local_ms} {expect} {frame.hex()}"


def test_core_matches_python(tmp_path):
    priv = ec.generate_private_key(ec.SECP256R1()); evil = ec.generate_private_key(ec.SECP256R1())
    T = 1_000_000                                   # laptop time of the first beacon; the car's local clock reads 5000 then
    h = lambda seq, dt=0, k=priv, ev=MS, st=1001: make_hazard(k, seq, ev, 0, 10, st, now_ms=T + dt)
    tampered = bytearray(h(5)); tampered[14] ^= 1
    lines = [f"KEY {pub65(priv)}",
             L(4000, "NO_TIME", h(1)),                                    # genuine, but the car has no clock yet
             L(5000, "OK_BEACON", sign_beacon(priv, T)),
             L(5100, "OK_HAZARD", h(10, 100)),                            # fresh
             L(5200, "REPLAY", h(10, 100)),                               # same bytes again
             L(5300, "REPLAY", h(9, 300)),                                # older seq
             L(5400, "OK_HAZARD", h(11, 400)),
             L(5500, "BAD_SIG", h(12, 500, evil)),                        # signed by another key
             L(5600, "BAD_SIG", bytes(tampered)),                         # one bit changed
             L(5700, "STALE", h(20, -5000)),                              # 5 s in the past
             L(5800, "STALE", h(21, 9000)),                               # 9 s in the future
             L(5900, "OK_HAZARD", h(22, 900, ev=CANCEL)),
             L(6000, "OK_HAZARD", h(1, 1000, st=2002)),                   # another station has its own counter
             L(6100, "BEACON_OLD", sign_beacon(priv, T - 1000)),          # an old beacon cannot move the clock back
             L(6200, "BEACON_OLD", sign_beacon(priv, T)),                 # the same beacon again
             L(6300, "BAD_LEN", h(30, 1300)[:-1]),
             L(6400, "BAD_TYPE", bytes([9]) + h(31, 1400)[1:]),
             L(6500, "OK_BEACON", sign_beacon(priv, T + 1500)),
             L(6600, "BAD_SIG", sign_beacon(evil, T + 1600)),             # forged beacon
             L(37000, "NO_TIME", h(40, 31500)),                           # last valid beacon at 6.5 s: 30.5 s without one -> time is no longer trusted
             "RESET", "FLOOR 5000000",
             L(100, "BEACON_OLD", sign_beacon(priv, 4_000_000)),          # after a reboot the stored floor still blocks an old beacon
             L(100, "OK_BEACON", sign_beacon(priv, 5_000_100))]
    r = run_scenario(tmp_path, lines)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "all" in r.stdout


def test_core_time_wraps_at_2_pow_32(tmp_path):
    priv = ec.generate_private_key(ec.SECP256R1())
    T = 0xFFFFFF00                                 # the laptop clock (ms mod 2^32) is about to wrap
    lines = [f"KEY {pub65(priv)}", L(1000, "OK_BEACON", sign_beacon(priv, T)),
             L(1400, "OK_HAZARD", make_hazard(priv, 1, MS, 0, 10, 7, now_ms=T + 400)),        # timestamp has wrapped to a small number
             L(1500, "OK_BEACON", sign_beacon(priv, (T + 500) & 0xFFFFFFFF)),                  # beacon after the wrap is NEWER
             L(1600, "STALE", make_hazard(priv, 2, MS, 0, 10, 7, now_ms=T - 5000))]
    r = run_scenario(tmp_path, lines)
    assert r.returncode == 0, r.stdout + r.stderr
