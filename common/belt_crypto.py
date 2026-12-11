"""Belt node BLE packet: AES-128-GCM, clear header used as AAD (same layout as the ESP32 firmware)."""
import struct
from dataclasses import dataclass
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
from .protocol import BLE_HEADER_FMT, BLE_BODY_FMT, BLE_ECG_PER_PACKET, BLE_IMU_PER_PACKET, PROTOCOL_VERSION

HDR = struct.Struct(BLE_HEADER_FMT)
BODY = struct.Struct(BLE_BODY_FMT)


def nonce(node_id: int, seq: int) -> bytes:
    return struct.pack("<BI", node_id, seq) + bytes(7)


@dataclass
class BeltSample:
    node_id: int
    seq: int
    t_ms: int
    ecg: list          # 25 x int16, 250 Hz
    imu: list          # 10 x [ax, ay, az, gx, gy, gz] int16, 100 Hz
    flags: int


def seal(key: bytes, s: BeltSample) -> bytes:
    hdr = HDR.pack(PROTOCOL_VERSION, s.node_id, s.seq, s.t_ms)
    flat_imu = [v for row in s.imu for v in row]
    body = BODY.pack(*s.ecg, *flat_imu, s.flags)
    return hdr + AESGCM(key).encrypt(nonce(s.node_id, s.seq), body, hdr)


class BeltReceiver:
    """Decrypts packets and rejects forged, modified or replayed ones."""
    def __init__(self, key: bytes):
        self.aes, self.last_seq, self.rejected = AESGCM(key), {}, 0

    def open(self, pkt: bytes):
        hdr = pkt[:HDR.size]
        ver, node, seq, t_ms = HDR.unpack(hdr)
        try:
            body = self.aes.decrypt(nonce(node, seq), pkt[HDR.size:], hdr)
        except InvalidTag:
            self.rejected += 1; return None
        if ver != PROTOCOL_VERSION or seq <= self.last_seq.get(node, -1):
            self.rejected += 1; return None
        self.last_seq[node] = seq
        v = BODY.unpack(body)
        ecg = list(v[:BLE_ECG_PER_PACKET]); imu_flat = v[BLE_ECG_PER_PACKET:-1]
        imu = [list(imu_flat[i * 6:(i + 1) * 6]) for i in range(BLE_IMU_PER_PACKET)]
        return BeltSample(node, seq, t_ms, ecg, imu, v[-1])
