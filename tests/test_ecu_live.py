"""End-to-end: fake belt -> injected seizure -> MedicalEcu -> MEDICAL_STATE over SecOC -> virtual FRDM #1/#2
(tools/virtual_frdm.py, same checks as the firmware) -> MRM escalation WARN -> HAZARD -> DECEL -> STOPPED."""
import socket, sys, threading, time, pathlib
import pytest
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P

KEY = bytes(range(16))


@pytest.fixture
def virtual_boards(monkeypatch):
    import tools.virtual_frdm as V
    monkeypatch.setattr(V, "secoc_key", lambda: KEY)
    monkeypatch.setattr(P, "ALERT_MS", 1000); monkeypatch.setattr(P, "HAZARD_MS", 200); monkeypatch.setattr(P, "DECEL_MS", 800)
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1); port = srv.getsockname()[1]
    st = {"run": True, "vb": None, "phases": []}

    def serve():
        conn, _ = srv.accept(); conn.setblocking(False)
        vb = V.VirtualBench(conn); st["vb"] = vb
        while st["run"]:
            try: vb.step()
            except (BlockingIOError, ConnectionResetError, BrokenPipeError, OSError): break
            if not st["phases"] or st["phases"][-1] != vb.phase: st["phases"].append(vb.phase)
            time.sleep(0.002)
    th = threading.Thread(target=serve, daemon=True); th.start()
    yield f"socket://127.0.0.1:{port}", st
    st["run"] = False; th.join(1); srv.close()


def test_seizure_reaches_the_boards(virtual_boards, monkeypatch):
    url, st = virtual_boards
    import tools.ecu_live as L
    monkeypatch.setattr("common.keys.secoc_key", lambda: KEY)
    monkeypatch.setattr("tools.bench.secoc_key", lambda: KEY)
    live = L.EcuLive(url, L.FakeSource("normal:600", subject=2), speed=30, quiet=True)
    live.prewarm(20)                                     # 20 s of belt data analysed instantly (no frames sent)
    for f in (live.reader,): threading.Thread(target=f, daemon=True).start()
    # Latencies are measured in BELT-DATA time (ECU time = packets x 100 ms), not wall-clock time: on a slower laptop
    # the loop runs slower than real time, which stretches wall-clock delays but not what the ECU actually needed.
    k, t0, e_inj, e_warn = 0, time.monotonic(), None, None
    e0 = live.a.t_s
    while time.monotonic() - t0 < 60 and live.a.t_s - e0 < 14:
        if e_inj is None and live.a.t_s - e0 > 2.0:
            live.inj.start("seizure", 30); e_inj = live.a.t_s
        live.cycle(k); k += 1
        if e_warn is None and live.phase >= P.MrmPhase.WARN: e_warn = live.a.t_s
        if live.phase >= P.MrmPhase.STOPPED: break
        time.sleep(0.05)
    live.running = False
    assert live.rejected == 0 and live.ids == 0                          # every frame authentic, no IDS alert
    assert e_warn is not None, f"no WARN; ECU said {live.a.state_name} {live.a.reason}"
    assert e_warn - e_inj <= 6.0, f"seizure -> FRDM #1 WARN took {e_warn - e_inj:.1f} s of belt data"
    assert st["phases"][:4] == [P.MrmPhase.NONE, P.MrmPhase.WARN, P.MrmPhase.HAZARD, P.MrmPhase.DECEL]
    assert live.a.event_class == P.EventClass.SEIZURE


def test_service_reset_returns_to_normal_at_once(virtual_boards, monkeypatch):
    """Demo key R after a stop: the ECU restarts at NORMAL in the same cycle (no 15-20 s UNRESPONSIVE -> CHECKING ->
    NORMAL wait), FRDM #1 goes back to NONE and does NOT escalate again from the old seizure still in the windows."""
    url, st = virtual_boards
    import tools.ecu_live as L
    monkeypatch.setattr("common.keys.secoc_key", lambda: KEY)
    monkeypatch.setattr("tools.bench.secoc_key", lambda: KEY)
    live = L.EcuLive(url, L.FakeSource("normal:600", subject=2), speed=30, quiet=True)
    live.prewarm(20)
    threading.Thread(target=live.reader, daemon=True).start()
    live.inj.start("seizure")                            # default 40 s, like the simulator key 1
    k, t0 = 0, time.monotonic()
    while time.monotonic() - t0 < 60 and live.phase < P.MrmPhase.STOPPED:
        live.cycle(k); k += 1; time.sleep(0.05)
    assert live.phase >= P.MrmPhase.STOPPED and live.a.state in (P.DriverState.ALERT, P.DriverState.UNRESPONSIVE)
    live.request_service_reset()
    for _ in range(2): live.cycle(k); k += 1             # the ECU runs every 2nd cycle: its next step handles the reset
    assert live.a.state == P.DriverState.NORMAL and not live.inj.active
    worst, t1, back = P.DriverState.NORMAL, time.monotonic(), None
    e1 = live.a.t_s
    while time.monotonic() - t1 < 40 and live.a.t_s - e1 < 15:   # 15 s of belt data: grace (10 s) and after
        live.cycle(k); k += 1; time.sleep(0.05)
        if back is None and live.phase == P.MrmPhase.NONE: back = live.a.t_s - e1
        if live.a.state in (P.DriverState.CHECKING, P.DriverState.ALERT, P.DriverState.UNRESPONSIVE): worst = live.a.state
    live.running = False
    assert back is not None and back <= 1.0, "FRDM #1 did not go back to NONE after the reset"
    assert live.phase == P.MrmPhase.NONE, f"supervisor escalated again: {P.MrmPhase(live.phase).name}"
    assert worst == P.DriverState.NORMAL, f"ECU raised {P.DriverState(worst).name} again from the old seizure: {live.a.reason}"
