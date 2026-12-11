"""Laptop side of the belt link: BLE receive (bleak) -> decrypt + checks (BeltReceiver) -> BeltSample callbacks.

    stats = BeltStats(belt_key())          # pure logic, unit-tested: decrypt, replay/tamper rejection, lost packets
    link = BeltLink(stats, on_sample=print)
    asyncio.run(link.run())                 # scans for "ResQBelt*", connects, reconnects automatically

The medical ECU (step 4) uses the same BeltSample objects (common/belt_crypto.py, units in shared/protocol.yaml).
"""
import asyncio, time
from dataclasses import dataclass, field
from .belt_crypto import BeltReceiver, BeltSample, HDR, BODY
from .protocol import BLE_SERVICE_UUID, BLE_NOTIFY_UUID, BLE_LOST_MS, BleFlag

PACKET_LEN = HDR.size + BODY.size + 16          # 197 bytes


@dataclass
class BeltStats:
    key: bytes
    received: int = 0          # authentic packets
    rejected: int = 0          # forged / modified / replayed / wrong length
    lost: int = 0              # gaps in the sequence number
    leads_off: int = 0         # packets with the leads-off flag
    imu_errors: int = 0
    last_rx: float = 0.0       # time.monotonic() of the last authentic packet
    last_seq: int = -1
    rx_times: list = field(default_factory=list)

    def __post_init__(self):
        self.rx = BeltReceiver(self.key)

    def feed(self, pkt: bytes, now: float = None):
        """Decrypt + check one BLE notification. Returns a BeltSample or None (rejected)."""
        now = time.monotonic() if now is None else now
        if len(pkt) != PACKET_LEN:
            self.rejected += 1; return None
        s = self.rx.open(bytes(pkt))
        if s is None:
            self.rejected += 1; return None
        if self.last_seq >= 0 and (s.seq >> 20) == (self.last_seq >> 20) and s.seq - self.last_seq > 1:
            self.lost += s.seq - self.last_seq - 1          # same boot epoch: a gap means lost packets
        self.last_seq = s.seq
        self.received += 1
        if s.flags & BleFlag.LEADS_OFF: self.leads_off += 1
        if s.flags & BleFlag.IMU_ERROR: self.imu_errors += 1
        self.last_rx = now
        self.rx_times.append(now)
        self.rx_times = [t for t in self.rx_times if now - t < 1.0]
        return s

    def rate(self, now: float = None) -> int:
        now = time.monotonic() if now is None else now
        return sum(1 for t in self.rx_times if now - t < 1.0)

    def link_lost(self, now: float = None) -> bool:
        now = time.monotonic() if now is None else now
        return self.last_rx == 0 or (now - self.last_rx) * 1000 > BLE_LOST_MS


class BeltLink:
    """BLE client with automatic reconnection. on_sample(BeltSample) runs in the asyncio thread: keep it short."""
    IMPOSTOR_PACKETS = 20      # this many packets failing authentication and none valid -> fake belt (or wrong key)
    BLACKLIST_S = 60.0         # ignore that device for 60 s (a belt reflashed with the right key comes back after that)

    def __init__(self, stats: BeltStats, on_sample=None, on_status=None, name_prefix="ResQBelt", address=None):
        self.stats, self.on_sample, self.on_status = stats, on_sample, on_status or (lambda msg: print("  [belt]", msg))
        self.name_prefix, self.address, self.running, self.mtu = name_prefix, address, True, 0
        self.blacklist = {}        # address -> time.monotonic() until which it is ignored
        self.impostors = 0

    def _match(self, dev, adv):
        if self.blacklist.get(dev.address.upper(), 0) > time.monotonic():
            return False
        if self.address:
            return dev.address.upper() == self.address.upper()
        uuids = [u.lower() for u in (adv.service_uuids or [])]
        return (dev.name or adv.local_name or "").startswith(self.name_prefix) or BLE_SERVICE_UUID in uuids

    def _on_notify(self, _sender, data: bytearray):
        s = self.stats.feed(bytes(data))
        if s is not None and self.on_sample:
            self.on_sample(s)

    def impostor_check(self, address, bad, good, now=None):
        """A device that sends only packets failing AES-GCM authentication is a fake belt (or has the wrong key):
        disconnect and ignore it for BLACKLIST_S, then scan for the real belt again. Returns True to disconnect."""
        if good or bad < self.IMPOSTOR_PACKETS:
            return False
        now = time.monotonic() if now is None else now
        self.blacklist[address.upper()] = now + self.BLACKLIST_S
        self.impostors += 1
        self.on_status(f"!!! IMPOSTOR: {address} sent {bad} packets that failed authentication, 0 valid -> disconnected, "
                       f"ignored for {self.BLACKLIST_S:.0f} s (fake belt, or a belt flashed with another key)")
        return True

    async def run(self):
        from bleak import BleakScanner, BleakClient
        while self.running:
            self.on_status(f"scanning for {self.address or self.name_prefix + '*'} ...")
            dev = await BleakScanner.find_device_by_filter(self._match, timeout=10.0)
            if dev is None:
                self.on_status("belt not found (is it powered? blue LED blinking?) - retrying"); continue
            try:
                async with BleakClient(dev, disconnected_callback=lambda c: self.on_status("disconnected")) as client:
                    self.mtu = getattr(client, "mtu_size", 0)
                    self.on_status(f"connected to {dev.name} [{dev.address}], MTU {self.mtu}"
                                   + ("" if self.mtu == 0 or self.mtu >= PACKET_LEN + 3 else "  <-- TOO SMALL, packets will not arrive"))
                    rej0, ok0 = self.stats.rejected, self.stats.received
                    await client.start_notify(BLE_NOTIFY_UUID, self._on_notify)
                    while self.running and client.is_connected:
                        await asyncio.sleep(0.2)
                        bad, good = self.stats.rejected - rej0, self.stats.received - ok0
                        if self.impostor_check(dev.address, bad, good):
                            break                              # leaving the "async with" disconnects
            except Exception as e:                       # BLE stacks raise many kinds of errors: reconnect
                self.on_status(f"BLE error: {type(e).__name__}: {e} - reconnecting")
                await asyncio.sleep(1.0)
