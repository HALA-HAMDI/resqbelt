import os, subprocess, sys, pathlib
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P
from common.secoc import SecocSender, SecocReceiver, SecocError
from common.usb_link import encode_frame, FrameDecoder, cobs_encode, cobs_decode
from common.belt_crypto import BeltSample, seal, BeltReceiver
from common.v2x_msgs import sign_hazard, verify_hazard, make_ecall

KEY = bytes(range(16))


def test_generated_files_up_to_date():
    r = subprocess.run([sys.executable, str(ROOT / "shared/gen_protocol.py"), "--check"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_message_roundtrip():
    m = P.MedicalStateMsg(state=P.DriverState.ALERT, event_class=P.EventClass.SEIZURE, confidence_pct=91, hands=P.HandsOn.ERRATIC, sensor_ok=1, hr_bpm=128, resp_rpm=0)
    assert P.MedicalStateMsg.unpack(m.pack()) == m
    assert P.message_class(0x203) is P.HeartbeatMsg and P.message_class(0x080) is P.MedicalStateMsg


def test_secoc_accepts_valid_and_rejects_attacks():
    tx, rx = SecocSender(KEY), SecocReceiver(KEY)
    payload = P.StopCmdMsg(reason=1, target_decel_mm_s2=2000).pack()
    f1 = tx.protect(P.StopCmdMsg.CAN_ID, payload, now_ms=1000)
    assert rx.verify(P.StopCmdMsg.CAN_ID, f1, now_ms=1010) == payload
    with pytest.raises(SecocError) as e:                       # replay of the same frame
        rx.verify(P.StopCmdMsg.CAN_ID, f1, now_ms=1020)
    assert e.value.reason == P.IdsReason.REPLAY
    forged = SecocSender(os.urandom(16)).protect(P.StopCmdMsg.CAN_ID, payload, 1030)   # attacker without key
    with pytest.raises(SecocError) as e:
        rx.verify(P.StopCmdMsg.CAN_ID, forged, 1035)
    assert e.value.reason == P.IdsReason.BAD_MAC
    tampered = bytearray(tx.protect(P.StopCmdMsg.CAN_ID, payload, 1040)); tampered[0] ^= 1
    with pytest.raises(SecocError) as e:
        rx.verify(P.StopCmdMsg.CAN_ID, bytes(tampered), 1045)
    assert e.value.reason == P.IdsReason.BAD_MAC
    late = tx.protect(P.StopCmdMsg.CAN_ID, payload, 2000)
    with pytest.raises(SecocError) as e:
        rx.verify(P.StopCmdMsg.CAN_ID, late, 2000 + P.SECOC_MAX_AGE_MS + 1)
    assert e.value.reason == P.IdsReason.LATE


@pytest.mark.parametrize("data", [b"", b"\x00", b"\x00\x00", bytes(range(256)) * 2, b"\x11" * 300])
def test_cobs_roundtrip(data):
    enc = cobs_encode(data)
    assert b"\x00" not in enc and cobs_decode(enc) == data


def test_usb_framing_and_corruption():
    dec = FrameDecoder()
    stream = encode_frame(P.UsbType.CAN_TX, 0x080, b"\x01\x02\x00\x03") + encode_frame(P.UsbType.CAN_RX, 0x050, bytes(20))
    bad = bytearray(encode_frame(P.UsbType.CAN_TX, 0x100, b"abc")); bad[3] ^= 0xFF
    frames = list(dec.feed(stream[:7])) + list(dec.feed(stream[7:] + bytes(bad)))
    assert [(t, i, d) for t, i, d in frames] == [(P.UsbType.CAN_TX, 0x080, b"\x01\x02\x00\x03"), (P.UsbType.CAN_RX, 0x050, bytes(20))]
    assert dec.errors == 1


def test_belt_packet_encrypt_decrypt_and_replay():
    s = BeltSample(1, 7, 700, list(range(25)), [[i, -i, 1000, 0, 0, 5] for i in range(10)], P.BleFlag.LOW_BATTERY)
    pkt = seal(KEY, s); rx = BeltReceiver(KEY)
    assert rx.open(pkt) == s
    assert rx.open(pkt) is None                        # replay
    t = bytearray(seal(KEY, BeltSample(1, 8, 800, [0] * 25, [[0] * 6] * 10, 0))); t[-1] ^= 1
    assert rx.open(bytes(t)) is None                   # tampered
    assert rx.rejected == 2


def test_hazard_warning_signature():
    priv = ec.generate_private_key(ec.SECP256R1())
    msg = sign_hazard(priv, station_id=42, seq=1, timestamp_ms=5000, event_type=P.HazardEvent.MEDICAL_STOP,
                      lat_e7=368065000, lon_e7=101815000, heading_deg_x10=900, speed_kmh_x10=0, ttl_s=60)
    seen = {}
    assert verify_hazard(priv.public_key(), msg, now_ms=5100, last_seq=seen)["station_id"] == 42
    assert verify_hazard(priv.public_key(), msg, now_ms=5100, last_seq=seen) is None          # replay
    assert verify_hazard(ec.generate_private_key(ec.SECP256R1()).public_key(), msg, 5100) is None  # wrong signer
    assert verify_hazard(priv.public_key(), msg, now_ms=9000) is None                         # too old


def test_ecall_requires_all_fields():
    with pytest.raises(ValueError):
        make_ecall(vehicle_id="RQ-1")


def test_usb_link_recovers_from_a_stalled_port():
    """Seen on the real FRDM #2 (5 Dec): writes to COM7 started timing out. The link must report it once, keep the
    sender running, re-open the port every 2 s and say when it is back."""
    import serial
    from common.usb_link import VgwLink, FrameDecoder
    msgs, fail = [], [False]
    class FakeSer:
        in_waiting = 0
        def write(self, d):
            if fail[0]: raise serial.SerialTimeoutException("Write timeout")
            return len(d)
        def read(self, n): return b""
        def close(self): pass
    L = VgwLink.__new__(VgwLink)
    L.port, L.baud, L.on_status, L.stalls, L.reopens, L.down_since, L.dec = "x", 1, msgs.append, 0, 0, None, FrameDecoder()
    L._reopen_ok = L._reopening = False
    L._open = lambda: setattr(L, "ser", FakeSer()); L._open()
    assert L.write(b"a") and not msgs
    fail[0] = True
    assert not any(L.write(b"a") for _ in range(10)) and len(msgs) == 1 and "STALLED" in msgs[0]
    assert list(L.poll()) == []                                   # nothing read while it is down
    fail[0] = False
    import time as _t
    for _ in range(50):                                           # the re-open runs in a background thread
        L._last_try = 0
        if L.write(b"a"): break
        _t.sleep(0.02)
    assert "back" in msgs[-1] and L.reopens >= 1
