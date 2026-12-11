#!/usr/bin/env python3
"""Step 6 - driving simulator + driver HMI (the screen the jury sees). It replaces bench.py / ecu_live.py:
it IS the laptop node (time master, medical ECU, DRIVE_CMD), so close those before starting it.

  python sim/simulator.py --port COM7                        real boards, fake belt (normal driving)
  python sim/simulator.py --port COM7 --belt ble             real boards + the real belt
  python sim/simulator.py --port socket://localhost:5555     virtual boards (python tools/virtual_frdm.py)
  python sim/simulator.py --port none                        screen only, no boards

DRIVER (steering wheel):  turn = steer | OK button = answer "Are you OK?" | speed + / - = cruise speed
                          (hat up/down also works). Hands on the wheel are measured from the steering itself:
                          no movement for 5 s = hands off, violent left-right jerks = erratic.
                          F2 = map the wheel buttons (first time).  Keyboard: arrows, SPACE = OK, H = hands off.
OPERATOR (PS5 gamepad or keyboard):  F1 shows the list.  Cross/1 seizure, Circle/2 cardiac pause, Triangle/3 VF,
                          Square/0 stop event, L1/4 sensor fault, D-pad/PgUp/PgDn choose attack, R1/A launch it,
                          Options/R service reset, Create/H hands off.      Esc = quit.
"""
import argparse, math, os, sys, time, threading, pathlib
from collections import deque
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
os.environ.setdefault("SDL_JOYSTICK_ALLOW_BACKGROUND_EVENTS", "1")   # keep reading the wheel when another window is in front
# How the wheel / gamepad are read. Windows default: winmm (sim/winjoy.py, the interface joy.cpl uses), because on some
# PCs pygame/SDL lists the wheel but never sees it move. The other modes use pygame/SDL with different Windows drivers.
JOY_MODES = {"default": {}, "winmm": {}, "sdl": {}, "norawinput": {"SDL_JOYSTICK_RAWINPUT": "0"}, "nohidapi": {"SDL_JOYSTICK_HIDAPI": "0"},
             "dinput": {"SDL_JOYSTICK_RAWINPUT": "0", "SDL_JOYSTICK_HIDAPI": "0", "SDL_XINPUT_ENABLED": "0"}}
JOY_MODE = "default"
for _a in sys.argv:                                                    # must be set before pygame starts SDL
    if _a.startswith("--joy-mode="):
        JOY_MODE = _a.split("=", 1)[1]; os.environ.update(JOY_MODES.get(JOY_MODE, {}))
import pygame
from common import protocol as P
from sim.controls import HandsDetector, Cruise, ControlMap, OPERATOR, CONFIG, is_operator_pad, pad_button_name
from tools.attacks import CATALOG

W, H, HORIZON, FPS = 1280, 720, 300, 30
BX = 615                                       # centre of the banners (between the left chips and the right panel)
LANE_W = 3.5                                   # m; two-lane road, we drive in the right lane
LANE_C = LANE_W / 2
SHOULDER_W = 3.0                               # m; hard shoulder on the right of the road (emergency stopping lane)
SHOULDER_C = LANE_W + SHOULDER_W / 2           # where the car stops during a safe stop
PULL_OVER_MS = 1.0                             # max sideways speed while pulling over (m/s), gentle and predictable
STEER_GAIN = 0.15                              # lateral speed = v * (STEER_GAIN * steer - CURVE_DRIFT * curvature)
CURVE_DRIFT = 12.0
PHASE_COL = {"NONE": (60, 170, 90), "WARN": (240, 190, 40), "HAZARD": (245, 130, 30), "DECEL": (235, 90, 30),
             "STOPPED": (210, 40, 40), "ECALL": (200, 30, 60)}
STATE_COL = {"NORMAL": (80, 200, 110), "CHECKING": (240, 200, 60), "ALERT": (240, 90, 40), "UNRESPONSIVE": (230, 40, 40),
             "UNKNOWN": (150, 150, 170), "STOPPED": (230, 40, 40)}
REASON_TXT = {"MEDICAL_ALERT": "medical alert", "UNRESPONSIVE": "driver unresponsive", "NO_SIGNS_OF_LIFE": "no signs of life",
              "ECU_LOST": "health monitor lost", "MANUAL": "manual test", "NONE": ""}


MEDICAL_KINDS = ("seizure", "pause", "vt", "vf")   # injected events that the driver's OK ends (not sensor faults)
PAD_DRIVER = {"cross": 0, "r2": +1, "l2": -1, "up": +1, "down": -1}   # gamepad buttons used by the DRIVER (cross = OK)
VOICE_DIR = pathlib.Path(__file__).resolve().parent / "voice"


def voice_for(prev, new):
    """Which voice message a change of MRM phase triggers (same rules as the car firmware, rq_hmi.c)."""
    if new == P.MrmPhase.WARN: return 1                                 # "Are you OK? Please press the OK button."
    if new == P.MrmPhase.HAZARD: return 2                               # "Medical emergency ... stopping safely."
    if new == P.MrmPhase.ECALL: return 3                                # "... Emergency call sent ..."
    if new == P.MrmPhase.NONE and prev == P.MrmPhase.WARN: return 4     # "Thank you. Monitoring continues."
    if new == P.MrmPhase.NONE and prev >= P.MrmPhase.STOPPED: return 6  # "System reset. Ready to drive."
    return 0


JOY_EVENTS = {pygame.JOYAXISMOTION, pygame.JOYBALLMOTION, pygame.JOYHATMOTION, pygame.JOYBUTTONDOWN, pygame.JOYBUTTONUP,
              pygame.JOYDEVICEADDED, pygame.JOYDEVICEREMOVED}


def curvature(s):
    """Road curvature (1/m) at distance s (m): gentle bends, so the driver keeps correcting the wheel."""
    return 0.0045 * math.sin(s / 210.0) + 0.0025 * math.sin(s / 77.0 + 1.3)


