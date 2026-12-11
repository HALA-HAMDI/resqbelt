"""Step 6: simulator + driver HMI. Input logic (hands-on detection, cruise speed, wheel mapping) and a headless run of the
real simulator against the virtual boards: seizure -> "Are you OK?" -> OK cancels; VF -> safe stop -> ECALL."""
import json, os, socket, sys, threading, time, pathlib
import pytest
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy"); os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
from common import protocol as P
from sim.controls import HandsDetector, Cruise, ControlMap, is_operator_pad, pad_button_name

KEY = bytes(range(16))
pygame = pytest.importorskip("pygame")


def test_hands_on_while_steering_off_when_still():
    h, t = HandsDetector(off_s=5.0), 0.0
    import math
    for _ in range(200):                                     # 10 s of small corrections
        t += 0.05; assert h.update(0.05 * math.sin(t * 2), t) == P.HandsOn.ON
    for _ in range(90):                                      # wheel held perfectly still for 4.5 s: still ON
        t += 0.05; st = h.update(0.0, t)
    assert st == P.HandsOn.ON
    for _ in range(20): t += 0.05; st = h.update(0.0, t)     # > 5 s without any movement
    assert st == P.HandsOn.OFF
    t += 0.05; assert h.update(0.1, t) == P.HandsOn.ON       # one correction: hands back


