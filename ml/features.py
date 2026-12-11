"""Signal processing + features, SHARED by training, evaluation and the live ECU (same code, same numbers).

Streaming design: push() one belt packet every 100 ms (25 ECG + 10 IMU samples); compute() returns the
feature dict for the windows ending now.  Offline code replays recordings packet by packet through the
same object, so offline features == live features.

Filters are causal and keep their state between packets (like on a real ECU):
  ECG  band-pass 0.5-40 Hz + 50 Hz notch     -> morphology, spectrum, R amplitude
  ECG  band-pass 5-15 Hz (Pan-Tompkins)      -> R-peak detection (derivative, square, 150 ms integration)
  ECG  high-pass 40 Hz + 50 Hz notch on raw  -> EMG-like muscle power (seizure)
  IMU  low-pass 0.7 Hz                       -> gravity / posture; acc - gravity = body motion
  IMU  packet means (10 Hz), band-pass 0.1-0.6 Hz over 32 s -> breathing (largest-variance axis)
  EDR  R-amplitude series over 32 s          -> breathing rate from the ECG

Windows: R-peaks on 10 s, ECG shape/spectrum on 4 s, EMG on 2 s, IMU motion on 4 s (+1 s and 10 s), breathing 32 s.
"""
from __future__ import annotations
import collections
import numpy as np
from scipy import signal

ECG_FS, IMU_FS = 250, 100
ECG_BASELINE = 2048
COUNTS_PER_MV = 1100.0 * 4095 / 3.3 / 1000          # AD8232 module gain x ESP32 ADC (see ml/synth.py); calibrate on the real belt
ACC_LSB, GYRO_LSB = 8192.0, 65.5

ECG_BUF_S, IMU_BUF_S, RESP_BUF_S = 10, 10, 32
HF_FLOOR_N = 600              # 60 s of 2-s noise estimates (one per packet)
HF_FLOOR_MAX_MV = 0.10        # never treat more than this as 'sensor noise floor'
FEATURES_VERSION = 4          # bump when the feature code changes: cached feature tables are rebuilt

# Features given to the classifier (order matters: saved with the model).
FEATURE_NAMES = [
    # heart rhythm (from R-peaks)
    "hr_bpm", "rr_cv", "rmssd_ms", "time_since_r_s", "n_beats_4s", "qrs_w_ms", "r_amp_cv", "beat_corr", "alt_det",
    # ECG shape / spectrum (VT/VF organisation)
    "iso_frac", "dom_freq_hz", "spec_conc", "lf_ratio", "ecg_rms_mv",
    # muscle (EMG-like) noise on the ECG
    "hf_rms_mv", "hf_ratio",
    # IMU motion
    "acc_dyn_rms", "acc_dyn_rms_1s", "acc_dyn_max", "jerk_rms", "gyro_rms", "gyro_rms_1s",
    "rhythm_ratio", "rhythm_f_hz", "rhythm_peak", "rhythm_pow", "vib_ratio", "acorr_peak",
    "active_frac", "active_run_s", "still_10s",
    # breathing / posture
    "resp_amp_mg", "resp_amp_10s_mg", "tilt_change_deg",
]


class _Sos:
    """Causal SOS filter that keeps its state across calls (one channel or several columns)."""
    def __init__(self, sos, ncols=None):
        self.sos = sos
        zi = signal.sosfilt_zi(sos)
        self.zi = zi if ncols is None else np.repeat(zi[:, :, None], ncols, axis=2)
        self.started = False

    def __call__(self, x):
        if not self.started:                       # start from steady state at the first sample (no big transient)
            self.zi = self.zi * (x[0] if x.ndim == 1 else x[0][None, None, :]); self.started = True
        y, self.zi = signal.sosfilt(self.sos, x, axis=0, zi=self.zi)
        return y


def _notch_sos(f0, fs, q=30.0):
    b, a = signal.iirnotch(f0, q, fs)
    return signal.tf2sos(b, a)


