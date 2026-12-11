"""End-to-end test of the laptop <-> FRDM protocol on the virtual bench (no hardware):
time sync, secured traffic both ways, driving, escalation to a signed STOP, and an IDS alert on a forged frame."""
import os, socket, sys, time, pathlib
import pytest
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P
from common.secoc import SecocSender, SecocReceiver
from common.usb_link import encode_frame, FrameDecoder

KEY = bytes(range(16))


@pytest.fixture
def bench(monkeypatch):
    import tools.virtual_frdm as V
    monkeypatch.setattr(V, "secoc_key", lambda: KEY)
    monkeypatch.setattr(P, "ALERT_MS", 300); monkeypatch.setattr(P, "HAZARD_MS", 100); monkeypatch.setattr(P, "DECEL_MS", 600)
    a, b = socket.socketpair(); b.setblocking(False); a.setblocking(False)
    return V.VirtualBench(b), a


def test_drive_escalate_stop_and_ids(bench):
    vb, lap = bench
    tx, rx, dec = SecocSender(KEY), SecocReceiver(KEY), FrameDecoder()
    now = lambda: int(time.time() * 1000) & 0xFFFFFFFF
    def send(msg, cid=None):
        cid = cid or msg.CAN_ID
        lap.sendall(encode_frame(P.UsbType.CAN_TX, cid, tx.protect(cid, msg.pack(), now())))
    seen, phases, ids, stop = set(), [], [], False
    state = P.DriverState.NORMAL
    t0 = time.time(); k = 0
    while time.time() - t0 < 3.0:
        if k % 50 == 0: send(P.TimeSyncMsg(master_time_ms=now()))
        send(P.DriveCmdMsg(speed_kmh_x10=300))
        if time.time() - t0 > 0.5: state = P.DriverState.ALERT
        send(P.MedicalStateMsg(state=state, event_class=P.EventClass.SEIZURE if state == P.DriverState.ALERT else 0))
        if k == 30:   # attacker without the key forges a STOP
            lap.sendall(encode_frame(P.UsbType.CAN_TX, P.StopCmdMsg.CAN_ID, SecocSender(os.urandom(16)).protect(P.StopCmdMsg.CAN_ID, P.StopCmdMsg().pack(), now())))
        for _ in range(10): vb.step()
        try: data = lap.recv(65536)
        except BlockingIOError: data = b""
        for ft, cid, fr in dec.feed(data):
            if ft != P.UsbType.CAN_RX: continue                                 # LOG lines (e.g. "VGW reject from laptop")
            cls = P.message_class(cid)
            m = cls.unpack(rx.verify(cid, fr[:cls.SIZE + 16], now()))          # raises if anything is not authentic
            seen.add(type(m).__name__)
            if isinstance(m, P.MrmPhaseMsg) and (not phases or phases[-1] != m.phase): phases.append(m.phase)
            if isinstance(m, P.IdsAlertMsg): ids.append(P.IdsReason(m.reason))
            if isinstance(m, P.StopCmdMsg): stop = True
        k += 1; time.sleep(0.01)
    assert {"HeartbeatMsg", "VehicleStatusMsg", "MrmPhaseMsg"} <= seen
    assert phases[:5] == [P.MrmPhase.NONE, P.MrmPhase.WARN, P.MrmPhase.HAZARD, P.MrmPhase.DECEL, P.MrmPhase.STOPPED]
    assert stop and vb.speed == 0
    assert P.IdsReason.SPOOFED_ID in ids          # STOP_CMD is an id only FRDM #1 sends: caught before the MAC check
    assert vb.vgw.rejects[P.IdsReason.BAD_MAC] >= 1   # FRDM #2 (does not own 0x050) rejects it on the MAC


def test_drifted_clock_resyncs_after_a_gap():
    """A node whose clock drifted > 100 ms ahead (MCU clock ~1 %, laptop silent for 40 s) rejects TIME_SYNC as LATE;
    after 3 s without a valid sync it accepts the next authentic TIME_SYNC by its own stamp and recovers."""
    import tools.virtual_frdm as V
    from common.secoc import SecocError
    n, tx = V.Node(P.NodeId.VGW, KEY), SecocSender(KEY)
    laptop = lambda: int(time.time() * 1000) & 0xFFFFFFFF
    def ts(): return tx.protect(P.TimeSyncMsg.CAN_ID, P.TimeSyncMsg(master_time_ms=laptop()).pack(), laptop())
    n.receive(P.TimeSyncMsg.CAN_ID, ts()); assert n.synced
    n.offset = (n.offset + 400) & 0xFFFFFFFF                                  # clock now 400 ms ahead
    with pytest.raises(SecocError):                                           # recent sync: a late-looking sync is refused
        n.receive(P.TimeSyncMsg.CAN_ID, ts())
    n.last_sync -= V.RESYNC_S + 0.1                                           # no valid sync for > 3 s
    good = ts(); n.receive(P.TimeSyncMsg.CAN_ID, good)
    drive = tx.protect(P.DriveCmdMsg.CAN_ID, P.DriveCmdMsg(speed_kmh_x10=400).pack(), laptop())
    assert n.receive(P.DriveCmdMsg.CAN_ID, drive).speed_kmh_x10 == 400       # back in sync: normal frames accepted
    with pytest.raises(SecocError):                                           # replaying an old sync is still refused
        n.receive(P.TimeSyncMsg.CAN_ID, good)
