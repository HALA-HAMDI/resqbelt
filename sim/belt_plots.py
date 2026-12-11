"""Live belt plots for the simulator's right-hand panel (pygame only, no matplotlib).

BeltScope keeps the last seconds of what the AI receives (after any injected event, so a simulated seizure or VF is
visible too) and draws: ECG (filtered, 6 s), chest acceleration x/y/z (8 s) and breathing (chest motion, 40 s).
Samples are pushed from the ECU thread (push) and drawn from the window thread (draw): a lock protects the buffers.
"""
import collections, threading, time
import numpy as np
from common import protocol as P

FS_ECG, FS_IMU = P.BLE_ECG_RATE_HZ, P.BLE_IMU_RATE_HZ
ECG_S, ACC_S, BR_S = 6, 8, 40
LSB_G = P.IMU_ACCEL_LSB_PER_G


def ecg_filtered(x):
    from scipy.signal import butter, sosfiltfilt, iirnotch, filtfilt
    x = np.asarray(x, float)
    if len(x) < FS_ECG * 2: return x - (x.mean() if len(x) else 0.0)
    y = sosfiltfilt(butter(2, [0.5, 40], btype="band", fs=FS_ECG, output="sos"), x)
    b, a = iirnotch(50, 30, FS_ECG)
    return filtfilt(b, a, y)


def breathing_curve(acc_g):
    """Chest motion 0.1-0.5 Hz on the axis that moves most (same idea as tools/belt_monitor.py)."""
    from scipy.signal import butter, sosfiltfilt
    if len(acc_g) < FS_IMU * 10: return np.zeros(0)
    sl = sosfiltfilt(butter(2, [0.1, 0.5], btype="band", fs=FS_IMU, output="sos"), acc_g, axis=0)
    return sl[:, int(np.argmax(sl.std(axis=0)))]


class BeltScope:
    def __init__(self):
        self.lock = threading.Lock()
        self.ecg = collections.deque(maxlen=FS_ECG * ECG_S)
        self.imu = collections.deque(maxlen=FS_IMU * BR_S)
        self.last_push = 0.0
        self._cache, self._cache_t = None, 0.0

    def push(self, sample):
        """sample = BeltSample (ecg: 25 values, imu: 10 x [ax, ay, az, gx, gy, gz]); None = lost packet."""
        if sample is None: return
        try:
            ecg = [float(v) for v in sample.ecg]
            imu = [[float(r[0]), float(r[1]), float(r[2])] for r in sample.imu]
        except Exception:
            return
        with self.lock:
            self.ecg.extend(ecg); self.imu.extend(imu); self.last_push = time.monotonic()

    def curves(self):
        """Filtered curves, recomputed at most 5 times per second (the window draws at 30 fps)."""
        now = time.monotonic()
        if self._cache is not None and now - self._cache_t < 0.2: return self._cache
        with self.lock:
            ecg, imu = np.array(self.ecg, float), np.array(self.imu, float).reshape(-1, 3)
        acc = imu / LSB_G
        try:
            e = ecg_filtered(ecg)
            br = breathing_curve(acc)
        except Exception:
            e, br = ecg - (ecg.mean() if len(ecg) else 0.0), np.zeros(0)
        self._cache, self._cache_t = (e, acc[-FS_IMU * ACC_S:], br), now
        return self._cache

    def fresh(self):
        return time.monotonic() - self.last_push < 1.5


def _poly(scr, pygame, rect, y, col, lo=None, hi=None, n_full=None):
    """Draw curve y in rect (x0, y0, w, h), scaled to [lo, hi]; n_full = samples of a full window (curve grows from the left)."""
    x0, y0, w, h = rect
    if len(y) < 2: return
    if lo is None or hi is None:
        lo, hi = np.percentile(y, 1), np.percentile(y, 99)
    if hi - lo < 1e-9: hi, lo = hi + 1, lo - 1
    n_full = max(n_full or len(y), len(y))
    step = max(1, len(y) // w)                                   # at most ~1 point per pixel
    ys = y[::step]
    xs = x0 + (np.arange(len(ys)) * step + (n_full - len(y))) * (w - 1) / max(1, n_full - 1)
    yy = y0 + h - 1 - np.clip((ys - lo) / (hi - lo), 0, 1) * (h - 2)
    pygame.draw.lines(scr, col, False, list(zip(xs.astype(int), yy.astype(int))), 2)


def draw(sim, scope, rect):
    """Draw the three plots in rect (x0, y0, w, h) of the simulator window."""
    import pygame
    scr = sim.screen
    x0, y0, w, h = rect
    e, acc, br = scope.curves()
    gap, lab = 10, 18
    ph = (h - 2 * gap - 3 * lab) // 3
    rows = [("ECG (filtered)", f"last {ECG_S} s"), ("chest acceleration x y z (g)", f"last {ACC_S} s"),
            ("breathing (chest motion)", f"last {BR_S} s")]
    for i, (t, span) in enumerate(rows):
        ty = y0 + i * (ph + lab + gap)
        sim.text(t, "xs", (170, 190, 220), (x0, ty))
        inj = getattr(getattr(sim, "e", None), "inj", None)
        if i == 0 and inj is not None and inj.active:           # a simulated event is mixed into the belt data
            sim.text(f"simulated {inj.status}", "xs", (255, 160, 90), (x0 + w, ty), "topright")
        else:
            sim.text(span, "xs", (130, 140, 160), (x0 + w, ty), "topright")
        r = (x0, ty + lab, w, ph)
        pygame.draw.rect(scr, (22, 26, 34), r, border_radius=4)
        pygame.draw.line(scr, (45, 52, 66), (x0, r[1] + ph // 2), (x0 + w, r[1] + ph // 2))
        if i == 0:
            _poly(scr, pygame, r, e, (90, 230, 120), n_full=FS_ECG * ECG_S)
        elif i == 1 and len(acc) > 1:
            mid = np.median(acc, axis=0)
            span_g = max(0.15, float(np.percentile(np.abs(acc - mid), 99)) * 1.1)
            for k, col in enumerate(((240, 90, 80), (90, 170, 250), (240, 200, 70))):
                _poly(scr, pygame, r, acc[:, k] - mid[k], col, -span_g, span_g, n_full=FS_IMU * ACC_S)
        elif i == 2:
            if len(br) > 1: _poly(scr, pygame, r, br, (120, 200, 255), n_full=FS_IMU * BR_S)
            else: sim.text("collecting 10 s ...", "xs", (130, 140, 160), (x0 + w // 2, r[1] + ph // 2), "center")
    if not scope.fresh():
        sim.text("no belt data", "s", (240, 120, 60), (x0 + w // 2, y0 + h // 2), "center")