class FeatureExtractor:
    def __init__(self):
        self.reset()

    def reset(self):
        self.n_pkt = 0                                   # packets pushed (incl. lost ones)
        self.abs_e = 0                                   # absolute ECG sample index of the next sample
        ne, ni, nr = ECG_BUF_S * ECG_FS, IMU_BUF_S * IMU_FS, RESP_BUF_S * 10
        self.raw = np.full(ne, float(ECG_BASELINE)); self.ef = np.zeros(ne); self.eq = np.zeros(ne); self.eh = np.zeros(ne)
        self.lost_e = np.ones(ne, bool)                  # True = no data (start-up or lost packet)
        self.acc = np.zeros((ni, 3)); self.gyr = np.zeros((ni, 3)); self.grav = np.zeros((ni, 3))
        self.acc10 = np.zeros((nr, 3)); self.gyr10 = np.zeros((nr, 3)); self.valid10 = np.zeros(nr, bool)
        self.flags = np.zeros(20, np.uint8); self.lost_pkt = np.ones(20, bool)
        n50 = _notch_sos(50, ECG_FS)
        self.f_ecg = _Sos(np.vstack([signal.butter(2, [0.5, 40], "bandpass", fs=ECG_FS, output="sos"), n50]))
        self.f_qrs = _Sos(signal.butter(2, [5, 15], "bandpass", fs=ECG_FS, output="sos"))
        self.f_hf = _Sos(np.vstack([signal.butter(4, 40, "highpass", fs=ECG_FS, output="sos"), n50]))
        self.f_grav = _Sos(signal.butter(2, 0.7, "lowpass", fs=IMU_FS, output="sos"), ncols=3)
        self.last_r_abs = None                           # absolute index of the last accepted R-peak
        self.typ_peak = None                             # typical QRS energy (adaptive threshold memory)
        self.typ_amp = None                              # typical R amplitude, mV
        self.alt_det = False
        self.r_hist = {}                                 # abs index -> R amplitude (mV) for EDR
        self.posture_ref = None
        self.last_good_e, self.last_good_imu = None, None
        # Wearer's own high-frequency noise floor (> 40 Hz, mV rms): the ESP32 ADC + radio add broadband noise that is
        # not muscle activity. Learned while the wearer is still; muscle-noise features use only the power above it.
        self.hf_hist = collections.deque(maxlen=HF_FLOOR_N)
        self.hf_floor = 0.0
        self.clip_norm_s = 0.0                           # time with the wearer's own normal beats cut by the ADC

    @property
    def seconds(self): return self.n_pkt * 0.1

    # ------------------------------------------------------------------ input
    def push(self, ecg=None, imu=None, flags=0, lost=False):
        """One packet: ecg = 25 ADC counts, imu = 10 x [ax ay az gx gy gz] LSB. lost=True: packet missing."""
        if lost or ecg is None:
            e = np.full(25, self.last_good_e if self.last_good_e is not None else float(ECG_BASELINE))
            m = self.last_good_imu if self.last_good_imu is not None else np.zeros((10, 6))
            flags = 0
        else:
            e = np.asarray(ecg, float); m = np.asarray(imu, float).reshape(10, 6)
            self.last_good_e = e[-1]
        imu_bad = bool(flags & 4) or (not lost and not np.any(m))
        if not lost and ecg is not None:
            if imu_bad and self.last_good_imu is not None:
                m = self.last_good_imu                   # an IMU read error must not look like a 1 g jolt in the windows
            elif not imu_bad:
                self.last_good_imu = np.repeat(m[-1:], 10, 0)
        acc, gyr = m[:, :3] / ACC_LSB, m[:, 3:] / GYRO_LSB
        mv = (e - ECG_BASELINE) / COUNTS_PER_MV
        sh = lambda buf, new: np.concatenate([buf[len(new):], new])
        self.raw = sh(self.raw, e); self.ef = sh(self.ef, self.f_ecg(mv)); self.eq = sh(self.eq, self.f_qrs(mv)); self.eh = sh(self.eh, self.f_hf(mv))
        self.lost_e = sh(self.lost_e, np.full(25, bool(lost)))
        self.acc = sh(self.acc, acc); self.gyr = sh(self.gyr, gyr); self.grav = sh(self.grav, self.f_grav(acc))
        self.acc10 = sh(self.acc10, acc.mean(0, keepdims=True)); self.gyr10 = sh(self.gyr10, gyr.mean(0, keepdims=True)); self.valid10 = sh(self.valid10, np.array([not (lost or imu_bad)]))
        self.flags = sh(self.flags, np.array([flags], np.uint8)); self.lost_pkt = sh(self.lost_pkt, np.array([bool(lost)]))
        self.n_pkt += 1; self.abs_e += 25

    # ------------------------------------------------------------------ R-peaks
    def _rpeaks(self):
        fs, n = ECG_FS, len(self.eq)
        avail = min(n, self.n_pkt * 25)
        x = self.eq[n - avail:]
        if avail < fs: return np.zeros(0, int), np.zeros(0)
        sq = np.diff(x, prepend=x[0]) ** 2
        integ = np.convolve(sq, np.ones(38) / 38, mode="same")
        hi = np.percentile(integ, 99)
        ref = hi if self.typ_peak is None else min(hi, self.typ_peak * 1.5)
        thr = max(0.25 * ref, 0.05 * self.typ_peak if self.typ_peak else 0.0, 1e-7)   # floor: never chase pure noise
        pk, pr = signal.find_peaks(integ, height=thr, distance=int(0.2 * fs))
        pk = pk[~self.lost_e[n - avail:][pk]]
        if len(pk) == 0: return np.zeros(0, int), np.zeros(0)
        # refine on the 0.5-40 Hz signal: largest deviation from the local median within -100..+60 ms
        ef = self.ef[n - avail:]; rs, amps = [], []
        for p in pk:
            a, b = max(0, p - 25), min(len(ef), p + 15)
            seg = ef[a:b]; med = np.median(ef[max(0, p - 75):min(len(ef), p + 75)])
            j = int(np.argmax(np.abs(seg - med))); rs.append(a + j); amps.append(abs(seg[j] - med))
        rs, amps = np.array(rs), np.array(amps)
        h = integ[pk]
        noisy = self._hf_excess(np.std(self.eh[-2 * fs:])) > 0.05 * (np.std(self.ef[-2 * fs:]) + 1e-9)   # muscle-noise dominated ECG
        regular = len(rs) >= 4 and np.std(np.diff(rs)) < 0.25 * np.mean(np.diff(rs))      # a real rhythm, not artefact spikes
        # Search-back (Pan-Tompkins): if a beat is overdue, look again after the last beat with a threshold set by
        # that segment only (a big motion artefact earlier in the window must not hide the next real beats).
        if self.typ_amp is not None and len(rs):
            rr_med = np.median(np.diff(rs)) if len(rs) >= 3 else fs
            last = int(rs[-1]); gap = len(integ) - last
            if gap > max(1.2 * fs, 1.66 * rr_med):
                seg = integ[last + int(0.2 * fs):]
                if len(seg) > int(0.3 * fs):
                    p2, _ = signal.find_peaks(seg, height=0.3 * np.percentile(seg, 99.5), distance=int(0.3 * fs))
                    add_r, add_a = [], []
                    for q in p2 + last + int(0.2 * fs):
                        if self.lost_e[n - avail:][q]: continue
                        a0, b0 = max(0, q - 25), min(len(ef), q + 15)
                        sg = ef[a0:b0]; med = np.median(ef[max(0, q - 75):min(len(ef), q + 75)])
                        j = int(np.argmax(np.abs(sg - med))); amp = abs(sg[j] - med)
                        if amp >= 0.35 * self.typ_amp: add_r.append(a0 + j); add_a.append(amp)
                    if add_r:
                        rs = np.concatenate([rs, add_r]); amps = np.concatenate([amps, add_a])
        if len(pk) >= 3 and not noisy and regular:      # learn the threshold only from clean, regular beats
            med_h = float(np.median(h))
            self.typ_peak = med_h if self.typ_peak is None else 0.9 * self.typ_peak + 0.1 * med_h
            self.typ_amp = float(np.median(amps)) if self.typ_amp is None else 0.9 * self.typ_amp + 0.1 * float(np.median(amps))
        rs, amps = rs + (n - avail), amps
        # Detector B (ventricular complexes): wide VT/VF complexes have little 5-15 Hz energy and are missed above.
        # If the last 4 s contain < 2 QRS but large organised deflections (> 40% of the usual R amplitude), use them.
        self.alt_det = False
        if self.typ_amp is not None and avail >= 4 * fs:
            t4 = n - 4 * fs
            if np.sum(rs >= t4) < 2:
                tail = self.ef[t4:]; dev = np.abs(tail - np.median(tail))
                hb = max(0.4 * self.typ_amp, 0.4 * np.percentile(dev, 99))
                pb, _ = signal.find_peaks(dev, height=hb, distance=int(0.2 * fs))
                pb = pb[~self.lost_e[t4:][pb]]
                if len(pb) >= 4:
                    keep = rs < t4
                    rs = np.concatenate([rs[keep], pb + t4]); amps = np.concatenate([amps[keep], dev[pb]]); self.alt_det = True
        return rs, amps

    # ------------------------------------------------------------------ features
    def compute(self) -> dict:
        f = {}
        fs = ECG_FS; n = len(self.ef)
        rs, amps = self._rpeaks()
        f["alt_det"] = float(self.alt_det)
        abs0 = self.abs_e - n                                # absolute index of buffer start
        r_abs = rs + abs0
        if len(r_abs):
            if self.last_r_abs is None or r_abs[-1] > self.last_r_abs: self.last_r_abs = int(r_abs[-1])
            for ra, am in zip(r_abs, amps):
                if not any(abs(ra - k) < 6 for k in self.r_hist): self.r_hist[int(ra)] = float(am)
        self.r_hist = {k: v for k, v in self.r_hist.items() if k > self.abs_e - RESP_BUF_S * fs}
        t_end = self.abs_e
        rr = np.diff(rs) / fs
        r8 = rr[rs[1:] >= n - 8 * fs] if len(rr) else rr
        r5 = rr[rs[1:] >= n - 5 * fs] if len(rr) else rr
        rl = r5[-6:]                                       # HR = last (up to) 6 RR intervals of the last 5 s
        f["hr_bpm"] = float(60 / np.median(rl)) if len(rl) >= 2 else 0.0
        f["rr_cv"] = float(np.std(r8) / np.mean(r8)) if len(r8) >= 3 else 0.0
        f["rmssd_ms"] = float(np.sqrt(np.mean(np.diff(r8) ** 2)) * 1000) if len(r8) >= 3 else 0.0
        warm_s = min(self.n_pkt * 0.1, 30.0)
        f["time_since_r_s"] = min((t_end - self.last_r_abs) / fs, 30.0) if self.last_r_abs is not None else warm_s
        f["n_beats_4s"] = int(np.sum(rs >= n - 4 * fs))
        if f["time_since_r_s"] > max(2.5, 2.5 * (np.median(rl) if len(rl) else 1.0)): f["hr_bpm"] = 0.0
        # beat-to-beat consistency: mean correlation of each beat (+-120 ms) with the median beat of the last 4 s.
        # Real beats (sinus or monomorphic VT) look alike (> 0.8); artefact "beats" do not.
        segs = [self.ef[r - 30:r + 30] for r in rs if n - 4 * fs <= r < n - 30 and r >= 30]
        if len(segs) >= 3:
            S = np.array(segs); S = S - S.mean(1, keepdims=True); S /= (np.linalg.norm(S, axis=1, keepdims=True) + 1e-12)
            tpl = np.median(S, 0); tpl /= (np.linalg.norm(tpl) + 1e-12)
            f["beat_corr"] = float(np.mean(S @ tpl))
        else:
            f["beat_corr"] = 0.0
        # QRS width proxy: width (ms) where |x - local median| > 30% of the R amplitude
        ws, ra5 = [], []
        for r, a in zip(rs, amps):
            if r < n - 5 * fs or r < 40 or r > n - 40 or a <= 0: continue
            seg = self.ef[r - 40:r + 40]; med = np.median(self.ef[max(0, r - 75):min(n, r + 75)])
            above = np.abs(seg - med) > 0.3 * a
            i0 = 40; j0 = 40
            while i0 > 0 and above[i0 - 1]: i0 -= 1
            while j0 < 79 and above[j0 + 1]: j0 += 1
            ws.append((j0 - i0 + 1) / fs * 1000); ra5.append(a)
        f["qrs_w_ms"] = float(np.median(ws)) if ws else 0.0
        f["r_amp_cv"] = float(np.std(ra5) / np.mean(ra5)) if len(ra5) >= 3 else 0.0
        # ECG shape and spectrum on the last 4 s
        x4 = self.ef[-4 * fs:]
        lo, hi = np.percentile(x4, 2), np.percentile(x4, 98)
        f["iso_frac"] = float(np.mean(np.abs(x4 - np.median(x4)) < 0.1 * max(hi - lo, 1e-6)))
        spec = np.abs(np.fft.rfft((x4 - x4.mean()) * np.hanning(len(x4)))) ** 2
        fr = np.fft.rfftfreq(len(x4), 1 / fs)
        band = (fr >= 1) & (fr <= 40); tot = spec[band].sum() + 1e-12
        sb = (fr >= 1) & (fr <= 12); dom = fr[sb][np.argmax(spec[sb])]
        f["dom_freq_hz"] = float(dom)
        f["spec_conc"] = float(spec[(fr >= dom - 0.75) & (fr <= dom + 0.75)].sum() / tot)
        f["lf_ratio"] = float(spec[(fr >= 2) & (fr <= 9)].sum() / tot)
        f["ecg_rms_mv"] = float(np.std(x4))
        h2 = self.eh[-2 * fs:]; e2 = self.ef[-2 * fs:]
        hf_raw = float(np.std(h2))
        f["hf_rms_mv"] = self._hf_excess(hf_raw)                         # muscle noise above the wearer's sensor floor
        f["hf_ratio"] = float(f["hf_rms_mv"] / (np.std(e2) + 1e-6))
        # ---- IMU
        ni = IMU_FS
        dyn = self.acc - self.grav
        dmag = np.linalg.norm(dyn, axis=1)
        d4, d1 = dyn[-4 * ni:], dyn[-ni:]
        f["acc_dyn_rms"] = float(np.sqrt(np.mean(np.sum(d4 ** 2, 1))))
        f["acc_dyn_rms_1s"] = float(np.sqrt(np.mean(np.sum(d1 ** 2, 1))))
        f["acc_dyn_max"] = float(dmag[-4 * ni:].max())
        f["jerk_rms"] = float(np.sqrt(np.mean(np.sum((np.diff(self.acc[-4 * ni:], axis=0) * ni) ** 2, 1))))
        g4 = self.gyr[-4 * ni:]; g4 = g4 - np.median(self.gyr, 0)
        f["gyro_rms"] = float(np.sqrt(np.mean(np.sum(g4 ** 2, 1))))
        f["gyro_rms_1s"] = float(np.sqrt(np.mean(np.sum(g4[-ni:] ** 2, 1))))
        sp = sum(np.abs(np.fft.rfft((d4[:, k] - d4[:, k].mean()) * np.hanning(len(d4)))) ** 2 for k in range(3))
        fi = np.fft.rfftfreq(len(d4), 1 / ni)
        tot_i = sp[(fi >= 0.5) & (fi <= 25)].sum() + 1e-12
        rb = (fi >= 2) & (fi <= 7)
        f["rhythm_ratio"] = float(sp[rb].sum() / tot_i)
        f["rhythm_f_hz"] = float(fi[rb][np.argmax(sp[rb])])
        f["rhythm_peak"] = float(sp[rb].max() / (np.mean(sp[rb]) + 1e-12))
        f["rhythm_pow"] = float(np.log10(sp[rb].sum() / len(d4) ** 2 + 1e-9))
        f["vib_ratio"] = float(sp[(fi >= 8) & (fi <= 25)].sum() / tot_i)
        m = dmag[-4 * ni:] - dmag[-4 * ni:].mean()
        ac = np.correlate(m, m, "full")[len(m) - 1:]; ac = ac / (ac[0] + 1e-12)
        f["acorr_peak"] = float(ac[14:51].max())                          # lags 0.14-0.5 s = 2-7 Hz
        sub = np.sqrt(np.mean(dmag[-10 * ni:].reshape(40, 25) ** 2, 1))   # 0.25 s blocks over 10 s
        act = sub > 0.05
        f["active_frac"] = float(act[-16:].mean())
        run = 0
        for v in act[::-1]:
            if v: run += 1
            elif run and v == 0: break
        f["active_run_s"] = run * 0.25
        f["still_10s"] = float(np.sqrt(np.mean(dmag[-10 * ni:] ** 2)))
        # ---- breathing from the IMU (10 Hz packet means, 32 s). Two candidates: accelerometer (chest tilt seen
        # through gravity) and gyroscope integrated to an angle (insensitive to car accelerations). Keep the cleaner.
        nv = int(self.valid10.sum())
        if nv >= 150:
            sos = signal.butter(2, [0.1, 0.6], "bandpass", fs=10, output="sos")
            best = None
            for name, src in (("acc", self.acc10 * 1000.0), ("gyr", np.cumsum(self.gyr10 - np.median(self.gyr10, 0), 0) * 0.1 * 17.45)):
                bp = signal.sosfiltfilt(sos, src - src.mean(0), axis=0)          # mg, or deg->mg-equivalent (1 deg ~ 17.45 mg)
                _, _, vt = np.linalg.svd(bp[-300:] - bp[-300:].mean(0), full_matrices=False)
                pc = bp @ vt[0]
                spr = np.abs(np.fft.rfft(pc[-300:] * np.hanning(300), 1024)) ** 2; frr = np.fft.rfftfreq(1024, 0.1)
                rb2 = (frr >= 0.1) & (frr <= 0.6)
                q = float(spr[rb2][np.argmax(spr[rb2]) - 3:np.argmax(spr[rb2]) + 4].sum() / (spr[(frr >= 0.05) & (frr <= 1.0)].sum() + 1e-12))
                cand = (q, float(frr[rb2][np.argmax(spr[rb2])] * 60), float(np.std(pc[-300:])), float(np.std(pc[-100:])))
                if best is None or cand[0] > best[0]: best = cand
            f["resp_amp_mg"], f["resp_amp_10s_mg"] = best[2], best[3]
            self._resp_imu = (best[1], best[0])
        else:
            f["resp_amp_mg"] = f["resp_amp_10s_mg"] = 0.0; self._resp_imu = (0.0, 0.0)
        # posture: tilt of gravity vs a slow reference (slump detection)
        gn = float(np.linalg.norm(self.grav[-1]))
        if gn > 0.3 and np.isfinite(gn):                         # IMU error sends zeros: keep the last valid posture
            gv = self.grav[-1] / gn
            if self.posture_ref is None: self.posture_ref = gv
            f["tilt_change_deg"] = float(np.degrees(np.arccos(np.clip(gv @ self.posture_ref, -1, 1))))
            if f["acc_dyn_rms"] < 0.03:
                ref = 0.995 * self.posture_ref + 0.005 * gv
                self.posture_ref = ref / max(float(np.linalg.norm(ref)), 1e-6)
        else:
            f["tilt_change_deg"] = 0.0
        # ---- auxiliary values (not ML features): quality, breathing rate, display
        f.update(self._aux(rs, amps))
        self._learn_hf_floor(hf_raw, f)
        f["hf_raw_mv"], f["hf_floor_mv"] = hf_raw, self.hf_floor
        # Wearer whose NORMAL beats already reach the ADC rail (big ECG for this electrode placement): their QRS shape
        # is unreliable whenever clipping is present (ecu/rules.py Q1).
        if f["q_clip_4s"] > 0.002 and f["beat_corr"] >= 0.85 and self.typ_amp is not None:
            self.clip_norm_s += 0.1
        f["clip_prone"] = float(self.clip_norm_s >= 2.0)
        return f

    def _hf_excess(self, hf_raw):
        """Part of the > 40 Hz ECG noise above the wearer's learned sensor floor (quadrature subtraction)."""
        return float(np.sqrt(max(0.0, hf_raw ** 2 - self.hf_floor ** 2)))

    def _learn_hf_floor(self, hf_raw, f):
        """Learn only from still, valid, unclipped ECG: muscle bursts (talking, seizure) come with movement or are
        short, so the median over 60 s of still time stays at the sensor noise."""
        fs = ECG_FS
        if (self.n_pkt < 30 or self.lost_e[-2 * fs:].any() or f["q_sat_run_s"] > 0.1 or f["q_flat"] or f["q_leads_off"] > 0
                or f["acc_dyn_rms_1s"] > 0.05 or not np.isfinite(hf_raw)):
            return
        self.hf_hist.append(hf_raw)
        if len(self.hf_hist) >= 10:
            self.hf_floor = min(1.05 * float(np.median(self.hf_hist)), HF_FLOOR_MAX_MV)

    def _aux(self, rs, amps):
        a = {}
        e1 = self.raw[-ECG_FS:][~self.lost_e[-ECG_FS:]]
        a["q_leads_off"] = float(np.mean(self.flags[-10:] & 1 > 0))
        a["q_imu_error"] = bool(self.flags[-1] & 4) or not np.any(self.acc[-10:])
        a["q_flat"] = bool(len(e1) > 50 and (np.std(e1) < 3.0 or np.mean(np.abs(np.diff(e1)) < 0.5) > 0.9))
        at = (e1 <= 3) | (e1 >= 4092)
        a["q_sat"] = float(np.mean(at)) if len(e1) else 0.0
        # longest stay at an ADC rail (s): a saturated/disconnected input stays there; a large VT/VF only clips its peaks
        run = best = 0
        for v in at:
            run = run + 1 if v else 0; best = max(best, run)
        a["q_sat_run_s"] = best / ECG_FS
        e4 = self.raw[-4 * ECG_FS:][~self.lost_e[-4 * ECG_FS:]]
        a["q_clip_4s"] = float(np.mean((e4 <= 3) | (e4 >= 4092))) if len(e4) else 0.0   # R tops cut by the ADC: shape unreliable
        a["q_lost_1s"] = float(self.lost_pkt[-10:].mean())
        # breathing rate: IMU unless motion makes it unreliable, else EDR
        rate_imu, q_imu = self._resp_imu
        rate_edr, q_edr = self._edr_rate()
        a["resp_rate_imu"], a["resp_q_imu"], a["resp_rate_edr"], a["resp_q_edr"] = rate_imu, q_imu, rate_edr, q_edr
        a["resp_rpm"] = rate_imu if q_imu >= q_edr else rate_edr
        a["r_peaks_s"] = (rs - len(self.ef)) / ECG_FS                  # R-peak times relative to now (for plots)
        a["warm_s"] = self.seconds
        a["seen_beats"] = self.typ_amp is not None
        return a

    def _edr_rate(self):
        if len(self.r_hist) < 12: return 0.0, 0.0
        ks = np.array(sorted(self.r_hist)); v = np.array([self.r_hist[k] for k in ks])
        t = (ks - self.abs_e) / ECG_FS
        if t[0] > -20: return 0.0, 0.0
        tg = np.arange(t[0], t[-1], 0.25)
        y = np.interp(tg, t, v); y = signal.detrend(y)
        spr = np.abs(np.fft.rfft(y * np.hanning(len(y)), 512)) ** 2; fr = np.fft.rfftfreq(512, 0.25)
        b = (fr >= 0.1) & (fr <= 0.6)
        return float(fr[b][np.argmax(spr[b])] * 60), float(spr[b].max() / (spr[b].sum() + 1e-12))


def vector(f: dict) -> np.ndarray:
    """Feature dict -> vector in FEATURE_NAMES order."""
    return np.array([f[k] for k in FEATURE_NAMES], dtype=float)
