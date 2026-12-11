import json, pathlib, sys, time
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P
from common.v2x_msgs import verify_hazard, HZ
from common.v2x_link import (sign_beacon, verify_beacon, SeqCounter, make_hazard, wall_ms, GatewayLink, HAZ_LEN, BEACON_LEN, EPOCH_2026)
from tools.v2x_live import V2XUplink

priv = ec.generate_private_key(ec.SECP256R1()); pub = priv.public_key()


def test_sizes_match_the_firmware():
    assert HAZ_LEN == 91 and BEACON_LEN == 69 and HZ.size == 27


def test_hazard_made_for_the_radio_verifies_with_the_spec_function():
    m = make_hazard(priv, 5, P.HazardEvent.MEDICAL_STOP, 37.5)
    f = verify_hazard(pub, m, wall_ms(), last_seq={})
    assert f and f["event_type"] == 1 and f["speed_kmh_x10"] == 375 and f["ttl_s"] == 10 and len(m) == HAZ_LEN


def test_beacon_roundtrip_and_forgery():
    b = sign_beacon(priv, 123456)
    assert len(b) == BEACON_LEN and verify_beacon(pub, b) == 123456
    assert verify_beacon(ec.generate_private_key(ec.SECP256R1()).public_key(), b) is None
    assert verify_beacon(pub, b[:-1]) is None


def test_seq_never_goes_back_even_after_a_restart():
    t = [EPOCH_2026 + 1000.0]
    a = SeqCounter(clock=lambda: t[0]); seen = []
    for _ in range(50): seen.append(a.next()); t[0] += 0.1          # 10 messages per second
    t[0] += 1.0                                                     # the laptop program is restarted (takes seconds, not milliseconds)
    b = SeqCounter(clock=lambda: t[0])
    assert b.next() > seen[-1] and seen == sorted(set(seen))


class FakeGw:
    def __init__(self): self.frames = []
    def send(self, f): self.frames.append(f); return True
    def close(self): pass


class FakeEcall:
    def __init__(self): self.sent = []
    def send(self, p): self.sent.append(json.loads(p))
    def close(self): pass


def run(u, steps):
    """steps = [(time, phase)] ; tick every 50 ms in between."""
    t = getattr(u, "_test_t", 0.0)
    for end, phase in steps:
        u.set_state(phase, 40.0 if phase < 4 else 0.0)
        while t < end: u.tick(t); t += 0.05
    u._test_t = t


def kinds(gw):
    return [("beacon" if f[0] == 2 else ("cancel" if f[0] == 1 and f[13] == 3 else "hazard")) for f in gw.frames]


def test_uplink_phases():
    gw, ec_ = FakeGw(), FakeEcall()
    u = V2XUplink(gw, ec_, priv=priv, log=lambda *_: None)
    run(u, [(3.0, P.MrmPhase.NONE)]); k = kinds(gw)
    assert set(k) == {"beacon"} and 2 <= len(k) <= 4                       # idle: only the clock beacon (1 per second)
    run(u, [(6.0, P.MrmPhase.WARN)]); assert "hazard" not in kinds(gw)     # "Are you OK?" must not alert the neighbours
    n0 = kinds(gw).count("hazard")
    run(u, [(8.0, P.MrmPhase.DECEL)]); fast = kinds(gw).count("hazard") - n0
    assert 3 <= fast <= 5                                                  # about 2 per second while slowing down
    n1 = kinds(gw).count("hazard")
    run(u, [(10.0, P.MrmPhase.STOPPED)]); slow = kinds(gw).count("hazard") - n1
    assert 1 <= slow <= 3 and not ec_.sent                                 # about 1 per second while stopped, no eCall yet
    run(u, [(11.0, P.MrmPhase.ECALL)])
    assert len(ec_.sent) == 1 and ec_.sent[0]["mrm_phase"] == "ECALL" and set(P.ECALL_FIELDS) == set(ec_.sent[0])
    run(u, [(13.0, P.MrmPhase.ECALL)]); assert len(ec_.sent) == 1          # the eCall is queued once (the client retries it)
    run(u, [(14.5, P.MrmPhase.NONE)]); assert kinds(gw).count("cancel") == 3
    seqs = [verify_hazard(pub, f, wall_ms(), 10**9)["seq"] for f in gw.frames if f[0] == 1]
    assert seqs == sorted(set(seqs))                                       # strictly increasing sequence numbers
    assert all(verify_hazard(pub, f, wall_ms()) for f in gw.frames if f[0] == 1)


def test_uplink_without_gateway_still_sends_the_ecall():
    ec_ = FakeEcall(); u = V2XUplink(None, ec_, priv=priv, log=lambda *_: None)
    run(u, [(0.2, P.MrmPhase.ECALL)]); assert len(ec_.sent) == 1


def test_gateway_link_writes_lines_and_survives_a_missing_port():
    g = GatewayLink("loop://", log=lambda *_: None)
    assert g.send(b"\x01\x02\xff"); assert g.ser.read(64) == b"TX 0102ff\n"; g.close()
    bad = GatewayLink("COM99_does_not_exist", log=lambda *_: None)
    t0 = time.monotonic(); assert bad.send(b"x") is False; assert time.monotonic() - t0 < 1.0     # fails fast, never raises
    bad.close()