class Sim:
    def __init__(self, port, belt_spec, subject=0, model=None, autostart=True, driver="auto", voice=True, v2x=None, ecall=None,
                 window=(1024, 576)):
        from tools.ecu_live import EcuLive, make_belt
        from ecu.pipeline import DEFAULT_MODEL
        self.e = EcuLive(port, make_belt(belt_spec, subject), speed=0.0, drive=True, model=model or DEFAULT_MODEL, quiet=False)
        from sim.belt_plots import BeltScope
        self.scope = BeltScope()                      # live belt plots (what the AI receives, injected events included)
        _apply = self.e.inj.apply
        def _apply_and_plot(s, _apply=_apply):
            out = _apply(s); self.scope.push(out); return out
        self.e.inj.apply = _apply_and_plot
        self.boards = port != "none"
        self.events = deque(maxlen=7)
        self.e.log = self.log                                  # capture the bench / ECU messages for the screen
        self.e.show_stats = False
        self.port, self.belt_spec = port, belt_spec
        self.hands, self.cruise, self.map = HandsDetector(), Cruise(0.0), ControlMap.load()
        self.steer, self.kb_steer, self.x, self.s, self.v_local = 0.0, 0.0, LANE_C, 0.0, 0.0
        self.attack_i, self.show_help, self.mapping = 0, False, None
        self.wheel = self.pad = None
        self.driver_mode, self.driver_pad, self.voice_on = driver, False, voice
        self.t0 = time.monotonic()
        self.last_phase, self.beep_t, self.started = 0, 0.0, False
        self.show_plots = False                       # key F3: live belt plots in the right panel (off by default)
        from tools.v2x_live import make_uplink                # step 7: signed hazard warning (radio) + eCall (MQTT/TLS)
        self.v2x = make_uplink(v2x, ecall, log=self.log)
        if autostart: self.start()          # talk to the boards (time sync!) BEFORE the slow window/controller start-up
        steps, t = [], time.monotonic()
        def lap(what):
            nonlocal t
            steps.append(f"{what} {time.monotonic() - t:.1f} s"); t = time.monotonic()
        self.winmm = sys.platform == "win32" and JOY_MODE in ("default", "winmm")
        if self.winmm:                     # no SDL joystick subsystem at all: no joystick events, no pygame joystick bug
            pygame.display.init(); pygame.font.init()
        else:
            pygame.init()
        lap("pygame")
        # The wheel and the gamepad are READ directly every frame (poll_devices); their queue events are ignored.
        # (Do NOT block joystick events: SDL then stops updating the joystick state.)
        # Everything is drawn on a fixed 1280x720 canvas, then scaled into a smaller, resizable window (default 1024x576,
        # top-left of the screen) so the emergency-centre window fits next to it. Drag the window corner to resize.
        os.environ.setdefault("SDL_VIDEO_WINDOW_POS", "0,30")
        self.win_size = tuple(window) if window else (W, H)
        self.window = pygame.display.set_mode(self.win_size, pygame.RESIZABLE)
        self.screen = pygame.Surface((W, H))
        pygame.display.set_caption("ResQBelt - driver HMI"); lap("window")
        self.f = {n: pygame.font.SysFont("arial", s, bold=b) for n, s, b in
                  (("xl", 64, True), ("l", 40, True), ("ml", 32, True), ("m", 24, True), ("s", 18, False), ("xs", 15, False))}
        lap("fonts")
        self.clock = pygame.time.Clock()
        self._sound(); lap("sound")
        self._joysticks(); lap("controllers")
        if time.monotonic() - self.t0 > 3: self.log("slow start-up: " + ", ".join(steps))
        if self.wheel is not None and not self.driver_pad and not self.map.complete:
            self.mapping = {"step": 0, "axes": {}}
            self.log("first time with this wheel: mapping screen (F2 to redo it later)")

    # ---------------- setup ----------------
    def _sound(self):
        """Beep + the 7 voice messages (sim/voice/000N.mp3, same numbers as the car's HMI_SND_*). The voice plays on the
        laptop: the MP3 module on FRDM #2 drew too much current from the board's USB 5 V (USB link stalls)."""
        self.beep, self.voices, self.voice_ch = None, {}, None
        try:
            pygame.mixer.init(44100, -16, 2)
            import numpy as np
            t = np.arange(int(44100 * 0.18)) / 44100
            wave = (0.30 * 32767 * np.sin(2 * math.pi * 880 * t) * np.minimum(1, (0.18 - t) * 40)).astype(np.int16)
            self.beep = pygame.mixer.Sound(buffer=np.repeat(wave, 2).tobytes())       # stereo
            pygame.mixer.set_reserved(1)
            self.voice_ch = pygame.mixer.Channel(0)
        except Exception:
            return                                             # no audio device: silent
        if not self.voice_on: return
        for n in range(1, 8):
            f = VOICE_DIR / f"{n:04d}.mp3"
            try:
                if f.exists(): self.voices[n] = pygame.mixer.Sound(str(f))
            except Exception as ex:
                self.log(f"voice {f.name} not playable: {ex}")
        if self.voices: self.log(f"voice: {len(self.voices)} messages loaded (sim/voice), played on the laptop")

    def say(self, n):
        if self.voice_ch is not None and n in self.voices:
            self.voice_ch.play(self.voices[n])                 # a new message replaces the one playing

    def _joysticks(self):
        # pygame forgets a device when an old Joystick object for it is garbage-collected -> the next event for it crashes
        # with KeyError: 0. So every Joystick object is kept alive for the whole run (self._js_keep).
        self.wheel = self.pad = None
        self._prev = {}
        self._js_keep = getattr(self, "_js_keep", [])
        if getattr(self, "winmm", False):
            from sim.winjoy import list_joysticks, SONY_VID
            devs = list_joysticks()
        else:
            devs = []
            for i in range(pygame.joystick.get_count()):
                js = pygame.joystick.Joystick(i); js.init(); self._js_keep.append(js); devs.append(js)
        self._n_dev = len(devs)
        found = []
        for js in devs:
            name = js.get_name()
            if self.pad is None and (is_operator_pad(name) or getattr(js, "vid", None) == 0x054C):
                self.pad = js; found.append(f"operator gamepad: {name} ({js.get_numbuttons()} buttons)")
            elif self.wheel is None:
                self.wheel = js
                found.append(f"steering wheel: {name or '?'} ({js.get_numaxes()} axes, {js.get_numbuttons()} buttons)")
        forced = getattr(self, "driver_mode", "auto")
        self.driver_pad = self.pad is not None and (forced == "pad" or (forced == "auto" and self.wheel is None))
        if self.driver_pad:
            if forced == "pad": self.wheel = None
            found.append("DRIVER = PS5 gamepad: left stick steer, R2 / L2 (or D-pad) speed +/-, Cross = OK; "
                         "operator: Circle/Triangle/Square/L1/R1/Options or the keyboard (1 = seizure)")
        if found != getattr(self, "_found", None):           # SDL sends one "device added" per device at start: log once
            self._found = found
            for f in found or ["no wheel / gamepad found: keyboard only (plug them in any time)"]: self.log(f)

    def _count(self):
        if getattr(self, "winmm", False):
            from sim.winjoy import list_joysticks
            return len(list_joysticks())
        return pygame.joystick.get_count()

    def poll_devices(self):
        """Read the wheel + gamepad state and turn changes into events for handle() (button press/release, hat, axes).
        Also notices when a device is plugged in or out (every 2 s)."""
        now = time.monotonic()
        if now - getattr(self, "_last_scan", 0) > 2.0:
            self._last_scan = now
            if self._count() != self._n_dev:
                self._joysticks()                                   # a device was plugged in or out
        out = []
        for dev in (self.wheel, self.pad):
            if dev is None: continue
            try:
                if hasattr(dev, "update") and not dev.update(): continue     # winmm: read the device now
                iid = dev.get_instance_id()
                buttons = [dev.get_button(i) for i in range(dev.get_numbuttons())]
                hats = [dev.get_hat(i) for i in range(dev.get_numhats())]
                axes = [dev.get_axis(i) for i in range(dev.get_numaxes())]
            except Exception:
                continue
            pb, ph, pa = self._prev.get(iid, (buttons, hats, axes))
            for i, (a, b) in enumerate(zip(pb, buttons)):
                if b and not a: out.append(pygame.event.Event(pygame.JOYBUTTONDOWN, instance_id=iid, button=i))
                if a and not b: out.append(pygame.event.Event(pygame.JOYBUTTONUP, instance_id=iid, button=i))
            for i, (a, b) in enumerate(zip(ph, hats)):
                if a != b: out.append(pygame.event.Event(pygame.JOYHATMOTION, instance_id=iid, hat=i, value=b))
            if self.mapping is not None:
                for i, (a, b) in enumerate(zip(pa, axes)):
                    if abs(a - b) > 0.02: out.append(pygame.event.Event(pygame.JOYAXISMOTION, instance_id=iid, axis=i, value=b))
            self._prev[iid] = (buttons, hats, axes)
        for ev in out:
            self.handle(ev)

    def log(self, text):
        text = text.strip()
        if "VGW stats" in text: return                        # FRDM #2's 2-s statistics: parsed by bench.py, not shown
        text = text.split(" (truth")[0].replace("[FRDM#2] ", "FRDM #2: ")
        print(f"  [{time.monotonic() - self.t0:7.2f} s] {text}", flush=True)
        self.events.append((time.monotonic(), text))

    def start(self):
        if self.started: return
        self.started = True
        for name, f in [("sender", self.e.writer)] + ([("receiver", self.e.reader)] if self.boards else []):
            threading.Thread(target=f, name=name, daemon=True).start()
        self.log(f"ECU: {self.e.ecu.mode} | belt: {self.belt_spec} | boards: {self.port}")

    # ---------------- inputs ----------------
    def action(self, act):
        now = time.monotonic()
        if act.startswith("inject:"):
            kind = act.split(":")[1]
            if kind == "stop": self.e.inj.stop(); self.log("operator: injected event stopped")
            else:
                try: self.e.inj.start(kind); self.e.ecu.end_grace(); self.log(f"operator: inject {kind}")
                except ValueError as ex: self.log(str(ex))
        elif act == "attack:prev": self.attack_i = (self.attack_i - 1) % len(CATALOG)
        elif act == "attack:next": self.attack_i = (self.attack_i + 1) % len(CATALOG)
        elif act == "attack:launch": self.e.attack(list(CATALOG)[self.attack_i])
        elif act == "reset":
            self.e.request_service_reset(); self.cruise.kmh = 0
            self.log("operator: service reset (injected event stopped, driver monitor restarted at NORMAL)")
        elif act == "hands_off":
            self.hands.forced_off = not self.hands.forced_off
            self.log("driver: hands OFF the wheel" if self.hands.forced_off else "driver: hands back on the wheel")
        elif act == "ok":
            self.e.ok_pending = True; self.hands.touch(now); self.log("driver: OK pressed")
            # The driver answered "I'm OK": in the demo this means the injected medical event is over (false alarm /
            # the driver recovered). Without this the injection kept running (a seizure lasts 40 s), so the ECU raised
            # the same alert again and escalated to UNRESPONSIVE after 20 s -> the car stopped by itself after OK.
            if self.e.inj.active and self.e.inj.kind in MEDICAL_KINDS and self.e.phase == P.MrmPhase.WARN:
                self.e.inj.stop(); self.log("driver answered OK: injected event ended")

    def handle(self, ev):
        now = time.monotonic()
        if ev.type == pygame.QUIT: return False
        if self.mapping is not None:
            return self.handle_mapping(ev)
        if ev.type == pygame.KEYDOWN:
            k = ev.key
            if k == pygame.K_ESCAPE: return False
            if k == pygame.K_F1: self.show_help = not self.show_help
            elif k == pygame.K_F3: self.show_plots = not self.show_plots   # live belt plots on/off
            elif k == pygame.K_F2 and self.wheel is not None: self.mapping = {"step": 0, "axes": {}}
            elif k == pygame.K_SPACE: self.action("ok")
            elif k == pygame.K_UP: self.cruise.press(+1, now); self.hands.touch(now)
            elif k == pygame.K_DOWN: self.cruise.press(-1, now); self.hands.touch(now)
            elif k == pygame.K_PAGEUP: self.action("attack:prev")
            elif k == pygame.K_PAGEDOWN: self.action("attack:next")
            else:
                for _, key, act, _ in OPERATOR:
                    if key and ev.unicode.lower() == key: self.action(act)
        elif ev.type == pygame.KEYUP:
            if ev.key == pygame.K_UP: self.cruise.release(+1)
            elif ev.key == pygame.K_DOWN: self.cruise.release(-1)
        elif ev.type == pygame.JOYBUTTONDOWN and self.wheel is not None and ev.instance_id == self.wheel.get_instance_id():
            b = ev.button
            if b == self.map.ok_button: self.action("ok")
            elif b == self.map.speed_up_button: self.cruise.press(+1, now)
            elif b == self.map.speed_down_button: self.cruise.press(-1, now)
            self.hands.touch(now)
        elif ev.type == pygame.JOYBUTTONUP and self.wheel is not None and ev.instance_id == self.wheel.get_instance_id():
            if ev.button == self.map.speed_up_button: self.cruise.release(+1)
            elif ev.button == self.map.speed_down_button: self.cruise.release(-1)
        elif ev.type == pygame.JOYHATMOTION and self.wheel is not None and ev.instance_id == self.wheel.get_instance_id():
            hy = ev.value[1]
            if hy: self.cruise.press(hy, now); self.hands.touch(now)
            else: self.cruise.release(+1); self.cruise.release(-1)
        elif ev.type == pygame.JOYBUTTONDOWN and self.pad is not None and ev.instance_id == self.pad.get_instance_id():
            name = pad_button_name(ev.button, self.pad.get_numbuttons())
            if self.driver_pad and name in PAD_DRIVER:                # gamepad = driver: OK + speed
                self.hands.touch(now)
                if name == "cross": self.action("ok")
                else: self.cruise.press(PAD_DRIVER[name], now)
            else:
                self.pad_action(name, ev.button)
        elif ev.type == pygame.JOYBUTTONUP and self.pad is not None and ev.instance_id == self.pad.get_instance_id():
            name = pad_button_name(ev.button, self.pad.get_numbuttons())
            if self.driver_pad and name in ("r2", "l2", "up", "down"): self.cruise.release(PAD_DRIVER[name])
        elif ev.type == pygame.JOYHATMOTION and self.pad is not None and ev.instance_id == self.pad.get_instance_id():
            hy = ev.value[1]
            if self.driver_pad:                                       # D-pad up/down = speed when the pad drives
                if hy: self.cruise.press(hy, now); self.hands.touch(now)
                else: self.cruise.release(+1); self.cruise.release(-1)
            elif hy: self.pad_action("up" if hy > 0 else "down", None)
        return True

    def pad_action(self, name, raw):
        for btn, _, act, _ in OPERATOR:
            if btn == name: self.action(act); return
        if raw is not None: self.log(f"gamepad button {raw} ({name or '?'}): no action")

    def handle_mapping(self, ev):
        m = self.mapping
        if ev.type == pygame.KEYDOWN and ev.key == pygame.K_ESCAPE:
            self.mapping = None; return True
        if self.wheel is None:
            self.mapping = None; return True
        if ev.type == pygame.JOYAXISMOTION and ev.instance_id == self.wheel.get_instance_id() and m["step"] == 0:
            lo, hi, first = m["axes"].get(ev.axis, (ev.value, ev.value, None))
            if first is None and abs(ev.value) > 0.5: first = ev.value       # sign of the first big move (should be LEFT)
            m["axes"][ev.axis] = (min(lo, ev.value), max(hi, ev.value), first)
        if ev.type == pygame.JOYBUTTONDOWN and ev.instance_id == self.wheel.get_instance_id():
            if time.monotonic() - m.get("t", 0) < 0.6: return True          # one press = one step (paddles bounce)
            used = {self.map.ok_button, self.map.speed_up_button} if m["step"] == 3 else {self.map.ok_button} if m["step"] == 2 else set()
            if m["step"] >= 2 and ev.button in used:
                m["msg"] = f"button {ev.button} is already used - press another one"; return True
            m["t"], m["msg"] = time.monotonic(), ""
            if m["step"] == 0:
                if not m["axes"]: return True
                axis, (lo, hi, first) = max(m["axes"].items(), key=lambda kv: kv[1][1] - kv[1][0])
                self.map.steer_axis, self.map.steer_invert = axis, bool(first is not None and first > 0)
            elif m["step"] == 1: self.map.ok_button = ev.button
            elif m["step"] == 2: self.map.speed_up_button = ev.button
            elif m["step"] == 3: self.map.speed_down_button = ev.button
            m["step"] += 1
            if m["step"] == 4:
                self.map.save(); self.mapping = None
                self.log(f"wheel mapped: steering axis {self.map.steer_axis}{' (inverted)' if self.map.steer_invert else ''}, "
                         f"OK = button {self.map.ok_button}, speed +/- = buttons {self.map.speed_up_button}/{self.map.speed_down_button} "
                         f"(saved in {CONFIG.name})")
        return True

    # ---------------- simulation ----------------
    def step(self, dt):
        now = time.monotonic()
        e = self.e
        keys = pygame.key.get_pressed()
        kb = (keys[pygame.K_RIGHT] - keys[pygame.K_LEFT])
        if kb: self.kb_steer = max(-1.0, min(1.0, self.kb_steer + kb * 1.6 * dt)); self.hands.touch(now)
        else: self.kb_steer *= max(0.0, 1 - 4 * dt)                 # keyboard steering re-centres by itself
        steer = self.kb_steer
        if self.driver_pad and self.pad is not None:                  # left stick X = steering (small dead zone)
            try:
                v = self.pad.get_axis(0); v = 0.0 if abs(v) < 0.06 else v
                if abs(v) > abs(steer): steer = v
            except Exception:
                pass
        if self.wheel is not None and self.mapping is None and self.wheel.get_numaxes() > (self.map.steer_axis or 0):
            w = self.wheel.get_axis(self.map.steer_axis or 0) * (-1 if self.map.steer_invert else 1)
            if abs(w) > abs(steer): steer = w
        hands = self.hands.update(steer, now)                         # from the steering itself (forced_off = 'H')
        e.ecu.hands = hands
        self.hands_now = hands

        self.watchdog(now)
        phase = P.MrmPhase(e.phase) if e.phase in P.MrmPhase._value2member_map_ else P.MrmPhase.NONE
        if phase != self.last_phase:
            if phase >= P.MrmPhase.STOPPED: self.cruise.kmh = 0.0           # after an emergency stop: drive off again by hand
            n = voice_for(self.last_phase, phase)
            if n: self.say(n)
            self.last_phase = phase
        if self.boards:                                                     # voice 7 "ready" / 5 "connection lost"
            up = all(time.time() - e.seen.get(x, 0) < 1.0 for x in ("SUP", "VGW"))
            if up and not getattr(self, "_ready_said", False): self._ready_said = True; self.say(7)
            fs = getattr(e, "failsafe_events", 0)
            if fs > getattr(self, "_fs_seen", 0):
                self._fs_seen = fs
                if phase < P.MrmPhase.HAZARD: self.say(5)
        e.speed_x10 = int(self.cruise.update(now) * 10)

        if self.boards and time.time() - e.seen.get("VGW", 0) < 1.0:
            v_kmh = e.car_speed                                              # the real (or virtual) car's speed
        else:                                                                # no boards: simple local car
            self.v_local += max(-6 * dt * 10, min(6 * dt * 10, self.cruise.kmh - self.v_local)); v_kmh = self.v_local
        self.v_kmh = v_kmh
        if self.v2x is not None:                                            # step 7: never blocks (background threads)
            a = e.a
            self.v2x.set_state(phase, v_kmh, a.state_name if a else None, a.class_name if a else None,
                               a.hr_bpm if a else None, a.resp_rpm if a else None)
            self.v2x.tick(now)
        v = v_kmh / 3.6
        c = curvature(self.s)
        lane_assist = phase >= P.MrmPhase.HAZARD
        if lane_assist:                     # safe stop: the car pulls over to the hard shoulder while it slows down, then stops there
            lat = max(-PULL_OVER_MS, min(PULL_OVER_MS, 0.8 * (SHOULDER_C - self.x)))       # wanted sideways speed (m/s)
            steer = max(-1, min(1, (CURVE_DRIFT * c + lat / max(v, 1.0)) / STEER_GAIN))
        self.steer, self.lane_assist = steer, lane_assist
        self.x = max(-5.0, min(LANE_W + SHOULDER_W + 0.5, self.x + v * (STEER_GAIN * steer - CURVE_DRIFT * c) * dt))
        self.s += v * dt
        talking = self.voice_ch is not None and self.voice_ch.get_busy()
        if talking: pass                                                    # no beep over the voice
        elif phase == P.MrmPhase.WARN and self.beep and now - self.beep_t > 0.5:
            self.beep.play(); self.beep_t = now
        elif phase in (P.MrmPhase.HAZARD, P.MrmPhase.DECEL) and self.beep and now - self.beep_t > 0.25:
            self.beep.play(); self.beep_t = now

    def watchdog(self, now):
        """The laptop sender (ECU + frames, 20 Hz) must never stop. If it does, say so on screen and print where it is stuck."""
        last = getattr(self.e, "cycle_t", None)
        stalled = self.started and last is not None and now - last > 1.5
        if stalled and not getattr(self, "_stall_logged", False):
            self._stall_logged = True
            import traceback
            for th in threading.enumerate():
                if th.name.startswith("sender"):
                    stack = "".join(traceback.format_stack(sys._current_frames().get(th.ident)))[-1500:]
                    print("\n=== laptop sender STALLED - send this to Claude ===\n" + stack + "===\n", flush=True)
            self.log(f"!!! laptop sender stalled for {now - last:.1f} s (see PowerShell)")
        if not stalled and getattr(self, "_stall_logged", False):
            self._stall_logged = False; self.log("laptop sender running again")
        self.stalled = stalled

    # ---------------- drawing ----------------
    def text(self, s, font, col, pos, anchor="topleft"):
        img = self.f[font].render(s, True, col)
        r = img.get_rect(**{anchor: pos}); self.screen.blit(img, r); return r

    def panel(self, rect, alpha=170):
        surf = pygame.Surface(rect[2:], pygame.SRCALPHA); surf.fill((15, 18, 28, alpha))
        self.screen.blit(surf, rect[:2]); pygame.draw.rect(self.screen, (70, 80, 100), rect, 1, border_radius=6)

    def draw_road(self):
        scr = self.screen
        for y in range(0, HORIZON, 4):                                      # sky gradient
            k = y / HORIZON
            pygame.draw.rect(scr, (int(70 + 80 * k), int(120 + 70 * k), int(190 + 40 * k)), (0, y, W, 4))
        pygame.draw.polygon(scr, (70, 110, 80), [(0, HORIZON), (180, HORIZON - 45), (420, HORIZON - 15), (640, HORIZON - 60),
                                                 (900, HORIZON - 20), (1120, HORIZON - 50), (W, HORIZON - 10), (W, HORIZON)])
        c0 = curvature(self.s)
        for y in range(HORIZON + 1, H, 2):
            dy = y - HORIZON
            ppm = dy * 0.32                                                 # pixels per metre at this row
            z = 420.0 / ppm                                                 # distance ahead (m)
            off = 0.5 * c0 * z * z * 0.18                                   # visual bend of the road ahead
            cx = W / 2 + (off - self.x) * ppm
            band = int((self.s + z) / 4.0) % 2
            scr.fill((52, 128, 60) if band else (60, 140, 68), (0, y, W, 2))
            hw, sw = LANE_W * ppm, SHOULDER_W * ppm
            scr.fill((90, 90, 96) if band else (96, 96, 102), (cx - hw, y, 2 * hw, 2))
            scr.fill((112, 108, 100) if band else (118, 114, 106), (cx + hw, y, sw, 2))      # hard shoulder (lighter asphalt)
            rb = max(2, 0.35 * ppm)
            col = (220, 40, 40) if band else (235, 235, 235)
            scr.fill(col, (cx - hw - rb, y, rb, 2)); scr.fill(col, (cx + hw + sw, y, rb, 2))
            lw = max(1, 0.12 * ppm)
            scr.fill((240, 240, 240), (cx + hw - lw / 2, y, lw, 2))                              # solid edge line of the lane
            if (self.s + z) % 12.0 < 6.0:
                scr.fill((240, 240, 240), (cx - lw / 2, y, lw, 2))

    def draw_car(self):
        scr, by = self.screen, 612
        cx = W // 2 + int(self.steer * 6)                                   # camera follows the car
        pygame.draw.ellipse(scr, (30, 30, 30), (cx - 115, by - 18, 230, 30))
        pygame.draw.rect(scr, (180, 25, 35), (cx - 105, by - 95, 210, 80), border_radius=14)
        pygame.draw.rect(scr, (40, 55, 75), (cx - 78, by - 135, 156, 48), border_radius=10)
        pygame.draw.rect(scr, (150, 20, 30), (cx - 90, by - 140, 180, 12), border_radius=6)
        blink = (time.monotonic() * 1.5) % 1 < 0.5
        on = self.e.hazard and blink
        for sx in (-1, 1):
            pygame.draw.rect(scr, (255, 170, 30) if on else (120, 70, 20), (cx + sx * 80 - 18, by - 80, 36, 18), border_radius=4)
            braking = self.last_phase >= P.MrmPhase.DECEL
            pygame.draw.rect(scr, (255, 40, 40) if braking else (110, 20, 20), (cx + sx * 80 - 18, by - 58, 36, 12), border_radius=3)
        pygame.draw.rect(scr, (230, 230, 230), (cx - 35, by - 50, 70, 18), border_radius=3)
        self.text("RESQBELT", "xs", (30, 30, 30), (cx, by - 41), "center")

    def draw_hud(self):
        e, scr = self.e, self.screen
        phase = P.MrmPhase(self.last_phase).name
        alive = {n: time.time() - e.seen.get(n, 0) < 0.6 for n in ("SUP", "VGW")}
        # top bar
        self.panel((0, 0, W, 40), 200)
        self.text("ResQBelt  driver HMI", "m", (230, 230, 240), (12, 7))
        x = 330
        for n, lab in (("SUP", "FRDM #1 supervisor"), ("VGW", "FRDM #2 car")):
            ok = alive[n] if self.boards else False
            pygame.draw.circle(scr, (60, 210, 90) if ok else (200, 60, 60), (x, 20), 7)
            x = self.text(lab, "s", (220, 220, 230), (x + 12, 10)).right + 22
        self.text(f"belt: {self.belt_spec}", "s", (200, 200, 210), (x, 10))
        self.text("F1 operator keys   F2 map wheel   F3 belt plots   Esc quit", "xs", (170, 170, 185), (W - 12, 12), "topright")
        # speedometer
        self.panel((20, 520, 250, 185))
        self.text(f"{self.v_kmh:3.0f}", "xl", (240, 240, 245), (130, 590), "center")
        self.text("km/h", "s", (180, 180, 190), (130, 632), "center")
        self.text(f"SET {self.cruise.kmh:3.0f}", "m", (120, 200, 255), (145, 668), "center")
        lim = e.mrm_limit
        if self.last_phase >= P.MrmPhase.DECEL and lim != 0xFFFF:
            self.text(f"max {lim / 10:.0f}", "s", (255, 140, 60), (232, 600), "center")
        hcol = {P.HandsOn.ON: (80, 200, 110), P.HandsOn.OFF: (230, 70, 60), P.HandsOn.ERRATIC: (240, 170, 40)}[self.hands_now]
        self.text(f"hands: {P.HandsOn(self.hands_now).name}", "s", hcol, (35, 530))
        if self.lane_assist:
            on_sh = abs(self.x - SHOULDER_C) < 0.4
            self.text("ON SHOULDER" if on_sh else "PULLING OVER", "s", (120, 200, 255), (150, 530))
        rpm = getattr(e, "wheel_rpm", None)                     # measured on the real car by the LM393 sensor (step 6b)
        if rpm is not None and self.boards:
            self.text("wheel: no sensor" if rpm == 0xFFFF else f"wheel {rpm} rpm", "xs", (170, 170, 185), (35, 688))
        # MRM chip
        pc = PHASE_COL.get(phase, (120, 120, 120))
        pygame.draw.rect(scr, pc, (20, 52, 250, 46), border_radius=8)
        self.text("DRIVING" if phase == "NONE" else phase, "m", (15, 15, 20), (145, 75), "center")
        why = REASON_TXT.get(P.MrmReason(e.mrm_reason).name if e.mrm_reason in P.MrmReason._value2member_map_ else "", "")
        if phase != "NONE" and why: self.text(why, "s", (240, 240, 240), (145, 108), "center")
        if self.show_plots:                           # F3 toggles: live belt plots instead of the text panel
            self.draw_plot_panel(e); return
        # driver monitor + security panel
        self.panel((W - 330, 52, 312, 420))
        y = 62
        self.text("DRIVER MONITOR (belt + AI)", "s", (170, 190, 220), (W - 318, y)); y += 28
        a = e.a
        if a is not None:
            self.text(a.state_name, "l" if len(a.state_name) <= 9 else "ml", STATE_COL.get(a.state_name, (200, 200, 200)), (W - 318, y)); y += 48
            self.text(f"{a.class_name.lower()}  {a.confidence}%", "s", (220, 220, 230), (W - 318, y)); y += 26
            self.text(f"heart {a.hr_bpm or '--'} bpm   breathing {a.resp_rpm or '--'} /min", "s", (220, 220, 230), (W - 318, y)); y += 26
            self.text("sensors OK" if a.sensor_ok else "SENSOR FAULT", "s", (120, 210, 130) if a.sensor_ok else (240, 120, 60), (W - 318, y)); y += 26
            if e.inj.active: self.text(f"SIMULATED: {e.inj.status}", "s", (255, 160, 90), (W - 318, y))
        else:
            self.text("starting...", "m", (200, 200, 200), (W - 318, y))
        y = 290
        pygame.draw.line(scr, (70, 80, 100), (W - 318, y - 8), (W - 30, y - 8))
        self.text("CYBERSECURITY", "s", (170, 190, 220), (W - 318, y)); y += 26
        n_ids = sum(e.ids_by_reason.values())
        recent = e.last_ids and time.monotonic() - e.last_ids[0] < 3
        self.text(f"IDS alerts: {n_ids}", "m", (255, 90, 80) if recent else (220, 220, 230), (W - 318, y)); y += 32
        if e.last_ids:
            self.text(f"last: {e.last_ids[1]} on 0x{e.last_ids[2]:03X}", "s", (255, 120, 100) if recent else (190, 190, 200), (W - 318, y))
        y += 26
        if hasattr(e.belt, "rejected"): self.text(f"belt packets rejected: {e.belt.rejected}", "s", (200, 200, 210), (W - 318, y))
        y += 30
        name = list(CATALOG)[self.attack_i]
        self.text(f"attack: {name}", "s", (255, 200, 120), (W - 318, y)); y += 22
        self.text(CATALOG[name][0][:42], "xs", (190, 190, 200), (W - 318, y)); y += 18
        self.text("R1 / A to launch", "xs", (150, 150, 165), (W - 318, y))

    def draw_plot_panel(self, e):
        """Optional (key F3): the AI's verdict on one line + live belt plots (what the AI receives)."""
        self.panel((W - 330, 52, 312, 470))
        a = e.a
        if a is not None:
            col = STATE_COL.get(a.state_name, (200, 200, 200))
            self.text(a.state_name, "m", col, (W - 318, 60))
            self.text(f"HR {a.hr_bpm or '--'}  breathing {a.resp_rpm or '--'}", "s", (220, 220, 230), (W - 30, 64), "topright")
            sub = ("sensors OK" if a.sensor_ok else "SENSOR FAULT") + (f"  |  {a.class_name.lower()} {a.confidence}%" if a.class_name != "NONE" else "")
            self.text(sub, "xs", (120, 210, 130) if a.sensor_ok else (240, 120, 60), (W - 318, 92))
        else:
            self.text("AI starting...", "m", (200, 200, 200), (W - 318, 60))
        from sim import belt_plots
        belt_plots.draw(self, self.scope, (W - 318, 116, 288, 398))

    def draw_overlays(self):
        e, scr, now = self.e, self.screen, time.monotonic()
        phase = self.last_phase
        if phase == P.MrmPhase.WARN:
            ov = pygame.Surface((W, H), pygame.SRCALPHA); ov.fill((40, 30, 0, 120)); scr.blit(ov, (0, 0))
            box = pygame.Rect(W // 2 - 330, 150, 660, 230)
            pygame.draw.rect(scr, (250, 200, 40), box, border_radius=16); pygame.draw.rect(scr, (30, 30, 30), box, 4, border_radius=16)
            self.text("ARE YOU OK?", "xl", (20, 20, 20), (W // 2, 210), "center")
            okb = f"button {self.map.ok_button}" if self.map.ok_button is not None else "the OK button"
            self.text(f"Press OK on the wheel ({okb}) or SPACE", "m", (30, 30, 30), (W // 2, 268), "center")
            left = max(0.0, P.ALERT_MS / 1000 - (now - e.phase_t))
            pygame.draw.rect(scr, (60, 50, 20), (W // 2 - 280, 305, 560, 26), border_radius=8)
            pygame.draw.rect(scr, (200, 40, 30), (W // 2 - 280, 305, int(560 * left / (P.ALERT_MS / 1000)), 26), border_radius=8)
            self.text(f"safe stop in {left:.1f} s", "s", (30, 30, 30), (W // 2, 352), "center")
        elif phase in (P.MrmPhase.HAZARD, P.MrmPhase.DECEL):
            self.panel((BX - 322, 60, 644, 70), 210)
            self.text("MEDICAL EMERGENCY - SAFE STOP IN PROGRESS", "m", (255, 150, 60), (BX, 82), "center")
            self.text("hazard lights on, pulling over to the hard shoulder, slowing down", "s", (230, 230, 235), (BX, 110), "center")
        elif phase >= P.MrmPhase.STOPPED:
            self.panel((BX - 322, 60, 644, 100), 220)
            self.text("CAR STOPPED - EMERGENCY CALL SENT" if phase == P.MrmPhase.ECALL else "CAR STOPPED",
                      "ml", (255, 80, 80), (BX, 92), "center")
            ack = None
            ec = getattr(self.v2x, "ecall", None) if self.v2x is not None else None
            if phase == P.MrmPhase.ECALL and ec is not None and getattr(ec, "results", None):
                r = ec.results[-1]; ack = f"emergency centre ACKNOWLEDGED ({r['latency_ms']:.0f} ms, {r['tries']} attempt(s)) - car stays stopped until reset"
            self.text(ack or "the car stays stopped until a service reset (Options / R)", "s", (230, 230, 235), (BX, 135), "center")
        if getattr(self, "stalled", False):
            self.panel((BX - 322, 170, 644, 50), 230)
            self.text("LAPTOP SENDER STALLED - see PowerShell", "m", (255, 70, 70), (BX, 195), "center")
        if self.show_help:
            self.panel((300, 160, 680, 330), 235)
            self.text("OPERATOR  (PS5 gamepad / keyboard)", "m", (230, 230, 240), (320, 172))
            for i, line in enumerate([o[3] for o in OPERATOR if o[3]] + ["Driver: wheel / arrows steer, SPACE = OK, Up/Down = speed"]):
                self.text(line, "s", (220, 220, 230), (330, 210 + 26 * i))
        if self.mapping is not None:
            ov = pygame.Surface((W, H), pygame.SRCALPHA); ov.fill((0, 0, 0, 200)); scr.blit(ov, (0, 0))
            steps = ["Turn the wheel fully LEFT, then fully RIGHT, back to the centre - then press any wheel button",
                     "Press the wheel button you want for  OK  (\"Are you OK?\")",
                     "Press the wheel button for  SPEED +",
                     "Press the wheel button for  SPEED -"]
            self.text("WHEEL SETUP", "l", (250, 220, 80), (W // 2, 230), "center")
            self.text(f"{self.mapping['step'] + 1}/4   {steps[self.mapping['step']]}", "m", (240, 240, 240), (W // 2, 320), "center")
            self.text("(the hat up/down always works for the speed too)   Esc = skip", "s", (180, 180, 190), (W // 2, 380), "center")
            if self.mapping.get("msg"): self.text(self.mapping["msg"], "m", (255, 120, 90), (W // 2, 415), "center")
            if self.wheel is not None:                          # live view: proves the wheel is being read
                try:
                    ax = "  ".join(f"axis {i}: {self.wheel.get_axis(i):+.2f}" for i in range(self.wheel.get_numaxes()))
                    pressed = [str(i) for i in range(self.wheel.get_numbuttons()) if self.wheel.get_button(i)]
                    self.text(f"wheel live:  {ax}", "s", (140, 220, 255), (W // 2, 450), "center")
                    self.text(f"buttons pressed: {', '.join(pressed) or '-'}", "s", (140, 220, 255), (W // 2, 478), "center")
                except Exception:
                    pass

    def frame(self, dt):
        self.step(dt)
        self.draw_road(); self.draw_car(); self.draw_hud(); self.draw_overlays()
        ws = self.window.get_size()
        if ws == (W, H): self.window.blit(self.screen, (0, 0))
        else: pygame.transform.smoothscale(self.screen, ws, self.window)
        pygame.display.flip()

    def run(self, seconds=None):
        self.start()
        t_end = time.monotonic() + seconds if seconds else None
        running = True
        try:
            while running and (t_end is None or time.monotonic() < t_end):
                try:
                    evs = pygame.event.get()
                except (SystemError, KeyError) as ex:             # a pygame / driver glitch must never stop the demo
                    evs = []
                    if not getattr(self, "_ev_err", False): self._ev_err = True; self.log(f"input glitch ignored: {ex!r}")
                for ev in evs:
                    if ev.type in JOY_EVENTS: continue                # read by poll_devices() instead
                    running = self.handle(ev) and running
                self.poll_devices()
                self.frame(self.clock.tick(FPS) / 1000.0)
        except KeyboardInterrupt:
            pass
        self.close()

    def close(self):
        self.e.speed_x10 = 0; time.sleep(0.2)
        self.e.running = False; time.sleep(0.1)
        try: self.e.link.close()
        except Exception: pass
        if self.v2x is not None: self.v2x.close()
        pygame.quit()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port", required=True, help="FRDM #2 port (COM7), socket://localhost:5555 (virtual boards) or none")
    ap.add_argument("--belt", default="fake:normal:3600", help="ble | ble:<address> | fake:<scenario> | replay:<file.npz> | udp:<port>")
    ap.add_argument("--subject", type=int, default=0, help="fake belt: simulated driver")
    ap.add_argument("--driver", choices=["auto", "wheel", "pad"], default="auto",
                    help="who drives: the wheel, or the PS5 gamepad (auto: the wheel if there is one, else the gamepad)")
    ap.add_argument("--no-voice", action="store_true", help="no voice messages on the laptop (beeps only)")
    ap.add_argument("--joy-mode", choices=JOY_MODES, default="default", help="Windows input driver for the wheel (see tools/joy_test.py); write --joy-mode=X")
    ap.add_argument("--v2x", help="step 7: COM port of the V2X GATEWAY ESP32 (signed hazard warning by radio), e.g. COM8")
    ap.add_argument("--ecall", help="step 7: MQTT broker of the emergency centre for the eCall, e.g. localhost")
    ap.add_argument("--window", default="1024x576", help="window size WIDTHxHEIGHT (default 1024x576; 1280x720 = full size). "
                    "The window can also be resized with the mouse.")
    a = ap.parse_args(argv)
    try: win = tuple(int(v) for v in a.window.lower().split("x"))
    except ValueError: ap.error("--window must look like 1024x576")
    Sim(a.port, a.belt, a.subject, driver=a.driver, voice=not a.no_voice, v2x=a.v2x, ecall=a.ecall, window=win).run()


if __name__ == "__main__":
    main()
