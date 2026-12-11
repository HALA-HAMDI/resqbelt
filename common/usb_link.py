"""Laptop <-> FRDM #2 (VGW) link over USB-CDC.

Wire format: COBS(frame) + 0x00, where frame = [type u8][can_id u16][len u8][data...][crc16 u16].
`VgwLink` wraps a pyserial port; `encode_frame` / `FrameDecoder` are pure and unit-tested.
"""
import time
import struct
from .protocol import UsbType, USB_BAUD


def crc16_ccitt(data: bytes, crc: int = 0xFFFF) -> int:
    for b in data:
        crc ^= b << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) if crc & 0x8000 else (crc << 1)
            crc &= 0xFFFF
    return crc


def cobs_encode(data: bytes) -> bytes:
    out, block = bytearray(), bytearray()
    for b in data:
        if b == 0:
            out += bytes([len(block) + 1]) + block; block.clear()
        else:
            block.append(b)
            if len(block) == 254:
                out += bytes([255]) + block; block.clear()
    out += bytes([len(block) + 1]) + block
    return bytes(out)


def cobs_decode(data: bytes) -> bytes:
    out, i, n = bytearray(), 0, len(data)
    while i < n:
        code = data[i]
        if code == 0 or i + code > n:
            raise ValueError("bad COBS")
        out += data[i + 1:i + code]
        i += code
        if code < 255 and i < n:
            out.append(0)
    return bytes(out)


def encode_frame(ftype: int, can_id: int, data: bytes) -> bytes:
    body = struct.pack("<BHB", ftype, can_id, len(data)) + data
    return cobs_encode(body + struct.pack("<H", crc16_ccitt(body))) + b"\x00"


def decode_frame(raw: bytes):
    """raw = COBS bytes without the 0x00 delimiter. Returns (type, can_id, data) or raises ValueError."""
    f = cobs_decode(raw)
    if len(f) < 6:
        raise ValueError("short frame")
    body, crc = f[:-2], struct.unpack("<H", f[-2:])[0]
    if crc16_ccitt(body) != crc:
        raise ValueError("bad CRC")
    ftype, can_id, n = struct.unpack("<BHB", body[:4])
    if n != len(body) - 4:
        raise ValueError("bad length")
    return UsbType(ftype), can_id, body[4:]


class FrameDecoder:
    """Feed it raw serial bytes; it yields complete decoded frames and counts bad ones."""
    def __init__(self):
        self.buf, self.errors = bytearray(), 0

    def feed(self, chunk: bytes):
        self.buf += chunk
        while b"\x00" in self.buf:
            i = self.buf.index(0); raw = bytes(self.buf[:i]); del self.buf[:i + 1]
            if not raw:
                continue
            try:
                yield decode_frame(raw)
            except ValueError:
                self.errors += 1


class VgwLink:
    """Serial link to FRDM #2. Example:
        link = VgwLink("COM5")             # or /dev/ttyACM0
        link.send_can(0x080, secured_bytes)
        for ftype, can_id, data in link.poll(): ...
    """
    def __init__(self, port: str, baud: int = USB_BAUD, on_status=None):
        self.port, self.baud = port, baud
        self.on_status = on_status or (lambda msg: print("  [usb]", msg, flush=True))
        self.stalls, self.reopens, self.down_since, self._reopen_ok, self._reopening = 0, 0, None, False, False
        self.dec = FrameDecoder()
        self._open()

    def _open(self):
        import serial  # pyserial
        self.ser = serial.serial_for_url(self.port, self.baud, timeout=0)   # also accepts socket://host:port (virtual bench)
        try:
            self.ser.write_timeout = 0.5          # a stuck USB link must never block the sender for ever (raises instead)
        except Exception:
            pass

    def write(self, data: bytes) -> bool:
        """Send bytes to FRDM #2. If the USB link stops accepting data (write timeout) or disappears, report it ONCE and
        re-open the port in a BACKGROUND thread (Windows can block for ~30 s while closing a wedged port), every 2 s,
        until it works again. Never raises and never blocks: the caller keeps its 20 Hz rhythm."""
        import serial
        if self.down_since is not None:
            if not self._reopen_ok:                        # still waiting for the background re-open
                self._start_reopen()
                return False
            self._reopen_ok = False                        # a new port is open: is the link really back?
            try:
                self.ser.write(data)
            except (serial.SerialTimeoutException, serial.SerialException, OSError):
                self._start_reopen()
                return False
            self.on_status(f"USB link to FRDM #2 back after {time.monotonic() - self.down_since:.1f} s (port re-opened)")
            self.stalls, self.down_since = 0, None
            return True
        try:
            self.ser.write(data)
            self.stalls = 0
            return True
        except (serial.SerialTimeoutException, serial.SerialException, OSError) as e:
            self.stalls += 1
            if self.down_since is None and self.stalls >= 2:
                self.down_since, self._last_try, self._reopen_ok = time.monotonic(), 0.0, False
                self.on_status(f"USB link to FRDM #2 STALLED ({type(e).__name__}): re-opening the port in the background. "
                               f"If it does not come back: unplug and replug FRDM #2's USB cable")
                self._start_reopen()
            return False

    def _start_reopen(self):
        import threading
        if getattr(self, "_reopening", False) or time.monotonic() - getattr(self, "_last_try", 0.0) < 2.0:
            return
        self._reopening, self._last_try = True, time.monotonic()

        def job():
            try:
                old = self.ser
                try: old.close()                           # may block for a long time on Windows: we are not the sender
                except Exception: pass
                try:
                    self._open(); self.reopens += 1; self._reopen_ok = True
                except Exception:
                    pass                                   # port not back yet: next try in 2 s
            finally:
                self._reopening = False
        threading.Thread(target=job, name="usb-reopen", daemon=True).start()

    def send_can(self, can_id: int, data: bytes):
        self.ser.write(encode_frame(UsbType.CAN_TX, can_id, data))

    def poll(self):
        if self.down_since is not None: return      # link being re-opened by write(): nothing to read
        try:
            n = self.ser.in_waiting                 # socket:// reports only "1 byte" -> read everything available
            data = self.ser.read(4096) if n else b""
        except Exception:
            return
        if data: yield from self.dec.feed(data)

    def close(self):
        self.ser.close()
