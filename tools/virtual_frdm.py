#!/usr/bin/env python3
"""Virtual bench: simulates FRDM #2 (gateway + car) and FRDM #1 (supervisor) in Python, behind a TCP port.
Same protocol, same SecOC checks, same escalation timings as the firmware - so laptop software can be developed
and tested before (or without) the hardware.

  python tools/virtual_frdm.py                 # listens on localhost:5555
  python tools/bench.py --port socket://localhost:5555
"""
import argparse, socket, sys, time, pathlib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from common import protocol as P
from common.keys import secoc_key
from common.secoc import SecocSender, SecocReceiver, SecocError
from common.usb_link import encode_frame, FrameDecoder
from common.supervisor import Supervisor, SupIn, NEVER

RESYNC_S = 3.0          # = RQ_RESYNC_MS: no TIME_SYNC for 3 s -> accept the next one by its own time stamp (clock drift)



class Node:
    """One CAN node: own SecOC sender/receiver + synced clock (offset from the laptop's TIME_SYNC)."""
    def __init__(self, nid, key, own=()):
        self.nid, self.tx, self.rx, self.offset, self.synced = nid, SecocSender(key), SecocReceiver(key), 0, False
        self.seen, self.last_hb, self.last_sync = {}, 0, 0.0
        self.own = {0x200 + nid, *own}                  # CAN ids only this node sends (anti-spoofing, as rq_node.c)
        self.rejects = {r: 0 for r in P.IdsReason}

    def local(self): return int(time.monotonic() * 1000) & 0xFFFFFFFF
    def now(self): return (self.local() + self.offset) & 0xFFFFFFFF

    def receive(self, cid, frame):
        try:
            return self._receive(cid, frame)
        except SecocError as e:
            if self.synced: self.rejects[e.reason] += 1
            raise

    def _receive(self, cid, frame):
        if cid in self.own: raise SecocError(P.IdsReason.SPOOFED_ID, cid)
        cls = P.message_class(cid)
        if cls is None: raise SecocError(P.IdsReason.UNKNOWN_ID, cid)
        frame = frame[:cls.SIZE + P.SECOC_TRAILER_LEN]
        resync = not self.synced or time.monotonic() - self.last_sync > RESYNC_S     # same rule as rq_node.c
        if cid == P.TimeSyncMsg.CAN_ID and resync:
            ts = int.from_bytes(frame[cls.SIZE + 4:cls.SIZE + 8], "little")
            pl = self.rx.verify(cid, frame, ts)
        elif not self.synced:
            raise SecocError(P.IdsReason.LATE, cid)
        else:
            pl = self.rx.verify(cid, frame, self.now())
        m = cls.unpack(pl)
        if isinstance(m, P.TimeSyncMsg):
            self.offset = (m.master_time_ms + 1 - self.local()) & 0xFFFFFFFF; self.synced = True; self.last_sync = time.monotonic()
        if isinstance(m, P.HeartbeatMsg): self.seen[m.node] = time.monotonic()
        return m

    def alive(self, nid): return time.monotonic() - self.seen.get(nid, -99) < P.HEARTBEAT_LOST_MS / 1000

    def secure(self, cid, msg): self.own.add(cid); return self.tx.protect(cid, msg.pack(), self.now())


