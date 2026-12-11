"""Step 3: cybersecurity attacks. Every attack must be rejected for the right reason, never change what the car does,
and be visible to the IDS. The full campaign (tools/attack_suite.py) runs against the virtual boards (~75 s)."""
import os, socket, sys, threading, time, pathlib
import pytest
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P
from common.secoc import SecocSender, SecocReceiver, SecocError
from common.belt_crypto import BeltReceiver
from common.belt_link import BeltLink, BeltStats
from tools.attacks import forged, tampered, CATALOG
from tools.fake_belt import FakeBelt, BeltAttack

KEY = bytes(range(16))


def _reason(rx, cid, frame, now):
    try:
        rx.verify(cid, frame, now); return None
    except SecocError as e:
        return e.reason


def test_frame_attacks_rejected_for_the_right_reason():
    tx, rx, now = SecocSender(KEY), SecocReceiver(KEY), 1_000_000
    cid = P.DriverResponseMsg.CAN_ID
    reset = P.DriverResponseMsg(ok_pressed=P.DriverResponse.RESET).pack()
    assert _reason(rx, cid, forged(cid, reset, now), now) == P.IdsReason.BAD_MAC                      # forge
    g = tx.protect(P.DriveCmdMsg.CAN_ID, P.DriveCmdMsg(speed_kmh_x10=400).pack(), now)
    assert _reason(rx, P.DriveCmdMsg.CAN_ID, tampered(g, 0, (1200).to_bytes(2, "little")), now) == P.IdsReason.BAD_MAC   # tamper
    real = tx.protect(cid, reset, now)
    assert _reason(rx, cid, real, now + 5) is None                                                    # genuine: accepted
    assert _reason(rx, cid, real, now + 2000) == P.IdsReason.REPLAY                                   # replay
    held = tx.protect(cid, reset, now + 3000)
    assert _reason(rx, cid, held, now + 3300) == P.IdsReason.LATE                                     # delayed 300 ms
    assert _reason(rx, cid, tx.protect(cid, reset, now + 3400), now + 3405) is None                   # life goes on


def test_virtual_nodes_flag_spoofed_ids():
    """A node seeing one of its OWN CAN ids from someone else rejects it as SPOOFED_ID, even with a valid MAC."""
    from tools.virtual_frdm import Node
    sup = Node(P.NodeId.SUP, KEY, own=(P.StopCmdMsg.CAN_ID,))
    sup.synced = True
    stop = SecocSender(KEY).protect(P.StopCmdMsg.CAN_ID, P.StopCmdMsg().pack(), sup.now())
    with pytest.raises(SecocError) as e:
        sup.receive(P.StopCmdMsg.CAN_ID, stop)
    assert e.value.reason == P.IdsReason.SPOOFED_ID and sup.rejects[P.IdsReason.SPOOFED_ID] == 1


@pytest.mark.parametrize("kind", ["wrongkey", "inject", "tamper", "replay"])
def test_fake_belt_attacks_are_rejected(kind):
    rx, att, good = BeltReceiver(KEY), BeltAttack(kind), 0
    for s in FakeBelt("normal:15"):
        for p in att.packets(KEY, s):
            good += rx.open(p) is not None
    assert rx.rejected == att.rejected_expected > 0
    assert good == (0 if kind == "wrongkey" else 150 - att.rejected_expected * (kind == "tamper"))


def test_injected_fake_seizure_never_reaches_the_ecu():
    """Real calm driver + an attacker's forged seizure stream: the ECU only ever sees the real data -> no alarm."""
    from ecu.pipeline import MedicalEcu
    st, ecu, att, states = BeltStats(KEY), MedicalEcu(), BeltAttack("inject"), []
    for s in FakeBelt("normal:40", subject=2):
        got = [x for x in (st.feed(p) for p in att.packets(KEY, s)) if x is not None]
        for x in (got or [None]): a = ecu.feed(x)
        states.append(a.state)
    assert st.rejected == att.rejected_expected and P.DriverState.ALERT not in states and P.DriverState.UNRESPONSIVE not in states


def test_ble_impostor_is_disconnected_and_ignored():
    msgs = []
    bl = BeltLink(BeltStats(KEY), on_status=msgs.append)
    assert not bl.impostor_check("AA:BB", bad=19, good=0, now=0)          # not enough evidence yet
    assert not bl.impostor_check("AA:BB", bad=50, good=10, now=0)         # some valid packets: real belt, bad radio
    assert bl.impostor_check("aa:bb", bad=20, good=0, now=0) and "IMPOSTOR" in msgs[-1]
    class D: address = "AA:BB"; name = "ResQBelt-01"
    class A: service_uuids = []; local_name = "ResQBelt-01"
    assert bl.blacklist["AA:BB"] == BeltLink.BLACKLIST_S
    bl.blacklist["AA:BB"] = time.monotonic() + 60
    assert not bl._match(D, A)                                            # ignored while blacklisted
    bl.blacklist["AA:BB"] = time.monotonic() - 1
    assert bl._match(D, A)                                                # back after the timeout


def test_catalog_covers_every_attack_in_the_suite():
    src = (ROOT / "tools" / "attack_suite.py").read_text()
    for name in CATALOG:
        assert f'"{name}"' in src, name


@pytest.fixture
def virtual_boards(monkeypatch):
    import tools.virtual_frdm as V, tools.bench as B
    monkeypatch.setattr(V, "secoc_key", lambda: KEY); monkeypatch.setattr(B, "secoc_key", lambda: KEY)
    srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
    port, stop = srv.getsockname()[1], threading.Event()

    def serve():
        conn, _ = srv.accept(); conn.setblocking(False)
        vb = V.VirtualBench(conn)
        try:
            while not stop.is_set():
                vb.step(); time.sleep(0.002)
        except OSError:
            pass
    threading.Thread(target=serve, daemon=True).start()
    yield f"socket://127.0.0.1:{port}"
    stop.set(); srv.close()


def test_full_attack_campaign_on_virtual_boards(virtual_boards, tmp_path, capsys):
    """The same campaign as on the real boards: 13 attacks, all must be blocked AND detected."""
    from tools.attack_suite import main
    assert main(["--port", virtual_boards, "--out", str(tmp_path), "--label", "test"]) == 0
    report = next(tmp_path.glob("*_report.md")).read_text()
    assert "13/13 attacks blocked and detected" in report and "FAIL" not in report
