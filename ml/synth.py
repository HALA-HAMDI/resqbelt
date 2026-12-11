"""Synthetic belt signals in the EXACT units of the belt packet (shared/protocol.yaml -> ble).

Why: the real belt is not built yet and PhysioNet data has no chest IMU. This model produces a continuous
ECG (ESP32 ADC counts) + IMU (LSB) stream with labelled events, so the ECU, training and evaluation can run now.

Physical model (all documented so the paper can describe it):
  ECG  : beat-by-beat sum of Gaussian P-Q-R-S-T waves (McSharry-like), HR with breathing-linked variability,
         R-amplitude modulated by breathing (EDR), baseline wander, white noise, 50 Hz mains, EMG (20-120 Hz)
         and electrode-motion artefacts.  Then the AD8232 front end (1st-order HPF 0.5 Hz, 2nd-order LPF 40 Hz,
         gain 1100) and the ESP32 12-bit ADC (3.3 V, baseline 2048).
  IMU  : gravity seen by a chest sensor (posture + breathing tilt), car accelerations and road vibration
         (vehicle frame rotated into the sensor frame), body motion (talking, laughing, coughing, seizure jerks),
         gyroscope from posture rate + body motion.  Then MPU9250 scaling (8192 LSB/g, 65.5 LSB/deg/s).
  Events: laugh, cough, bump, belt_adjust, rough_road, talk, stress (sinus tachycardia), seizure (tonic-clonic),
         pause (asystole), vt, vf, and sensor faults leads_off, flatline, saturation, packet_loss, imu_error.

Everything is seeded: same seed -> same signal.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import numpy as np
from scipy import signal

ECG_FS, IMU_FS, PKT_S = 250, 100, 0.1
ECG_PER_PKT, IMU_PER_PKT = 25, 10
ADC_BASELINE = 2048
AD8232_GAIN = 1100.0                               # SparkFun AD8232 module: 100 (in-amp) x 11 (output stage)
COUNTS_PER_MV = AD8232_GAIN * 4095 / 3.3 / 1000    # ~1365 ADC counts per mV at the electrodes
ACC_LSB_PER_G, GYRO_LSB_PER_DPS = 8192, 65.5

# event kind -> ML class used for training ("fault" is handled by rules only)
KIND_LABEL = {
    "normal": "normal", "talk": "normal", "stress": "normal",
    "laugh": "artefact", "cough": "artefact", "bump": "artefact", "belt_adjust": "artefact", "rough_road": "artefact",
    "seizure": "seizure", "pause": "cardiac", "vt": "cardiac", "vf": "cardiac",
    "leads_off": "fault", "flatline": "fault", "saturation": "fault", "packet_loss": "fault", "imu_error": "fault",
}
FAULT_KINDS = {"leads_off", "flatline", "saturation", "packet_loss", "imu_error"}
# AD8232 module filters (analog, causal) — applied to the electrode signal before the ADC
_AD_HP = signal.butter(1, 0.5, "highpass", fs=ECG_FS, output="sos")
_AD_LP = signal.butter(2, 40.0, "lowpass", fs=ECG_FS, output="sos")


@dataclass
class Subject:
    """One simulated driver (all inter-person variability lives here)."""
    seed: int
    hr0: float            # resting heart rate, bpm
    r_mv: float           # R-wave amplitude, mV
    qrs_ms: float         # QRS width, ms
    t_mv: float           # T-wave amplitude, mV
    noise_mv: float       # electrode/amplifier white noise, mV rms
    mains_mv: float       # 50 Hz pickup, mV
    resp_rpm: float       # breathing rate, breaths/min
    resp_tilt_deg: float  # chest tilt per breath (amplitude), degrees
    edr: float            # R-amplitude modulation by breathing (fraction)
    vib_g: float          # road vibration rms, g
    recline_deg: float    # seat recline
    strap_deg: float      # strap angle in the frontal plane

    @staticmethod
    def random(seed: int) -> "Subject":
        r = np.random.default_rng(seed)
        return Subject(seed, hr0=r.uniform(55, 95), r_mv=r.uniform(0.6, 1.5), qrs_ms=r.uniform(75, 105),
                       t_mv=r.uniform(0.12, 0.35), noise_mv=r.uniform(0.008, 0.03), mains_mv=r.uniform(0.0, 0.03),
                       resp_rpm=r.uniform(9, 20), resp_tilt_deg=r.uniform(0.4, 1.8), edr=r.uniform(0.04, 0.15),
                       vib_g=r.uniform(0.01, 0.05), recline_deg=r.uniform(10, 30), strap_deg=r.uniform(30, 55))


@dataclass
class Event:
    kind: str
    label: str
    t_on: float           # s from episode start
    t_off: float
    t_ref: float          # latency reference (onset; for a pause = time of the last heartbeat)


@dataclass
class Episode:
    """A continuous belt recording: per-packet arrays in belt units + ground truth."""
    ecg: np.ndarray       # (N*25,) int16 ADC counts
    imu: np.ndarray       # (N*10, 6) int16 [ax ay az gx gy gz] LSB
    flags: np.ndarray     # (N,) uint8 (bit0 leads-off, bit1 low battery, bit2 IMU error)
    drop: np.ndarray      # (N,) bool  packet lost on the radio link
    kind: np.ndarray      # (N,) str   scenario kind per packet
    label: np.ndarray     # (N,) str   ML class per packet
    events: list
    subject: Subject
    r_times: np.ndarray = field(default_factory=lambda: np.zeros(0))   # true R-peak times (s)

    @property
    def n(self): return len(self.flags)

    def packet(self, i):
        """(ecg list[25], imu list[10][6], flags) of packet i."""
        return (self.ecg[i * 25:(i + 1) * 25].tolist(), self.imu[i * 10:(i + 1) * 10].tolist(), int(self.flags[i]))

    def samples(self, node_id=1, t0_ms=0, seq0=0):
        """Yield BeltSample objects (None for a lost packet), like the BLE receiver would."""
        from common.belt_crypto import BeltSample
        for i in range(self.n):
            if self.drop[i]:
                yield None; continue
            e, m, f = self.packet(i)
            yield BeltSample(node_id, seq0 + i, (t0_ms + i * 100) & 0xFFFFFFFF, e, m, f)


# --------------------------------------------------------------------------------------------- helpers
def parse_scenario(text: str):
    """'normal:30,laugh:4,normal:10,seizure:40' -> [('normal',30.0), ...]"""
    out = []
    for part in text.split(","):
        k, _, d = part.strip().partition(":")
        if k not in KIND_LABEL: raise ValueError(f"unknown scenario kind '{k}' (known: {', '.join(KIND_LABEL)})")
        out.append((k, float(d or 10)))
    return out


def _ou(rng, n, fs, tau, sigma):
    """Ornstein-Uhlenbeck (slow random drift) with time constant tau (s) and std sigma."""
    a = np.exp(-1 / (fs * tau)); x = np.zeros(n); w = rng.normal(0, sigma * np.sqrt(1 - a * a), n)
    for i in range(1, n): x[i] = a * x[i - 1] + w[i]
    return x


def _bandnoise(rng, n, fs, lo, hi, order=4):
    """Unit-rms band-limited noise."""
    hi = min(hi, 0.45 * fs)
    sos = signal.butter(order, [lo, hi], "bandpass", fs=fs, output="sos") if lo > 0 else signal.butter(order, hi, "lowpass", fs=fs, output="sos")
    x = signal.sosfilt(sos, rng.normal(0, 1, n + int(2 * fs)))[int(2 * fs):]
    return x / (x.std() + 1e-12)


def _env(t, t0, t1, rise=0.3):
    """Smooth 0->1->0 envelope between t0 and t1."""
    up = np.clip((t - t0) / max(rise, 1e-3), 0, 1); dn = np.clip((t1 - t) / max(rise, 1e-3), 0, 1)
    return np.minimum(up, dn) ** 2 * ((t >= t0) & (t <= t1))


def _pulse_train(t, phase, width):
    """Narrow pulses at each integer crossing of `phase` (cycles). width = fraction of a cycle."""
    frac = np.mod(phase, 1.0)
    return np.exp(-0.5 * ((frac - 0.5) / width) ** 2)


def _rot(v, ax_deg, ay_deg):
    """Rotate vectors v (n,3) by small angles about sensor x then y axes (deg arrays)."""
    a, b = np.radians(ax_deg), np.radians(ay_deg)
    x, y, z = v[:, 0], v[:, 1], v[:, 2]
    y1 = y * np.cos(a) - z * np.sin(a); z1 = y * np.sin(a) + z * np.cos(a)
    x2 = x * np.cos(b) + z1 * np.sin(b); z2 = -x * np.sin(b) + z1 * np.cos(b)
    return np.stack([x2, y1, z2], 1)


def vehicle_to_sensor(subj: Subject):
    """3x3 matrix: vehicle frame (forward, left, up) -> sensor frame (x, y=to shoulder, z=out of chest)."""
    rc, st = np.radians(subj.recline_deg), np.radians(subj.strap_deg)
    # chest normal (sensor z) points forward and a bit up when reclined
    z = np.array([np.cos(rc), 0, np.sin(rc)])
    # strap direction (sensor y): mostly up along the torso, tilted sideways by the strap angle
    torso_up = np.array([-np.sin(rc), 0, np.cos(rc)])
    y = np.cos(st) * torso_up + np.sin(st) * np.array([0, 1, 0])
    y = y - z * (y @ z); y /= np.linalg.norm(y)
    x = np.cross(y, z)
    return np.stack([x, y, z])          # rows = sensor axes expressed in the vehicle frame


# --------------------------------------------------------------------------------------------- generator
def make_episode(scenario, subject: Subject | int = 0, seed: int | None = None, real=None) -> Episode:
    """Render a scenario (string or list of (kind, seconds)) for one subject.
    real: optional ml.datasets.real_sources.RealSources to splice real ECG / noise / seizure-motion segments."""
    segs = parse_scenario(scenario) if isinstance(scenario, str) else list(scenario)
    subj = subject if isinstance(subject, Subject) else Subject.random(subject)
    rng = np.random.default_rng(subj.seed * 7919 + (seed or 0) * 104729 + 17)
    # packet-aligned segment boundaries
    bounds, t = [], 0.0
    for k, d in segs:
        d = max(PKT_S, round(d / PKT_S) * PKT_S); bounds.append((k, t, t + d)); t += d
    T = t; n_pkt = int(round(T / PKT_S)); ne, ni = n_pkt * ECG_PER_PKT, n_pkt * IMU_PER_PKT
    te, ti = np.arange(ne) / ECG_FS, np.arange(ni) / IMU_FS
    kind_e = np.empty(ne, object); kind_i = np.empty(ni, object)
    for k, a, b in bounds:
        kind_e[(te >= a) & (te < b)] = k; kind_i[(ti >= a) & (ti < b)] = k
    seg_of = lambda k: [(a, b) for kk, a, b in bounds if kk == k]

    # ---------------- per-event random parameters
    P = {}
    for idx, (k, a, b) in enumerate(bounds):
        r = np.random.default_rng(rng.integers(1 << 31))
        if k == "laugh":  P[idx] = dict(f=r.uniform(3.5, 6.0), g=r.uniform(0.05, 0.35), dps=r.uniform(5, 30), emg=r.uniform(0.02, 0.12), em=r.uniform(0.05, 0.4), dhr=r.uniform(3, 12))
        elif k == "cough": P[idx] = dict(n=int(r.integers(1, 5)), gap=r.uniform(0.4, 1.0), g=r.uniform(0.3, 1.0), dps=r.uniform(20, 80), emg=r.uniform(0.08, 0.3), em=r.uniform(0.1, 0.6), t0=a + r.uniform(0.2, 1.0))
        elif k == "bump": P[idx] = dict(g=r.uniform(0.3, 1.2), f=r.uniform(8, 15), two=r.random() < 0.6, em=r.uniform(0.02, 0.2), t0=a + r.uniform(0.2, 1.0))
        elif k == "belt_adjust": P[idx] = dict(rot=r.uniform(8, 30) * r.choice([-1, 1]), g=r.uniform(0.1, 0.4), em=r.uniform(0.3, 1.5), emg=r.uniform(0.03, 0.15), lo=r.random() < 0.3)
        elif k == "rough_road": P[idx] = dict(g=r.uniform(0.08, 0.3), em=r.uniform(0.02, 0.15))
        elif k == "talk": P[idx] = dict(g=r.uniform(0.005, 0.02), emg=r.uniform(0.005, 0.02))
        elif k == "stress": P[idx] = dict(hr=r.uniform(115, 145))
        elif k == "seizure": P[idx] = dict(f0=r.uniform(4.0, 7.0), f1=r.uniform(1.5, 3.0), g=r.uniform(0.2, 1.2), dps=r.uniform(40, 250),
                                         emg=r.uniform(0.1, 0.5), em=r.uniform(0.2, 1.0), hr=r.uniform(115, 160), tonic=r.uniform(0, 3) if r.random() < 0.5 else 0.0,
                                         dirv=r.normal(0, 1, 3) * np.array([0.6, 1.0, 1.0]), resp=r.uniform(0.0, 0.3))
        elif k == "pause": P[idx] = dict(pwaves=r.random() < 0.5, slump=r.uniform(6, 14), apnea=r.uniform(5, 15))
        elif k == "vt": P[idx] = dict(hr=r.uniform(160, 230), w=r.uniform(0.03, 0.05), amp=r.uniform(1.0, 2.0) * r.choice([-1, 1]))
        elif k == "vf": P[idx] = dict(f=r.uniform(3.5, 6.5), amp=r.uniform(0.2, 0.9), slump=r.uniform(6, 14), apnea=r.uniform(5, 15))
        elif k == "leads_off": P[idx] = dict(mode=r.choice(["rail_hi", "rail_lo", "float"]))
        elif k == "flatline": P[idx] = dict(val=int(r.choice([0, ADC_BASELINE, 4095])))
        elif k == "saturation": P[idx] = dict(val=int(r.choice([0, 4095])))

    # ---------------- heart rate path (bpm) at ECG rate
    hr = subj.hr0 + _ou(rng, ne, ECG_FS, 30, 3.0)
    for idx, (k, a, b) in enumerate(bounds):
        if k == "stress": hr += (P[idx]["hr"] - subj.hr0) * np.clip((te - a) / 10, 0, 1) * (te < b) + (P[idx]["hr"] - subj.hr0) * np.exp(-np.clip(te - b, 0, None) / 15) * (te >= b)
        if k == "laugh": hr += P[idx]["dhr"] * (_env(te, a, b + 4, 1.5))
        if k == "seizure": hr += (P[idx]["hr"] - subj.hr0) * (np.clip((te - a) / 15, 0, 1) * (te < b) + np.exp(-np.clip(te - b, 0, None) / 30) * (te >= b))

    # ---------------- breathing (phase, amplitude) at ECG and IMU rates
    rate = subj.resp_rpm / 60 * (1 + 0.1 * _ou(rng, ne, ECG_FS, 20, 1.0))
    amp = np.ones(ne)
    for idx, (k, a, b) in enumerate(bounds):
        if k == "talk": amp *= np.where((te >= a) & (te < b), 0.6, 1.0)
        if k == "laugh": amp *= np.where((te >= a) & (te < b), 0.3, 1.0)
        if k == "seizure": amp *= np.where((te >= a) & (te < b + 5), P[idx]["resp"], 1.0)
        if k in ("pause", "vf"): amp *= np.where(te >= a + P[idx]["apnea"], 0.0, 1.0) * np.where((te >= a) & (te < a + P[idx]["apnea"]), 0.5, 1.0)
    amp = signal.sosfiltfilt(signal.butter(1, 0.3, fs=ECG_FS, output="sos"), amp)
    resp_e = amp * np.sin(2 * np.pi * np.cumsum(rate) / ECG_FS + rng.uniform(0, 6.3))
    resp_i = np.interp(ti, te, resp_e)

    # ---------------- beats
    beats = []                      # (time, type) type: 'N' sinus, 'V' VT, 'P' P-wave only
    tb = rng.uniform(0.1, 0.6)
    while tb < T:
        k = kind_e[min(int(tb * ECG_FS), ne - 1)]
        i = min(int(tb * ECG_FS), ne - 1)
        if k == "pause":
            idx = next(j for j, (kk, a, b) in enumerate(bounds) if kk == "pause" and a <= tb < b)
            if P[idx]["pwaves"]: beats.append((tb, "P"))
            tb += 60 / subj.hr0; continue
        if k == "vf":
            tb += 0.05; continue
        if k == "vt":
            idx = next(j for j, (kk, a, b) in enumerate(bounds) if kk == "vt" and a <= tb < b)
            beats.append((tb, "V", idx)); tb += 60 / P[idx]["hr"] * (1 + rng.normal(0, 0.01)); continue
        beats.append((tb, "N"))
        rr = 60 / hr[i] * (1 + 0.04 * resp_e[i] + rng.normal(0, 0.015))
        tb += max(rr, 0.25)
    r_times = np.array([b[0] for b in beats if b[1] in "NV"])

    # ---------------- ECG (mV at the electrodes)
    ecg = np.zeros(ne)
    qs = subj.qrs_ms / 1000 / 6
    for bt in beats:
        t0, typ = bt[0], bt[1]
        i0, i1 = max(0, int((t0 - 0.35) * ECG_FS)), min(ne, int((t0 + 0.5) * ECG_FS))
        tt = te[i0:i1] - t0
        m = 1 + subj.edr * resp_e[min(int(t0 * ECG_FS), ne - 1)]
        if typ == "N":
            rr = 60 / hr[min(int(t0 * ECG_FS), ne - 1)]
            tq = 0.2 + 0.1 * min(rr, 1.2)
            w = (0.12 * min(1.0, subj.r_mv / 0.6) * np.exp(-0.5 * ((tt + 0.16) / 0.025) ** 2) - 0.08 * subj.r_mv * np.exp(-0.5 * ((tt + 2.2 * qs) / qs) ** 2)
                 + subj.r_mv * m * np.exp(-0.5 * (tt / qs) ** 2) - 0.22 * subj.r_mv * np.exp(-0.5 * ((tt - 2.4 * qs) / qs) ** 2)
                 + subj.t_mv * np.exp(-0.5 * ((tt - tq) / 0.05) ** 2))
        elif typ == "V":
            p = P[bt[2]]
            w = p["amp"] * subj.r_mv * m * (np.exp(-0.5 * (tt / p["w"]) ** 2) - 0.6 * np.exp(-0.5 * ((tt - 2.2 * p["w"]) / p["w"]) ** 2)
                                             - 0.35 * np.exp(-0.5 * ((tt - 0.2) / 0.06) ** 2))
        else:  # isolated P wave (ventricular standstill)
            w = 0.12 * np.exp(-0.5 * ((tt + 0.0) / 0.025) ** 2)
        ecg[i0:i1] += w
    for idx, (k, a, b) in enumerate(bounds):
        if k == "vf":
            p = P[idx]; sl = (te >= a) & (te < b)
            f = p["f"] * np.clip(1 + 0.25 * _ou(rng, ne, ECG_FS, 0.3, 1.0), 0.5, 1.6)        # chaotic: rate and
            ph = 2 * np.pi * np.cumsum(f) / ECG_FS                                             # amplitude wander
            am = p["amp"] * np.clip(1 + 0.6 * _ou(rng, ne, ECG_FS, 0.4, 1.0), 0.15, 2.5) * np.clip((te - a) / 0.5, 0, 1)
            ecg += sl * am * (np.sin(ph) + 0.4 * np.sin(2 * ph + 3 * _ou(rng, ne, ECG_FS, 0.5, 1.0)))
    # optional: real ECG (PhysioNet) instead of the beat model, keeping the synthetic IMU
    if real is not None:
        ecg_r, r_real = real.clean_ecg(ecg, bounds, subj, rng)
        if ecg_r is not None: ecg, r_times = ecg_r, r_real
    # baseline wander (breathing + slow drift), white noise, mains
    ecg += 0.08 * resp_e + _ou(rng, ne, ECG_FS, 8, 0.1)
    ecg += rng.normal(0, subj.noise_mv, ne) + subj.mains_mv * np.sin(2 * np.pi * 50 * te + rng.uniform(0, 6.3))
    # EMG (muscle) and electrode motion (EM) envelopes
    emg_env, em_env = np.zeros(ne), np.zeros(ne)
    imu_body, gyro_body = np.zeros((ni, 3)), np.zeros((ni, 3))
    veh = np.zeros((ni, 3))
    quiet = subj.vib_g == 0                       # "donor" subject for event injection: event components only
    post_x, post_y = _ou(rng, ni, IMU_FS, 5, 0.0 if quiet else 0.6), _ou(rng, ni, IMU_FS, 5, 0.0 if quiet else 0.6)  # posture sway, deg
    post_x += subj.resp_tilt_deg * resp_i
    lo_flag = np.zeros(n_pkt, bool)
    for idx, (k, a, b) in enumerate(bounds):
        p = P.get(idx, {})
        if k == "talk":
            emg_env += p["emg"] * ((te >= a) & (te < b)) * (0.5 + 0.5 * (_bandnoise(rng, ne, ECG_FS, 0, 3) > 0))
            imu_body += p["g"] * ((ti >= a) & (ti < b))[:, None] * np.stack([_bandnoise(rng, ni, IMU_FS, 2, 8) for _ in range(3)], 1)
        elif k == "laugh":
            ee, ei = _env(te, a, b, 0.3), _env(ti, a, b, 0.3)
            ph = p["f"] * (ti - a) * (1 + 0.05 * _ou(rng, ni, IMU_FS, 0.5, 1))
            pul = _pulse_train(ti, ph, 0.15) - 0.37
            imu_body += p["g"] * (ei * pul)[:, None] * np.array([0.2, 0.6, 1.0])
            gyro_body += p["dps"] * (ei * pul)[:, None] * np.array([1.0, 0.3, 0.2])
            emg_env += p["emg"] * ee; em_env += p["em"] * ee
        elif k == "cough":
            for c in range(p["n"]):
                tc = p["t0"] + c * p["gap"]
                if tc > b: break
                gi = np.exp(-0.5 * ((ti - tc) / 0.04) ** 2) - 0.5 * np.exp(-0.5 * ((ti - tc - 0.12) / 0.06) ** 2)
                imu_body += p["g"] * gi[:, None] * np.array([0.2, 0.5, 1.0])
                gyro_body += p["dps"] * gi[:, None] * np.array([1.0, 0.2, 0.3])
                emg_env += p["emg"] * _env(te, tc - 0.05, tc + 0.35, 0.05); em_env += p["em"] * _env(te, tc, tc + 0.6, 0.1)
        elif k == "bump":
            for j, tb0 in enumerate([p["t0"]] + ([p["t0"] + 0.25] if p["two"] else [])):
                d = np.clip(ti - tb0, 0, None) * (ti >= tb0)
                v = p["g"] * (0.7 if j else 1) * np.exp(-d / 0.15) * np.sin(2 * np.pi * p["f"] * d)
                body = 0.4 * p["g"] * np.exp(-d / 0.4) * np.sin(2 * np.pi * 3.0 * d)
                veh[:, 2] += v; imu_body[:, 1] += body
                gyro_body[:, 0] += 15 * p["g"] * np.exp(-d / 0.3) * np.sin(2 * np.pi * 3.0 * d)
                em_env += p["em"] * _env(te, tb0, tb0 + 0.8, 0.05)
        elif k == "belt_adjust":
            ei = _env(ti, a, b, 0.5)
            ramp = np.clip((ti - a) / max(b - a, 0.5), 0, 1)
            post_y += p["rot"] * (ramp - 0.7 * np.clip((ti - b) / 1.0, 0, 1))          # strap moved, then settles
            post_x += 0.5 * p["rot"] * ei * np.sin(2 * np.pi * 0.7 * (ti - a))
            imu_body += p["g"] * ei[:, None] * np.stack([_bandnoise(rng, ni, IMU_FS, 0.5, 3) for _ in range(3)], 1)
            em_env += p["em"] * _env(te, a, b, 0.2); emg_env += p["emg"] * _env(te, a, b, 0.2)
            if p["lo"]:
                c0 = int(round((a + 0.3 * (b - a)) / PKT_S)); lo_flag[c0:c0 + int(rng.integers(1, 5))] = True
        elif k == "rough_road":
            ei = _env(ti, a, b, 1.0)
            veh += p["g"] * ei[:, None] * np.stack([0.3 * _bandnoise(rng, ni, IMU_FS, 3, 25), 0.3 * _bandnoise(rng, ni, IMU_FS, 3, 25), _bandnoise(rng, ni, IMU_FS, 3, 25)], 1)
            gyro_body += 8 * p["g"] * ei[:, None] * np.stack([_bandnoise(rng, ni, IMU_FS, 2, 15) for _ in range(3)], 1)
            em_env += p["em"] * _env(te, a, b, 1.0)
        elif k == "seizure":
            ee, ei = _env(te, a, b, 0.4), _env(ti, a, b, 0.4)
            tt = np.clip(ti - a - p["tonic"], 0, None)
            f = p["f1"] + (p["f0"] - p["f1"]) * np.exp(-tt / 20)
            ph = np.cumsum(f * (1 + 0.08 * _ou(rng, ni, IMU_FS, 0.5, 1))) / IMU_FS
            clonic = (ti >= a + p["tonic"]) * ei
            pul = (_pulse_train(ti, ph, 0.08) - 0.2) * clonic * (1 + 0.3 * _ou(rng, ni, IMU_FS, 1.0, 1))
            dv = p["dirv"] / np.linalg.norm(p["dirv"])
            rm = real.seizure_motion(ni, rng) if (real is not None and real.has_seizure and rng.random() < 0.5) else None
            if rm is not None:                       # real seizure-mimicking accelerometer (UEA Epilepsy), rescaled
                pul = rm[:, 0] * clonic; imu_body += p["g"] * clonic[:, None] * rm
            else:
                imu_body += p["g"] * pul[:, None] * dv
            imu_body += 0.15 * p["g"] * pul[:, None] * np.stack([_bandnoise(rng, ni, IMU_FS, 1, 20) for _ in range(3)], 1)
            gyro_body += p["dps"] * pul[:, None] * np.abs(rng.normal(0.6, 0.3, 3))
            tonic = _env(ti, a, a + p["tonic"], 0.3) if p["tonic"] > 0 else np.zeros(ni)
            imu_body += 0.08 * tonic[:, None] * np.stack([_bandnoise(rng, ni, IMU_FS, 8, 12) for _ in range(3)], 1)
            post_x += 4 * tonic                                                    # stiffening (arching)
            emg_env += p["emg"] * ee * (1 + 0.5 * np.interp(te, ti, np.clip(pul, 0, None)))
            em_env += p["em"] * ee
        elif k in ("pause", "vf"):
            s0 = a + p["slump"]
            sl = np.clip((ti - s0) / 1.5, 0, 1) * (1 - np.clip((ti - b - 5) / 3.0, 0, 1))   # slump forward, still, recovers
            post_x += 25 * sl * (s0 < b); post_y += 8 * sl * (s0 < b)
    # muscle noise 20-120 Hz and electrode-motion 0.5-8 Hz (or real NSTDB noise if available)
    emg_src = real.noise("ma", ne, rng) if real is not None and real.has_noise else _bandnoise(rng, ne, ECG_FS, 20, 120)
    em_src = real.noise("em", ne, rng) if real is not None and real.has_noise else _bandnoise(rng, ne, ECG_FS, 0.5, 8)
    ecg += emg_env * emg_src + em_env * em_src

    # ---------------- AD8232 front end + ESP32 ADC
    v = signal.sosfilt(_AD_LP, signal.sosfilt(_AD_HP, ecg))
    counts = np.round(ADC_BASELINE + v * COUNTS_PER_MV + rng.normal(0, 2.0, ne))
    pkt_e = (te / PKT_S).astype(int)
    for idx, (k, a, b) in enumerate(bounds):
        sl = (te >= a) & (te < b)
        if k == "leads_off":
            mode = P[idx]["mode"]
            if mode == "rail_hi": counts[sl] = 4095 - np.abs(rng.normal(0, 3, sl.sum()))
            elif mode == "rail_lo": counts[sl] = np.abs(rng.normal(0, 3, sl.sum()))
            else: counts[sl] = ADC_BASELINE + 1500 * np.sin(2 * np.pi * 50 * te[sl]) + rng.normal(0, 300, sl.sum())
        elif k in ("flatline", "saturation"): counts[sl] = P[idx]["val"]
    counts = np.clip(counts, 0, 4095).astype(np.int16)

    # ---------------- IMU (g, deg/s) -> LSB
    M = vehicle_to_sensor(subj)
    up = M @ np.array([0, 0, 1.0])
    if not quiet: veh[:, 0] += 0.06 * _ou(rng, ni, IMU_FS, 6, 1.0); veh[:, 1] += 0.06 * _ou(rng, ni, IMU_FS, 6, 1.0)  # braking / turns
    veh += subj.vib_g * np.stack([0.4 * _bandnoise(rng, ni, IMU_FS, 5, 30), 0.4 * _bandnoise(rng, ni, IMU_FS, 5, 30), _bandnoise(rng, ni, IMU_FS, 5, 30)], 1)
    grav = _rot(np.tile(up, (ni, 1)), post_x, post_y)
    acc = grav + veh @ M.T + imu_body + rng.normal(0, 0.004, (ni, 3))
    gyro = np.stack([np.gradient(post_x) * IMU_FS, np.gradient(post_y) * IMU_FS, np.zeros(ni)], 1)
    gyro += gyro_body + 2 * subj.vib_g * np.stack([_bandnoise(rng, ni, IMU_FS, 2, 20) for _ in range(3)], 1)
    gyro += rng.normal(0, 0.08, (ni, 3)) + rng.normal(0, 0.5, 3)
    imu = np.concatenate([np.clip(np.round(acc * ACC_LSB_PER_G), -32768, 32767), np.clip(np.round(gyro * GYRO_LSB_PER_DPS), -32768, 32767)], 1).astype(np.int16)

    # ---------------- flags, drops, labels, events
    flags = np.zeros(n_pkt, np.uint8); drop = np.zeros(n_pkt, bool)
    kind_p = np.array([kind_e[i * ECG_PER_PKT + 12] for i in range(n_pkt)], dtype=object)
    flags[lo_flag] |= 1
    for k, a, b in bounds:
        i0, i1 = int(round(a / PKT_S)), int(round(b / PKT_S))
        if k == "leads_off": flags[i0:i1] |= 1
        if k == "imu_error": flags[i0:i1] |= 4; imu[i0 * 10:i1 * 10] = 0
        if k == "packet_loss": drop[i0:i1] = True
    label_p = np.array([KIND_LABEL[k] for k in kind_p], dtype=object)
    events = []
    for k, a, b in bounds:
        if k in ("normal", "talk"): continue
        ref = a
        if k == "pause":
            prev = r_times[r_times <= a + 1e-9]; ref = float(prev[-1]) if len(prev) else a
        events.append(Event(k, KIND_LABEL[k], a, b, ref))
    return Episode(counts, imu, flags, drop, kind_p, label_p, events, subj, r_times)


def concat(episodes):
    """Join episodes back to back (for long false-alarm runs)."""
    off, evs = 0.0, []
    for e in episodes:
        for ev in e.events: evs.append(Event(ev.kind, ev.label, ev.t_on + off, ev.t_off + off, ev.t_ref + off))
        off += e.n * PKT_S
    return Episode(np.concatenate([e.ecg for e in episodes]), np.concatenate([e.imu for e in episodes]),
                   np.concatenate([e.flags for e in episodes]), np.concatenate([e.drop for e in episodes]),
                   np.concatenate([e.kind for e in episodes]), np.concatenate([e.label for e in episodes]),
                   evs, episodes[0].subject)
