"""Laptop side of the live V2X radio link (Step 7).

  laptop (signs with the private key)  --USB serial-->  GATEWAY ESP32  --ESP-NOW broadcast-->  nearby-car ESP32 (checks)

* The messages are the ones of common/v2x_msgs.py (unchanged): HAZARD_WARNING = 27 B struct + 64 B ECDSA P-256 signature.
* TIME_BEACON (new, 69 B) = '<BI' (type 2, laptop wall-clock ms mod 2^32) + 64 B signature. The receiver has no clock: it sets
  its time from the last accepted beacon (a beacon older than the last one is refused, so it cannot be replayed).
* The gateway holds NO key. It only relays bytes: a line "TX <hex>\\n" -> one ESP-NOW broadcast.
* Nothing in here may ever block or crash the simulator: serial errors are caught and the port is re-opened in the background.
"""
import struct, threading, time
from collections import deque
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature, encode_dss_signature
from cryptography.exceptions import InvalidSignature
from .v2x_msgs import sign_hazard
from . import protocol as P

BEACON = struct.Struct("<BI")
MSG_TYPE_BEACON = 2
EPOCH_2026 = 1767225600          # 2026-01-01 00:00:00 UTC
STATION_ID = 1001                # this vehicle
HAZ_LEN = struct.calcsize(P.HAZARD_FMT) + P.HAZARD_SIG_LEN     # 91
BEACON_LEN = BEACON.size + P.HAZARD_SIG_LEN                    # 69

# Demo position (Tunis centre). Replace with real GPS data if you have it.
DEMO_LAT, DEMO_LON, DEMO_HEADING = 36.8065, 10.1815, 90.0


def wall_ms(t=None):
    """Laptop wall clock in ms, modulo 2^32 (the time base of every timestamp on the radio link)."""
    return int((time.time() if t is None else t) * 1000) & 0xFFFFFFFF


def sign_beacon(priv, now_ms):
    body = BEACON.pack(MSG_TYPE_BEACON, now_ms & 0xFFFFFFFF)
    r, s = decode_dss_signature(priv.sign(body, ec.ECDSA(hashes.SHA256())))
    return body + r.to_bytes(32, "big") + s.to_bytes(32, "big")


def verify_beacon(pub, msg):
    """Return the beacon time (ms) if the signature is valid, else None. (Used by the tests.)"""
    if len(msg) != BEACON_LEN or msg[0] != MSG_TYPE_BEACON:
        return None
    body, sig = msg[:BEACON.size], msg[BEACON.size:]
    try:
        pub.verify(encode_dss_signature(int.from_bytes(sig[:32], "big"), int.from_bytes(sig[32:], "big")), body, ec.ECDSA(hashes.SHA256()))
    except InvalidSignature:
        return None
    return BEACON.unpack(body)[1]


class SeqCounter:
    """Hazard sequence numbers that never go back, even after the laptop program is restarted.
    A new run starts at 'tenths of a second since 1 Jan 2026'. As long as we send at most 10 messages per second, the
    counter can never overtake that clock, so a restart always starts above the numbers of the previous run."""
    def __init__(self, clock=time.time):
        self.clock, self.last = clock, 0

    def next(self):
        self.last = max(self.last + 1, int((self.clock() - EPOCH_2026) * 10))
        return self.last


def make_hazard(priv, seq, event, speed_kmh, ttl_s=10, station_id=STATION_ID, now_ms=None, lat=DEMO_LAT, lon=DEMO_LON, heading=DEMO_HEADING):
    return sign_hazard(priv, station_id=station_id, seq=seq, timestamp_ms=wall_ms() if now_ms is None else now_ms & 0xFFFFFFFF,
                       event_type=int(event), lat_e7=int(lat * 1e7), lon_e7=int(lon * 1e7),
                       heading_deg_x10=int(heading * 10), speed_kmh_x10=max(0, min(65535, int(speed_kmh * 10))), ttl_s=ttl_s)


class GatewayLink:
    """USB serial link to the gateway ESP32. send(frame) never raises and never blocks the caller for long."""
    def __init__(self, port, baud=115200, log=print):
        self.port, self.baud, self.log = port, baud, log
        self.ser, self.running, self.sent, self.errors = None, True, 0, 0
        self.lines = deque(maxlen=50)
        self._next_open, self._lock = 0.0, threading.Lock()
        self._t = threading.Thread(target=self._reader, daemon=True); self._t.start()

    def _open(self):
        import serial
        if self.port.startswith(("loop://", "socket://")):
            s = serial.serial_for_url(self.port, self.baud, timeout=0.1, write_timeout=1.0)
        else:
            s = serial.Serial(); s.port, s.baudrate, s.timeout, s.write_timeout = self.port, self.baud, 0.1, 1.0
            s.dtr = False; s.rts = False              # do not reset the ESP32 when the port is opened
            s.open()
        return s

    def _ensure(self):
        if self.ser is not None or time.monotonic() < self._next_open:
            return self.ser
        try:
            self.ser = self._open(); self.log(f"V2X gateway: port {self.port} open")
        except Exception as ex:
            self._next_open = time.monotonic() + 2.0
            if not getattr(self, "_warned", False): self._warned = True; self.log(f"V2X gateway: cannot open {self.port} ({ex}); retrying every 2 s")
        return self.ser

    def send(self, frame: bytes) -> bool:
        with self._lock:
            ser = self._ensure()
            if ser is None: return False
            try:
                ser.write(b"TX " + frame.hex().encode() + b"\n"); self.sent += 1; return True
            except Exception as ex:
                self.errors += 1; self.log(f"V2X gateway: write failed ({ex!r}); re-opening the port")
                try: ser.close()
                except Exception: pass
                self.ser = None; self._next_open = time.monotonic() + 1.0
                return False

    def _reader(self):
        buf = b""
        while self.running:
            ser = self.ser
            if ser is None: time.sleep(0.2); continue
            try:
                chunk = ser.read(256)
            except Exception:
                time.sleep(0.2); continue
            if not chunk: continue
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                t = line.decode("utf-8", "replace").strip()
                if t.startswith("GW:"):
                    self.lines.append(t)
                    if "ready" in t or "ERR" in t: self.log("V2X " + t)

    def close(self):
        self.running = False
        try:
            if self.ser: self.ser.close()
        except Exception:
            pass
