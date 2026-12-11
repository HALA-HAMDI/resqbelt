"""Windows joystick reader using winmm (joyGetPosEx) - the same Windows interface as the joy.cpl control panel.
Used by the simulator on Windows instead of pygame/SDL, which on some PCs lists the wheel but never sees it move.
Same methods as pygame.joystick.Joystick, so the simulator does not care which one it gets.

Axes in winmm order X, Y, Z, R, U, V, scaled to -1..1. Buttons from the 32-bit mask. The POV hat (hundredths of a degree,
0xFFFF = centred) is turned into a pygame-style hat tuple (x, y) with y = +1 for up.
"""
import ctypes, sys
from ctypes import wintypes

JOY_RETURNALL = 0xFF
JOYCAPS_HASPOV = 0x10
SONY_VID = 0x054C


class JOYINFOEX(ctypes.Structure):
    _fields_ = [(n, wintypes.DWORD) for n in ("dwSize", "dwFlags", "dwXpos", "dwYpos", "dwZpos", "dwRpos", "dwUpos", "dwVpos",
                                              "dwButtons", "dwButtonNumber", "dwPOV", "dwReserved1", "dwReserved2")]


class JOYCAPSW(ctypes.Structure):
    _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("szPname", wintypes.WCHAR * 32)] + \
               [(n, wintypes.UINT) for n in ("wXmin", "wXmax", "wYmin", "wYmax", "wZmin", "wZmax", "wNumButtons", "wPeriodMin",
                                             "wPeriodMax", "wRmin", "wRmax", "wUmin", "wUmax", "wVmin", "wVmax", "wCaps",
                                             "wMaxAxes", "wNumAxes", "wMaxButtons")] + \
               [("szRegKey", wintypes.WCHAR * 32), ("szOEMVxD", wintypes.WCHAR * 260)]


def pov_to_hat(pov):
    """winmm POV (hundredths of a degree, 0 = up, clockwise; 0xFFFF / >= 36000 = centred) -> (x, y)."""
    if pov >= 36000: return (0, 0)
    deg = pov / 100.0
    x = 1 if 22.5 < deg < 157.5 else -1 if 202.5 < deg < 337.5 else 0
    y = 1 if (deg >= 292.5 or deg <= 67.5) else -1 if 112.5 < deg < 247.5 else 0
    return (x, y)


def scale(v, lo, hi):
    return 0.0 if hi <= lo else max(-1.0, min(1.0, 2.0 * (v - lo) / (hi - lo) - 1.0))


class WinJoystick:
    """One winmm joystick (id 0..15). Mimics pygame.joystick.Joystick: get_axis/get_button/get_hat/get_num*/get_name."""

    def __init__(self, jid, caps, winmm):
        self.jid, self.caps, self.winmm = jid, caps, winmm
        self.vid, self.pid = caps.wMid, caps.wPid
        self.ranges = [(caps.wXmin, caps.wXmax), (caps.wYmin, caps.wYmax), (caps.wZmin, caps.wZmax),
                       (caps.wRmin, caps.wRmax), (caps.wUmin, caps.wUmax), (caps.wVmin, caps.wVmax)]
        self.n_axes = max(1, min(6, caps.wNumAxes or 2))
        self.n_buttons = min(32, caps.wNumButtons)
        self.n_hats = 1 if caps.wCaps & JOYCAPS_HASPOV else 0
        self.info = JOYINFOEX(); self.info.dwSize = ctypes.sizeof(JOYINFOEX); self.info.dwFlags = JOY_RETURNALL
        self.update()

    def update(self):
        """Read the device now. Returns False if it was unplugged."""
        return self.winmm.joyGetPosEx(self.jid, ctypes.byref(self.info)) == 0

    def get_name(self):
        return "DualSense / Sony gamepad" if self.vid == SONY_VID else f"wheel/joystick {self.vid:04X}:{self.pid:04X} ({self.caps.szPname})"

    def get_instance_id(self): return 1000 + self.jid
    def get_numaxes(self): return self.n_axes
    def get_numbuttons(self): return self.n_buttons
    def get_numhats(self): return self.n_hats

    def get_axis(self, i):
        raw = (self.info.dwXpos, self.info.dwYpos, self.info.dwZpos, self.info.dwRpos, self.info.dwUpos, self.info.dwVpos)[i]
        return scale(raw, *self.ranges[i])

    def get_button(self, i): return 1 if self.info.dwButtons & (1 << i) else 0
    def get_hat(self, i): return pov_to_hat(self.info.dwPOV)


def list_joysticks():
    """All plugged-in winmm joysticks (empty list if not on Windows)."""
    if sys.platform != "win32":
        return []
    winmm = ctypes.WinDLL("winmm")
    out = []
    for jid in range(min(16, winmm.joyGetNumDevs())):
        info = JOYINFOEX(); info.dwSize = ctypes.sizeof(JOYINFOEX); info.dwFlags = JOY_RETURNALL
        if winmm.joyGetPosEx(jid, ctypes.byref(info)) != 0:
            continue                                            # nothing plugged in on this id
        caps = JOYCAPSW()
        if winmm.joyGetDevCapsW(jid, ctypes.byref(caps), ctypes.sizeof(JOYCAPSW)) != 0:
            continue
        out.append(WinJoystick(jid, caps, winmm))
    return out
