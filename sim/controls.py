"""Step 6 - driver inputs for the simulator, without any graphics (unit-tested in tests/test_simulator.py).

HandsDetector  hands on / off / erratic from the steering signal alone (the wheel has no touch sensor):
               a driver always makes small corrections -> no movement at all for HANDS_OFF_S = hands off;
               fast left-right reversals with a large amplitude = erratic (e.g. seizure jerks on the wheel).
Cruise         speed set-point with +/- buttons (we have no pedals): 5 km/h per press, auto-repeat when held.
ControlMap     which wheel axis / buttons do what; saved in sim/controls.json by the mapping screen.
"""
import json, pathlib
from collections import deque
from common import protocol as P

HERE = pathlib.Path(__file__).resolve().parent
CONFIG = HERE / "controls.json"


class HandsDetector:
    def __init__(self, off_s=5.0, deadband=0.006, erratic_window_s=2.0, erratic_reversals=4, erratic_amplitude=0.25):
        self.off_s, self.deadband = off_s, deadband
        self.win, self.rev_n, self.rev_amp = erratic_window_s, erratic_reversals, erratic_amplitude
        self.ref = None              # steering value at the last detected movement
        self.last_move = None        # time of the last movement
        self.forced_off = False      # keyboard 'H': simulate taking the hands off (no wheel connected)
        self.swings = deque()        # (t, amplitude) of each direction reversal
        self.dir, self.prev, self.turn_point = 0, 0.0, 0.0

    def update(self, steer, t):
        """steer in -1..1, t in seconds. Returns P.HandsOn."""
        if self.ref is None:
            self.ref, self.last_move, self.prev, self.turn_point = steer, t, steer, steer
        if abs(steer - self.ref) > self.deadband:
            self.ref, self.last_move = steer, t
        d = steer - self.prev                                  # direction reversals with a big amplitude -> erratic
        if abs(d) > 0.01:
            s = 1 if d > 0 else -1
            if self.dir and s != self.dir:
                self.swings.append((t, abs(self.prev - self.turn_point))); self.turn_point = self.prev
            self.dir = s
        self.prev = steer
        while self.swings and t - self.swings[0][0] > self.win:
            self.swings.popleft()
        if self.forced_off:
            return P.HandsOn.OFF
        if sum(1 for _, a in self.swings if a >= self.rev_amp) >= self.rev_n:
            return P.HandsOn.ERRATIC
        return P.HandsOn.OFF if t - self.last_move >= self.off_s else P.HandsOn.ON

    def touch(self, t):
        """Any driver input (keyboard steering, a button) also counts as hands on the wheel."""
        self.last_move = t
        self.forced_off = False


class Cruise:
    STEP, MAX, REPEAT_S, FIRST_REPEAT_S = 5.0, 120.0, 0.12, 0.45

    def __init__(self, kmh=0.0):
        self.kmh, self.held, self.next_t = kmh, 0, 0.0

    def press(self, d, t):
        self.held = d
        self.kmh = min(self.MAX, max(0.0, self.kmh + d * self.STEP))
        self.next_t = t + self.FIRST_REPEAT_S

    def release(self, d):
        if self.held == d: self.held = 0

    def update(self, t):
        if self.held and t >= self.next_t:
            self.kmh = min(self.MAX, max(0.0, self.kmh + self.held * self.STEP)); self.next_t = t + self.REPEAT_S
        return self.kmh


class ControlMap:
    """Wheel mapping. Defaults fit most cheap USB wheels: X axis = steering, hat up/down = speed +/-."""
    FIELDS = ("steer_axis", "steer_invert", "ok_button", "speed_up_button", "speed_down_button")

    def __init__(self, steer_axis=0, steer_invert=False, ok_button=None, speed_up_button=None, speed_down_button=None):
        self.steer_axis, self.steer_invert = steer_axis, steer_invert
        self.ok_button, self.speed_up_button, self.speed_down_button = ok_button, speed_up_button, speed_down_button

    @property
    def complete(self): return self.ok_button is not None

    def save(self, path=CONFIG):
        pathlib.Path(path).write_text(json.dumps({k: getattr(self, k) for k in self.FIELDS}, indent=2))

    @classmethod
    def load(cls, path=CONFIG):
        try:
            d = json.loads(pathlib.Path(path).read_text())
            return cls(**{k: d.get(k) for k in cls.FIELDS if k in d})
        except (OSError, ValueError, TypeError):
            return cls()


# Operator (PS5 gamepad, SDL standard button names) and keyboard actions. Same actions, two ways to trigger them.
OPERATOR = [
    # (PS5 button name, key, action, label)
    ("cross",    "1", "inject:seizure",   "Cross     / 1  inject SEIZURE"),
    ("circle",   "2", "inject:pause",     "Circle    / 2  inject CARDIAC PAUSE"),
    ("triangle", "3", "inject:vf",        "Triangle  / 3  inject VF (cardiac arrest)"),
    ("square",   "0", "inject:stop",      "Square    / 0  stop the injected event"),
    ("l1",       "4", "inject:leads_off", "L1        / 4  sensor fault (leads off)"),
    ("up",       "",  "attack:prev",      "D-pad up/down  or  PgUp/PgDn  choose an attack"),
    ("down",     "",  "attack:next",      ""),
    ("r1",       "a", "attack:launch",    "R1        / A  launch the chosen attack"),
    ("options",  "r", "reset",            "Options   / R  service reset after a stop"),
    ("create",   "h", "hands_off",        "Create    / H  hands off the wheel (on/off)"),
]
# PS5 DualSense read as a plain joystick (pygame's game-controller mode crashes on some Windows PCs).
# SDL's own PS5 driver (USB or Bluetooth, >= 15 buttons, D-pad = buttons) vs. the Windows DirectInput layout (D-pad = hat).
PAD_LAYOUT_SDL = {0: "cross", 1: "circle", 2: "square", 3: "triangle", 4: "create", 5: "ps", 6: "options", 7: "l3", 8: "r3",
                  9: "l1", 10: "r1", 11: "up", 12: "down", 13: "left", 14: "right", 15: "touchpad"}
PAD_LAYOUT_DINPUT = {0: "square", 1: "cross", 2: "circle", 3: "triangle", 4: "l1", 5: "r1", 6: "l2", 7: "r2", 8: "create",
                     9: "options", 10: "l3", 11: "r3", 12: "ps", 13: "touchpad"}


def pad_button_name(button, n_buttons):
    return (PAD_LAYOUT_SDL if n_buttons >= 15 else PAD_LAYOUT_DINPUT).get(button)


PAD_WORDS = ("controller", "dualsense", "dualshock", "ps5", "ps4", "xbox", "gamepad")


def is_operator_pad(name):
    """The PS5 gamepad is the operator's; any other device (the wheel, whatever its name) is the driver's."""
    return any(w in (name or "").lower() for w in PAD_WORDS)
