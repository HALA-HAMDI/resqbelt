"""Step 3 - attack library: what an attacker on the CAN bus can try. Used by tools/bench.py ("attack ..." commands)
and tools/attack_suite.py (automatic campaign + report).

Threat model (stated in the paper):
  * The attacker is a node on the CAN bus (e.g. a compromised infotainment unit or an OBD dongle). In the demo the
    laptop plays this node: FRDM #2 forwards laptop frames to the bus unchanged, so FRDM #1 sees exactly what a node on
    the bus would send.
  * The attacker does NOT have the SecOC key. It can read every frame on the bus, record it, change it, delay it,
    re-send it, and send its own frames with any CAN id.

  forge   invent a frame (random MAC)                         -> BAD_MAC
  tamper  change bytes of a genuine frame in transit           -> BAD_MAC
  replay  re-send a genuine frame recorded earlier             -> REPLAY  (SPOOFED_ID if the id belongs to the receiver)
  delay   hold back a genuine frame and release it later       -> LATE
  spoof   send with an id that belongs to another node         -> SPOOFED_ID at that node
  flood   send many frames fast (unknown + forged ids)          -> FLOOD

The "delay" attack needs a genuine frame that the attacker intercepted before the receiver saw it (man-in-the-middle).
We create it with the real key and hold it back; the attacker code never signs anything itself.
"""
import os, struct, time
from common import protocol as P
from common.usb_link import encode_frame


def _usb(cid, frame):
    return encode_frame(P.UsbType.CAN_TX, cid, frame)


def forged(cid, payload, now_ms):
    """A frame made without the key: plausible counter + timestamp (current time), random 8-byte MAC."""
    return payload + struct.pack("<II", now_ms, now_ms) + os.urandom(P.SECOC_MAC_LEN)


def tampered(frame, offset, new_bytes):
    """A genuine frame with some payload bytes changed in transit (the MAC is left as it was)."""
    b = bytearray(frame); b[offset:offset + len(new_bytes)] = new_bytes
    return bytes(b)


# name -> (what the attacker wants, expected detection at FRDM #1, needs a recorded frame)
CATALOG = {
    "stop":         ("stop the car with a fake STOP command",                       "SPOOFED_ID (FRDM #1 owns 0x050) / BAD_MAC at FRDM #2", None),
    "drive":        ("make the car speed up to 120 km/h (fake DRIVE_CMD)",          "BAD_MAC", None),
    "medical":      ("fake a medical emergency (UNRESPONSIVE) -> needless stop",    "BAD_MAC", None),
    "ok":           ("cancel the 'Are you OK?' question for the driver (fake OK)",  "BAD_MAC", None),
    "reset":        ("restart a car stopped after an emergency (fake RESET)",        "BAD_MAC", None),
    "tamper":       ("change a real speed command from 40 to 120 km/h in transit",  "BAD_MAC", None),
    "spoof":        ("send a fake VEHICLE_STATUS 'speed 0' with FRDM #2's id",       "BAD_MAC / SPOOFED_ID at FRDM #2", None),
    "flood":        ("overload the bus and the IDS (1200 frames in 3 s)",            "FLOOD", None),
    "late":         ("deliver a real RESET 300 ms late (man-in-the-middle delay)",   "LATE", None),
    "replay-stop":  ("re-send a recorded real STOP command",                         "SPOOFED_ID / REPLAY at FRDM #2", "stop"),
    "replay-mrm":   ("re-send a recorded real MRM_PHASE = ECALL",                    "SPOOFED_ID / REPLAY at FRDM #2", "mrm_ecall"),
    "replay-alert": ("re-send recorded real MEDICAL_STATE = ALERT frames",           "REPLAY", "med_alert"),
    "replay-reset": ("re-send a recorded real RESET to restart a stopped car",       "REPLAY", "reset"),
}


