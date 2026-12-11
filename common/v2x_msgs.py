"""V2X messages for the live demo.

HAZARD_WARNING (DENM-like): fixed binary struct + ECDSA P-256 signature (64 B, r||s), sent over ESP-NOW.
ECALL (eCall/MSD-like): JSON sent over MQTT with TLS to the emergency-centre laptop.
"""
import json, struct
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature
from cryptography.exceptions import InvalidSignature
from .protocol import HAZARD_FMT, HAZARD_FIELDS, HAZARD_SIG_LEN, ECALL_FIELDS

HZ = struct.Struct(HAZARD_FMT)
MSG_TYPE_HAZARD = 1


def sign_hazard(priv: ec.EllipticCurvePrivateKey, **fields) -> bytes:
    fields.setdefault("msg_type", MSG_TYPE_HAZARD)
    body = HZ.pack(*[fields[f] for f in HAZARD_FIELDS])
    r, s = decode_dss_signature(priv.sign(body, ec.ECDSA(hashes.SHA256())))
    return body + r.to_bytes(32, "big") + s.to_bytes(32, "big")


def verify_hazard(pub: ec.EllipticCurvePublicKey, msg: bytes, now_ms: int, max_age_ms: int = 2000, last_seq: dict = None):
    """Return the fields dict if signed, fresh and new; else None."""
    if len(msg) != HZ.size + HAZARD_SIG_LEN:
        return None
    body, sig = msg[:HZ.size], msg[HZ.size:]
    try:
        pub.verify(encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")), body, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return None
    f = dict(zip(HAZARD_FIELDS, HZ.unpack(body)))
    if abs(now_ms - f["timestamp_ms"]) > max_age_ms:
        return None
    if last_seq is not None:
        if f["seq"] <= last_seq.get(f["station_id"], -1):
            return None
        last_seq[f["station_id"]] = f["seq"]
    return f


def make_ecall(**kw) -> bytes:
    missing = [k for k in ECALL_FIELDS if k not in kw]
    if missing:
        raise ValueError(f"missing eCall fields: {missing}")
    return json.dumps({k: kw[k] for k in ECALL_FIELDS}).encode()