class VirtualBench:
    def __init__(self, conn):
        key = secoc_key()
        self.conn, self.dec = conn, FrameDecoder()
        self.vgw = Node(P.NodeId.VGW, key, own=(P.VehicleStatusMsg.CAN_ID,))
        self.sup = Node(P.NodeId.SUP, key, own=(P.StopCmdMsg.CAN_ID, P.MrmPhaseMsg.CAN_ID, P.IdsAlertMsg.CAN_ID))
        self.ids_win, self.ids_win_t, self.flood_sent, self.last_ids_tx, self.last_reject_log = 0, 0.0, False, 0.0, 0.0
        self.bus = []                                   # frames on the virtual CAN bus: (sender, cid, bytes)
        self.drive, self.drive_t, self.speed, self.mrm, self.limit, self.stop = 0, -99, 0.0, 0, 0xFFFF, False
        self.sup_logic = Supervisor(int(time.monotonic() * 1000))
        self.med, self.med_t, self.ev_ok, self.ev_reset, self.ev_manual = None, 0.0, False, False, False
        self.t = {"hb": 0, "mrm": 0, "vs": 0, "ctl": 0, "stats": time.monotonic()}

    def to_laptop(self, ftype, cid, data): self.conn.sendall(encode_frame(ftype, cid, data))
    def log(self, s):                                   # like the firmware: 60-byte LOG chunks, the last one ends with \n
        b = s.encode() + b"\n"
        for i in range(0, len(b), 60): self.to_laptop(P.UsbType.LOG, 0, b[i:i + 60])

    def put_bus(self, sender, cid, frame):
        self.bus.append((sender, cid, frame))

    # ---------------- FRDM #2 ----------------
    def vgw_handle(self, m):
        if isinstance(m, P.DriveCmdMsg): self.drive, self.drive_t = m.speed_kmh_x10, time.monotonic()
        elif isinstance(m, P.MrmPhaseMsg):
            self.mrm, self.haz = m.phase, m.hazard_on
            self.limit = m.target_speed_kmh_x10 if m.phase >= P.MrmPhase.DECEL else 0xFFFF
            if m.phase == 0: self.stop = False
        elif isinstance(m, P.StopCmdMsg): self.stop = True

    def vgw_control(self):
        fresh = time.monotonic() - self.drive_t < P.DRIVE_CMD_LOST_MS / 1000
        sup = self.vgw.alive(P.NodeId.SUP)
        target = min(self.drive if fresh else 0, self.limit)
        if self.stop or not sup: target = 0
        step = 6
        self.speed = min(target, self.speed + step) if self.speed < target else max(target, self.speed - step)

    # ---------------- FRDM #1 (same decision logic as the firmware: common/supervisor.py) ----------------
    def sup_handle(self, m):
        if isinstance(m, P.VehicleStatusMsg): self.sup_speed = m.speed_kmh_x10
        elif isinstance(m, P.MedicalStateMsg):
            self.med = m; self.med_t = time.monotonic()
        elif isinstance(m, P.DriverResponseMsg):
            if m.ok_pressed == P.DriverResponse.OK: self.ev_ok = True
            elif m.ok_pressed == P.DriverResponse.RESET: self.ev_reset = True

    def sup_step(self):
        now = int(time.monotonic() * 1000)
        m = self.med
        i = SupIn(med_age_ms=int((time.monotonic() - self.med_t) * 1000) if m else NEVER,
                  med_state=m.state if m else P.DriverState.UNKNOWN, med_class=m.event_class if m else 0,
                  hands=m.hands if m else P.HandsOn.ON, speed_x10=self.sup_speed,
                  ok_event=self.ev_ok, reset_event=self.ev_reset, manual_event=self.ev_manual)
        self.ev_ok = self.ev_reset = self.ev_manual = False
        prev = self.sup_logic.phase
        self.sup_logic.step(i, now)
        if self.sup_logic.msg:
            print(f"[SUP] MRM {P.MrmPhase(prev).name} -> {self.sup_logic.phase.name} [{self.sup_logic.reason.name}] {self.sup_logic.msg}")
        if self.sup_logic.send_stop and self.sup.synced:
            self.put_bus("SUP", P.StopCmdMsg.CAN_ID, self.sup.secure(P.StopCmdMsg.CAN_ID, P.StopCmdMsg(reason=int(self.sup_logic.reason))))
        return now

    def sup_ids(self, e, cid):
        """FRDM #1 IDS, same rules as main_sup.c: rate-limited log, FLOOD at >= 20 rejections in 1 s, alerts max 10/s."""
        now = time.monotonic()
        if self.ids_win == 0: self.ids_win_t = now
        self.ids_win += 1
        if self.ids_win <= 3: print(f"[SUP] IDS: rejected {e}")
        reason = e.reason
        if self.ids_win >= 20 and not self.flood_sent:
            self.flood_sent = True; reason = P.IdsReason.FLOOD
            print(f"[SUP] IDS: FLOOD - {self.ids_win} rejected frames within 1 s")
        elif now - self.last_ids_tx < 0.1:
            return
        self.last_ids_tx = now
        self.put_bus("SUP", P.IdsAlertMsg.CAN_ID, self.sup.secure(P.IdsAlertMsg.CAN_ID, P.IdsAlertMsg(reason=reason, bad_can_id=cid)))

    @property
    def phase(self): return int(self.sup_logic.phase)

    # ---------------- loop ----------------
    def step(self):
        data = b""
        try: data = self.conn.recv(4096)
        except BlockingIOError: pass
        if data == b"" and data is not None and getattr(self, "_closed", False): return False
        for ftype, cid, frame in self.dec.feed(data):
            if ftype != P.UsbType.CAN_TX: continue
            try: self.vgw_handle(self.vgw.receive(cid, frame))
            except SecocError as e:
                if cid in (P.DriveCmdMsg.CAN_ID, P.TimeSyncMsg.CAN_ID) and time.monotonic() - self.last_reject_log >= 0.2:
                    self.last_reject_log = time.monotonic(); self.log(f"VGW reject from laptop {e}")
            self.put_bus("LAPTOP", cid, frame)                 # forwarded unchanged: FRDM #1 runs its own checks + IDS
        # deliver bus frames
        while self.bus:
            sender, cid, frame = self.bus.pop(0)
            if sender != "LAPTOP":
                self.to_laptop(P.UsbType.CAN_RX, cid, frame)     # the laptop sees all bus traffic (VGW mirrors its own frames)
            if sender == "SUP":                                    # laptop frames were already checked by the VGW above
                try: self.vgw_handle(self.vgw.receive(cid, frame))
                except SecocError: pass
            if sender != "SUP":
                try: self.sup_handle(self.sup.receive(cid, frame))
                except SecocError as e:
                    if self.sup.synced: self.sup_ids(e, cid)
        now = time.monotonic()
        if now - self.t["ctl"] >= 0.01: self.t["ctl"] = now; self.vgw_control()
        if now - self.t["hb"] >= 0.2:
            self.t["hb"] = now
            for n in (self.vgw, self.sup):
                if n.synced:
                    cid = 0x200 + n.nid
                    self.put_bus("VGW" if n is self.vgw else "SUP", cid, n.secure(cid, P.HeartbeatMsg(node=n.nid, uptime_ms=n.local(), status=0)))
        if now - self.t["vs"] >= 0.05 and self.vgw.synced:
            self.t["vs"] = now
            self.put_bus("VGW", P.VehicleStatusMsg.CAN_ID, self.vgw.secure(P.VehicleStatusMsg.CAN_ID, P.VehicleStatusMsg(speed_kmh_x10=int(self.speed), wheel_rpm=int(self.speed / 6), lane_ok=1)))
        if self.ids_win and now - self.ids_win_t >= 1.0:
            if self.ids_win > 3: print(f"[SUP] IDS: {self.ids_win} rejected in 1 s")
            self.ids_win, self.flood_sent = 0, False
        if now - self.t["stats"] >= 2.0:                       # same counters as the real VGW stats line
            self.t["stats"] = now; r = self.vgw.rejects
            self.log(f"VGW stats: virtual | rejects {sum(r.values())} (mac {r[P.IdsReason.BAD_MAC]} rep {r[P.IdsReason.REPLAY]} "
                     f"late {r[P.IdsReason.LATE]} unk {r[P.IdsReason.UNKNOWN_ID]} spoof {r[P.IdsReason.SPOOFED_ID]})")
        now_ms = self.sup_step()
        if (now - self.t["mrm"] >= 0.1 or self.sup_logic.changed) and self.sup.synced:
            self.t["mrm"] = now
            sl = self.sup_logic
            self.put_bus("SUP", P.MrmPhaseMsg.CAN_ID, self.sup.secure(P.MrmPhaseMsg.CAN_ID, P.MrmPhaseMsg(
                phase=int(sl.phase), target_speed_kmh_x10=sl.target_speed(now_ms), hazard_on=sl.hazard, reason=int(sl.reason))))
        return True

    sup_speed = 0


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, default=5555); a = ap.parse_args()
    srv = socket.socket(); srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", a.port)); srv.listen(1)
    print(f"virtual FRDM #1 + #2 on socket://localhost:{a.port}  (Ctrl+C to stop)")
    while True:
        conn, _ = srv.accept(); conn.setblocking(False); print("laptop connected")
        vb = VirtualBench(conn)
        try:
            while True:
                vb.step(); time.sleep(0.002)
        except (ConnectionResetError, BrokenPipeError):
            print("laptop disconnected")


if __name__ == "__main__":
    main()