class Attacker:
    """Builds attack frames and schedules them on the bench's send queue (bench.inject(due_s, usb_bytes, label))."""

    def __init__(self, bench, now_ms):
        self.b, self.now_ms = bench, now_ms

    def _sched(self, cid, frames, spread_s, label, delay_s=0.0):
        t0 = time.monotonic() + delay_s
        n = len(frames)
        for i, f in enumerate(frames):
            self.b.inject(t0 + (spread_s * i / max(1, n - 1) if n > 1 else 0.0), _usb(cid, f) if cid is not None else f, label)
        return n

    def _forge_n(self, msg, n, spread_s, label):
        cid = msg.CAN_ID
        # build each frame when it is due would be more realistic; building now with "now" stamps is enough: the MAC
        # check comes first, so a forged frame is rejected as BAD_MAC whatever its timestamp
        return self._sched(cid, [forged(cid, msg.pack(), self.now_ms()) for _ in range(n)], spread_s, label)

    def run(self, name):
        """Launch one attack. Returns the number of frames scheduled. Raises KeyError / LookupError."""
        if name == "stop":
            return self._forge_n(P.StopCmdMsg(reason=P.MrmReason.MANUAL), 5, 0.5, name)
        if name == "drive":
            return self._forge_n(P.DriveCmdMsg(speed_kmh_x10=1200, steer_pct=0), 10, 1.0, name)
        if name == "medical":
            return self._forge_n(P.MedicalStateMsg(state=P.DriverState.UNRESPONSIVE, event_class=P.EventClass.SEIZURE, confidence_pct=99,
                                                   hands=P.HandsOn.OFF, sensor_ok=1, hr_bpm=40, resp_rpm=4), 20, 2.0, name)
        if name == "ok":
            return self._forge_n(P.DriverResponseMsg(ok_pressed=P.DriverResponse.OK), 5, 1.0, name)
        if name == "reset":
            return self._forge_n(P.DriverResponseMsg(ok_pressed=P.DriverResponse.RESET), 5, 1.0, name)
        if name == "spoof":
            return self._forge_n(P.VehicleStatusMsg(speed_kmh_x10=0, wheel_rpm=0, lane_ok=1, hands=0), 10, 1.0, name)
        if name == "tamper":
            cid, frames = P.DriveCmdMsg.CAN_ID, []
            for _ in range(10):        # a genuine frame from the laptop (speed 40), then 120 km/h written over the speed field
                g = self.b.tx.protect(cid, P.DriveCmdMsg(speed_kmh_x10=400, steer_pct=0).pack(), self.now_ms())
                frames.append(tampered(g, 0, struct.pack("<H", 1200)))
            return self._sched(cid, frames, 1.0, name)
        if name == "late":
            cid = P.DriverResponseMsg.CAN_ID
            g = self.b.tx.protect(cid, P.DriverResponseMsg(ok_pressed=P.DriverResponse.RESET).pack(), self.now_ms())
            return self._sched(cid, [g], 0.0, name, delay_s=0.3)
        if name == "flood":
            frames, t0 = [], time.monotonic()
            for i in range(1200):      # 400 frames/s for 3 s: 3 of 4 with an unknown top-priority id, 1 of 4 forged STOP
                if i % 4: frames.append(_usb(0x001, os.urandom(8)))
                else: frames.append(_usb(P.StopCmdMsg.CAN_ID, forged(P.StopCmdMsg.CAN_ID, P.StopCmdMsg().pack(), self.now_ms())))
            for i, f in enumerate(frames): self.b.inject(t0 + 3.0 * i / len(frames), f, name)
            return len(frames)
        if name.startswith("replay-"):
            key = CATALOG[name][2]
            rec = self.b.captured.get(key)
            if rec is None:
                raise LookupError(f"nothing recorded yet for {name}: the attacker must first see a real '{key}' frame on the bus")
            cid, frame = rec
            n = 10 if name == "replay-alert" else 3
            return self._sched(cid, [frame] * n, 1.0, name)
        raise KeyError(name)