def test_hands_erratic_on_violent_jerks_and_forced_off():
    h, t, v = HandsDetector(), 0.0, 0.0
    states = []
    for i in range(40):                                      # +-0.6 every 0.15 s (seizure-like jerks)
        t += 0.05; v = 0.6 if (i // 3) % 2 else -0.6; states.append(h.update(v, t))
    assert P.HandsOn.ERRATIC in states
    for _ in range(60): t += 0.05; h.update(0.0, t)          # calm again for 3 s
    t += 0.05; assert h.update(0.02, t) == P.HandsOn.ON
    h.forced_off = True; assert h.update(0.3, t + 0.1) == P.HandsOn.OFF
    h.touch(t + 0.2); assert h.update(0.31, t + 0.25) == P.HandsOn.ON


def test_cruise_steps_and_auto_repeat():
    c = Cruise(0)
    c.press(+1, 0.0); assert c.update(0.1) == 5
    assert c.update(0.5) == 10 and c.update(0.6) == 10 and c.update(0.63) == 15   # held: repeats
    c.release(+1); c.update(5.0); assert c.kmh == 15
    for _ in range(30): c.press(+1, 0); c.release(+1)
    assert c.kmh == Cruise.MAX
    c.kmh = 3; c.press(-1, 0); assert c.kmh == 0


def test_control_map_roundtrip(tmp_path):
    f = tmp_path / "c.json"
    ControlMap(steer_axis=2, steer_invert=True, ok_button=7, speed_up_button=5, speed_down_button=4).save(f)
    m = ControlMap.load(f)
    assert (m.steer_axis, m.steer_invert, m.ok_button, m.speed_up_button, m.speed_down_button) == (2, True, 7, 5, 4) and m.complete
    assert not ControlMap.load(tmp_path / "missing.json").complete


def test_operator_pad_vs_wheel_names():
    assert is_operator_pad("PS5 Controller") and is_operator_pad("DualSense Wireless Controller") and is_operator_pad("Xbox 360 Controller")
    assert not is_operator_pad("一号3tor") and not is_operator_pad("USB Steering Wheel") and not is_operator_pad("")


def test_ps5_button_layouts():
    assert pad_button_name(0, 16) == "cross" and pad_button_name(10, 16) == "r1" and pad_button_name(6, 16) == "options"
    assert pad_button_name(1, 14) == "cross" and pad_button_name(5, 14) == "r1" and pad_button_name(9, 14) == "options"


def test_wheel_mapping_screen(monkeypatch):
    from sim.simulator import Sim
    saved = []
    monkeypatch.setattr(ControlMap, "save", lambda self, path=None: saved.append(self))
    s = Sim("none", "fake:normal:60", autostart=False)
    class FakeWheel:
        def get_instance_id(self): return 9
        def get_numaxes(self): return 4
        def get_axis(self, i): return 0.0
    s.wheel, s.mapping = FakeWheel(), {"step": 0, "axes": {}}
    E = pygame.event.Event
    for v in (0.0, 0.7, 1.0, 0.3, -1.0, 0.0):              # this wheel reports LEFT as positive on axis 0
        s.handle(E(pygame.JOYAXISMOTION, instance_id=9, axis=0, value=v))
    s.handle(E(pygame.JOYAXISMOTION, instance_id=9, axis=2, value=0.1))
    for b in (11, 6, 6, 5, 5, 4):                            # 6 and 5 twice: a bouncing paddle must not map twice
        if s.mapping: s.mapping["t"] = 0                     # (skip the 0.6 s debounce in the test)
        s.handle(E(pygame.JOYBUTTONDOWN, instance_id=9, button=b))
    m = saved[-1]
    assert (m.steer_axis, m.steer_invert, m.ok_button, m.speed_up_button, m.speed_down_button) == (0, True, 6, 5, 4)
    assert s.mapping is None
    s.handle(E(pygame.JOYBUTTONDOWN, instance_id=9, button=5)); assert s.cruise.kmh == 5      # speed + works
    s.handle(E(pygame.JOYBUTTONDOWN, instance_id=9, button=6)); assert s.e.ok_pending          # OK works
    s.close()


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
            while not stop.is_set(): vb.step(); time.sleep(0.002)
        except OSError:
            pass
    threading.Thread(target=serve, daemon=True).start()
    yield f"socket://127.0.0.1:{port}"
    stop.set(); srv.close()


def test_simulator_drives_the_virtual_car_and_handles_an_emergency(virtual_boards):
    from sim.simulator import Sim
    s = Sim(virtual_boards, "fake:normal:600", autostart=False)
    s.e.prewarm(15); s.start(); s.cruise.kmh = 40
    E = pygame.event.Event
    from cryptography.hazmat.primitives.asymmetric import ec as _ec
    from tools.v2x_live import V2XUplink
    frames, calls = [], []                                # step 7: what goes to the radio gateway and to the eCall client
    gw = type("Gw", (), {"send": lambda self, f: frames.append(f) or True, "close": lambda self: None})()
    ecl = type("Ec", (), {"send": lambda self, p: calls.append(json.loads(p)), "close": lambda self: None})()
    s.v2x = V2XUplink(gw, ecl, priv=_ec.generate_private_key(_ec.SECP256R1()), log=s.log)

    def run(sec, until=lambda: False):
        t = time.monotonic()
        while time.monotonic() - t < sec:
            for ev in pygame.event.get(): s.handle(ev)
            s.hands.touch(time.monotonic())                   # the driver keeps the hands on the wheel
            s.frame(s.clock.tick(30) / 1000)
            if until(): return True
        return False
    try:
        assert run(8, lambda: s.v_kmh >= 39), "the (virtual) car follows the cruise speed"
        pygame.event.post(E(pygame.KEYDOWN, key=pygame.K_1, unicode="1", mod=0, scancode=0))        # operator: seizure
        assert run(12, lambda: s.e.phase == P.MrmPhase.WARN), "seizure -> Are you OK?"
        pygame.event.post(E(pygame.KEYDOWN, key=pygame.K_SPACE, unicode=" ", mod=0, scancode=0))    # driver: OK
        assert run(2, lambda: s.e.phase == P.MrmPhase.NONE), "OK cancels"
        assert not s.e.inj.active, "OK ends the injected seizure"
        assert not run(25, lambda: s.e.phase != P.MrmPhase.NONE), "after OK the alert must not come back by itself"
        assert s.e.a.state_name in ("NORMAL", "CHECKING")
        pygame.event.post(E(pygame.KEYDOWN, key=pygame.K_3, unicode="3", mod=0, scancode=0))        # operator: VF
        assert not [f for f in frames if f[0] == 1], "no hazard warning by radio for a question to the driver (WARN)"
        assert run(25, lambda: s.e.phase == P.MrmPhase.HAZARD), "VF -> driver unresponsive -> hazards"
        s.x = 1.75                    # this test's 'driver' never steers: put the car back in the right lane when the car takes over
        assert run(12, lambda: s.e.phase == P.MrmPhase.ECALL), "safe stop -> emergency call"
        assert s.v_kmh == 0 and s.cruise.kmh == 0 and s.lane_assist
        from sim.simulator import SHOULDER_C
        assert abs(s.x - SHOULDER_C) < 0.5, f"the car pulled over and stopped on the hard shoulder (x = {s.x:.2f} m)"
        run(0.5)
        assert len([f for f in frames if f[0] == 1 and f[13] == 1]) >= 5, "signed hazard warnings broadcast during the safe stop"
        assert len(calls) == 1 and calls[0]["mrm_phase"] == "ECALL" and calls[0]["driver_state"] == s.e.a.state_name, calls
    finally:
        s.close()


def test_wheel_and_pad_are_polled_not_evented(monkeypatch):
    """pygame's joystick EVENTS can crash on Windows: the simulator reads the device state itself every frame."""
    from sim.simulator import Sim
    monkeypatch.setattr(ControlMap, "save", lambda self, path=None: None)
    s = Sim("none", "fake:normal:60", autostart=False)
    class Dev:
        def __init__(self, iid, nb, name): self.iid, self.b, self.h, self.a, self.name = iid, [0] * nb, [(0, 0)], [0.0] * 4, name
        def get_instance_id(self): return self.iid
        def get_numbuttons(self): return len(self.b)
        def get_button(self, i): return self.b[i]
        def get_numhats(self): return 1
        def get_hat(self, i): return self.h[i]
        def get_numaxes(self): return 4
        def get_axis(self, i): return self.a[i]
    s._last_scan = time.monotonic() + 99
    s.wheel, s.pad, s.mapping, s._prev = Dev(1, 12, "wheel"), Dev(2, 16, "DualSense"), {"step": 0, "axes": {}}, {}
    s.poll_devices()
    for v in (-0.6, -1.0, 0.5, 1.0, 0.0):                                   # mapping: turn left, right, centre
        s.wheel.a[0] = v; s.poll_devices()
    for b in (0, 3, 6, 7):                                                    # any button, OK, speed +, speed -
        if s.mapping: s.mapping["t"] = 0
        s.wheel.b[b] = 1; s.poll_devices(); s.wheel.b[b] = 0; s.poll_devices()
    assert s.mapping is None and (s.map.steer_axis, s.map.ok_button, s.map.speed_up_button, s.map.speed_down_button) == (0, 3, 6, 7)
    s.wheel.b[6] = 1; s.poll_devices(); s.wheel.b[6] = 0; s.poll_devices()
    assert s.cruise.kmh == 5
    s.wheel.h[0] = (0, 1); s.poll_devices(); s.wheel.h[0] = (0, 0); s.poll_devices()
    assert s.cruise.kmh == 10                                                 # hat up = speed +
    s.pad.b[0] = 1; s.poll_devices(); s.pad.b[0] = 0; s.poll_devices()       # Cross -> inject seizure
    assert s.e.inj.active and s.e.inj.kind == "seizure"
    s.wheel.b[3] = 1; s.poll_devices()
    assert s.e.ok_pending                                                     # OK
    s.close()


def test_winmm_reader_logic_with_a_fake_winmm():
    """sim/winjoy.py (Windows joystick API, like joy.cpl) checked with a fake winmm: axis scaling, buttons, POV hat."""
    import ctypes
    from sim import winjoy as WJ
    assert WJ.pov_to_hat(0xFFFF) == (0, 0) and WJ.pov_to_hat(0) == (0, 1) and WJ.pov_to_hat(18000) == (0, -1)
    assert WJ.pov_to_hat(9000) == (1, 0) and WJ.pov_to_hat(27000) == (-1, 0) and WJ.pov_to_hat(4500) == (1, 1)
    caps = WJ.JOYCAPSW(); caps.wMid, caps.wPid = 0x2563, 0x0523
    caps.wXmin, caps.wXmax, caps.wYmin, caps.wYmax = 0, 65535, 0, 65535
    caps.wNumAxes, caps.wNumButtons, caps.wCaps = 4, 12, WJ.JOYCAPS_HASPOV
    state = {"x": 0, "buttons": 0b1000, "pov": 9000}
    class FakeWinmm:
        def joyGetPosEx(self, jid, ref):
            info = ref._obj; info.dwXpos, info.dwYpos, info.dwButtons, info.dwPOV = state["x"], 32767, state["buttons"], state["pov"]
            return 0
    js = WJ.WinJoystick(0, caps, FakeWinmm())
    assert js.get_numaxes() == 4 and js.get_numbuttons() == 12 and js.get_numhats() == 1 and "2563:0523" in js.get_name()
    assert js.get_axis(0) == -1.0 and abs(js.get_axis(1)) < 0.001
    assert js.get_button(3) == 1 and js.get_button(2) == 0 and js.get_hat(0) == (1, 0)
    state["x"] = 65535; js.update(); assert js.get_axis(0) == 1.0


def test_mapping_ignores_a_bouncing_paddle(monkeypatch):
    """Her first mapping saved speed + and speed - on the same button (7/7): one paddle press registered twice."""
    from sim.simulator import Sim
    monkeypatch.setattr(ControlMap, "save", lambda self, path=None: None)
    s = Sim("none", "fake:normal:60", autostart=False)
    class FakeWheel:
        def get_instance_id(self): return 9
    s.wheel, s.mapping = FakeWheel(), {"step": 1, "axes": {}}
    E = pygame.event.Event
    press = lambda b: s.handle(E(pygame.JOYBUTTONDOWN, instance_id=9, button=b))
    press(1); assert s.map.ok_button == 1 and s.mapping["step"] == 2
    press(7); assert s.mapping["step"] == 2                                  # bounce right after: ignored
    s.mapping["t"] = 0; press(7); assert s.map.speed_up_button == 7
    s.mapping["t"] = 0; press(7); assert s.mapping["step"] == 3 and "already used" in s.mapping["msg"]
    s.mapping["t"] = 0; press(6); assert s.mapping is None and s.map.speed_down_button == 6
    s.close()


def test_watchdog_reports_a_stalled_sender():
    from sim.simulator import Sim
    s = Sim("none", "fake:normal:60", autostart=False)
    s.started, s.e.cycle_t = True, time.monotonic() - 3
    s.watchdog(time.monotonic()); assert s.stalled and "stalled" in s.events[-1][1]
    s.e.cycle_t = time.monotonic(); s.watchdog(time.monotonic()); assert not s.stalled and "running again" in s.events[-1][1]
    s.close()


def test_ps5_gamepad_can_be_the_driver():
    """No working wheel: the PS5 gamepad drives (left stick, R2/L2, Cross = OK); its other buttons stay operator buttons."""
    from sim.simulator import Sim
    s = Sim("none", "fake:normal:60", autostart=False)
    class Pad:                                                   # DualSense as Windows/winmm sees it: 14 buttons + hat
        def __init__(self): self.b, self.h, self.a = [0] * 14, [(0, 0)], [0.0] * 6
        def get_name(self): return "DualSense / Sony gamepad"
        def get_instance_id(self): return 5
        def get_numbuttons(self): return 14
        def get_button(self, i): return self.b[i]
        def get_numhats(self): return 1
        def get_hat(self, i): return self.h[i]
        def get_numaxes(self): return 6
        def get_axis(self, i): return self.a[i]
    s.pad, s.wheel, s._prev, s._last_scan = Pad(), None, {}, time.monotonic() + 99
    s.driver_pad = True
    def tap(b): s.pad.b[b] = 1; s.poll_devices(); s.pad.b[b] = 0; s.poll_devices()
    s.poll_devices()
    tap(7); tap(7); assert s.cruise.kmh == 10                   # R2 x2
    tap(6); assert s.cruise.kmh == 5                            # L2
    s.pad.h[0] = (0, 1); s.poll_devices(); s.pad.h[0] = (0, 0); s.poll_devices(); assert s.cruise.kmh == 10   # D-pad up
    tap(1); assert s.e.ok_pending                               # Cross = OK
    tap(2); assert s.e.inj.active and s.e.inj.kind == "pause"   # Circle = operator: cardiac pause
    s.pad.a[0] = -0.8; s.step(0.033); assert s.steer < -0.7     # left stick steers
    s.pad.a[0] = 0.03; s.step(0.033); assert abs(s.steer) < 0.05  # dead zone
    s.close()


def test_voice_messages_follow_the_car_rules():
    from sim.simulator import voice_for, VOICE_DIR
    M = P.MrmPhase
    assert voice_for(M.NONE, M.WARN) == 1 and voice_for(M.WARN, M.HAZARD) == 2 and voice_for(M.NONE, M.HAZARD) == 2
    assert voice_for(M.STOPPED, M.ECALL) == 3 and voice_for(M.WARN, M.NONE) == 4 and voice_for(M.ECALL, M.NONE) == 6
    assert voice_for(M.HAZARD, M.DECEL) == 0 and voice_for(M.DECEL, M.STOPPED) == 0
    assert all((VOICE_DIR / f"{n:04d}.mp3").exists() for n in range(1, 8))
