"""SecOC-style authentication for CAN-FD frames (same algorithm as the FRDM firmware).

Frame on the bus: [payload][counter u32][timestamp_ms u32][MAC 8 B]
MAC = AES-128-CMAC(key, can_id u16 || payload || counter || timestamp)[:8]

Receiver rejects a frame when:
  BAD_MAC  - MAC does not match (forged / modified frame)
  REPLAY   - counter <= last accepted counter for this CAN id (copied frame)
  LATE     - now - timestamp > SECOC_MAX_AGE_MS (delayed frame)
"""
import struct
from dataclasses import dataclass, field
from cryptography.hazmat.primitives.cmac import CMAC
from cryptography.hazmat.primitives.ciphers import algorithms
from .protocol import SECOC_MAX_AGE_MS, SECOC_MAC_LEN, SECOC_TRAILER_LEN, IdsReason

TRAILER = struct.Struct("<II")


def compute_mac(key: bytes, can_id: int, payload: bytes, counter: int, ts_ms: int) -> bytes:
    c = CMAC(algorithms.AES(key))
    c.update(struct.pack("<H", can_id) + payload + TRAILER.pack(counter, ts_ms & 0xFFFFFFFF))
    return c.finalize()[:SECOC_MAC_LEN]


@dataclass
class SecocSender:
    key: bytes
    counters: dict = field(default_factory=dict)

    def protect(self, can_id: int, payload: bytes, now_ms: int) -> bytes:
        ctr = max(self.counters.get(can_id, 0) + 1, now_ms & 0xFFFFFFFF)   # time-based freshness: survives reboots
        self.counters[can_id] = ctr
        return payload + TRAILER.pack(ctr, now_ms & 0xFFFFFFFF) + compute_mac(self.key, can_id, payload, ctr, now_ms)


class SecocError(Exception):
    def __init__(self, reason: IdsReason, can_id: int):
        super().__init__(f"{reason.name} on 0x{can_id:03X}")
        self.reason, self.can_id = reason, can_id


@dataclass
class SecocReceiver:
    key: bytes
    max_age_ms: int = SECOC_MAX_AGE_MS
    last_counter: dict = field(default_factory=dict)

    def verify(self, can_id: int, frame: bytes, now_ms: int) -> bytes:
        """Return the payload if the frame is authentic, fresh and new; raise SecocError otherwise."""
        if len(frame) < SECOC_TRAILER_LEN:
            raise SecocError(IdsReason.BAD_LEN, can_id)
        payload, trailer, mac = frame[:-SECOC_TRAILER_LEN], frame[-SECOC_TRAILER_LEN:-SECOC_MAC_LEN], frame[-SECOC_MAC_LEN:]
        ctr, ts = TRAILER.unpack(trailer)
        if compute_mac(self.key, can_id, payload, ctr, ts) != mac:          # check MAC first: never trust unauthenticated fields
            raise SecocError(IdsReason.BAD_MAC, can_id)
        if ctr <= self.last_counter.get(can_id, 0):
            raise SecocError(IdsReason.REPLAY, can_id)
        age = (now_ms - ts) & 0xFFFFFFFF
        if age > self.max_age_ms and age < 0x80000000:                      # wrap-safe "older than"
            raise SecocError(IdsReason.LATE, can_id)
        self.last_counter[can_id] = ctr
        return payload
