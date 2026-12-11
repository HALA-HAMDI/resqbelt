"""Event injection: mixes a medical event INTO the live belt stream (real or fake belt), so cardiac arrest and
seizures can be demonstrated safely on a healthy person wearing the belt.

    inj = Injector()
    inj.start("seizure", 30)        # or pause, vt, vf, leads_off, flatline, packet_loss, imu_error
    sample = inj.apply(sample)      # every packet, before MedicalEcu.feed(); returns None for a dropped packet

How each event is mixed with the real signals:
  pause       ECG replaced by a flat line + noise (real VFDB asystole if data/segments exists); IMU = real + slump
  vt, vf      ECG replaced by a VT / VF segment (real VFDB/CUDB if available, else the synthetic model),
              rescaled to the wearer's own R amplitude and baseline; 0.2 s cross-fade; IMU = real (+ slump for VF)
  seizure     real ECG + seizure muscle (EMG) and electrode-motion noise; real IMU + seizure jerks (UEA Epilepsy
              motion if available, else the synthetic 2-7 Hz clonic model). The heart rate stays the wearer's own.
  faults      leads-off flag + railed ECG, flat ECG, dropped packets, IMU error flag
The event parts come from ml/synth.py with a "quiet donor" (no heartbeat, no road, no posture sway), so only
the event components are added.
"""
from __future__ import annotations
import copy, dataclasses, pathlib
import numpy as np
from ml.synth import make_episode, Subject, ADC_BASELINE, COUNTS_PER_MV

ROOT = pathlib.Path(__file__).resolve().parent.parent
SEIZURE_EMG_GAIN = 1.5   # muscle noise added to the wearer's own ECG, relative to their R amplitude
KINDS = ("seizure", "pause", "vt", "vf", "leads_off", "flatline", "packet_loss", "imu_error")
DEFAULT_S = {"seizure": 40, "pause": 12, "vt": 20, "vf": 20, "leads_off": 5, "flatline": 4, "packet_loss": 1.5, "imu_error": 4}
PRE = 8.0       # donor lead-in (s) so filters settle; the event starts at PRE


class Injector:
    def __init__(self, seed=0, use_datasets=True):
        self.seed, self.kind, self.i, self.n = seed, None, 0, 0
        self.live_ecg = np.full(1000, float(ADC_BASELINE))     # last 4 s of the wearer's real ECG (for scaling)
        self.real = None
        seg = ROOT / "data" / "segments"
        if use_datasets and seg.exists():
            from ml.datasets.real_sources import RealSources
            self.real = RealSources(seg, split="test")

    @property
    def active(self): return self.kind is not None

    @property
    def status(self): return f"{self.kind} {self.i / 10:.1f}/{self.n / 10:.0f} s" if self.kind else "none"

    def start(self, kind, seconds=None):
        if kind not in KINDS: raise ValueError(f"unknown event '{kind}' (use: {', '.join(KINDS)})")
        self.kind = None                                   # prepare everything first, activate last (thread-safe)
        self.seed += 1
        d = float(seconds or DEFAULT_S[kind]); n = int(round(d * 10)); self.n = n
        if kind in ("seizure", "pause", "vt", "vf"):
            donor = dataclasses.replace(Subject.random(self.seed), r_mv=1e-4, t_mv=0.0, noise_mv=0.0, mains_mv=0.0, vib_g=0.0, resp_tilt_deg=0.0)
            ep = make_episode(f"normal:{PRE},{kind}:{d},normal:1", donor, seed=self.seed, real=None)
            k0 = int(PRE * 10)
            self.d_ecg = ep.ecg.astype(float).reshape(-1, 25)[k0:k0 + self.n] - ADC_BASELINE
            imu = ep.imu.astype(float).reshape(-1, 10, 6)
            self.d_imu = imu[k0:k0 + self.n] - imu[k0 - 10:k0].reshape(-1, 6).mean(0)      # motion relative to rest
            if kind in ("vt", "vf", "pause"):                                                # full ECG replacement
                rng = np.random.default_rng(self.seed); n_e = self.n * 25
                seg = None
                if self.real is not None:
                    seg = self.real._chunk({"vt": "ecg_vt", "vf": "ecg_vf", "pause": "ecg_asys"}[kind], n_e, rng)
                if seg is None:
                    full = make_episode(f"normal:{PRE},{kind}:{d},normal:1", dataclasses.replace(Subject.random(self.seed), mains_mv=0.0), seed=self.seed)
                    seg = (full.ecg.astype(float)[k0 * 25:k0 * 25 + n_e] - ADC_BASELINE) / COUNTS_PER_MV
                    self.src = "synthetic model"
                else:
                    self.src = "dataset segment"
                if kind == "pause":                     # flat line + small noise, in units of the wearer's R amplitude
                    self.repl = 0.03 * seg / (np.percentile(np.abs(seg), 99.5) + 1e-9) + rng.normal(0, 0.012, n_e)
                else:                                    # normalised so its largest deflections = 90 % of the wearer's R
                    self.repl = 0.9 * seg / (np.percentile(np.abs(seg - np.median(seg)), 99.5) + 1e-9)
            else:
                self.src = "UEA motion + EMG model" if (self.real is not None and self.real.has_seizure) else "synthetic model"
        else:
            self.src = "fault"
        self.i, self.n = 0, n
        self.kind = kind
        return self.src

    def stop(self):
        self.kind = None

    def _amp(self, limit=True):
        x = self.live_ecg; med = np.median(x)
        amp = max(np.percentile(np.abs(x - med), 99.5), 150.0)
        # a wearer whose R tops reach the ADC rail: keep an injected (replacement) rhythm inside the ADC range
        return (min(amp, 0.75 * min(4095.0 - med, med)) if limit else amp), med

    def apply(self, s):
        """Return a modified copy of BeltSample s (or None = packet dropped)."""
        if s is not None and not self.active:
            self.live_ecg = np.concatenate([self.live_ecg[25:], np.asarray(s.ecg, float)])
        if not self.active or s is None: return s
        k, i = self.kind, self.i; self.i += 1
        if self.i >= self.n: self.kind = None
        out = copy.copy(s)
        ecg = np.asarray(s.ecg, float); imu = np.asarray(s.imu, float)
        if k == "packet_loss": return None
        if k == "leads_off": out.flags |= 1; ecg = 4095 - np.abs(np.random.default_rng(i).normal(0, 3, 25))
        elif k == "flatline": ecg = np.zeros(25)
        elif k == "imu_error": out.flags |= 4; imu = np.zeros_like(imu)
        else:
            amp, med = self._amp(limit=(k != "seizure"))
            imu = imu + self.d_imu[i]
            if k == "seizure":
                ecg = ecg + self.d_ecg[i] * (SEIZURE_EMG_GAIN * amp / COUNTS_PER_MV)        # EMG scaled to wearer
            else:
                rep = med + self.repl[i * 25:(i + 1) * 25] * amp
                w = np.clip((np.arange(25) + i * 25) / 50.0, 0, 1) if i < 2 else (np.clip((self.n * 25 - (i * 25 + np.arange(25))) / 50.0, 0, 1) if i >= self.n - 2 else 1.0)
                ecg = (1 - w) * ecg + w * rep
        out.ecg = np.clip(np.round(ecg), 0, 4095).astype(int).tolist()
        out.imu = np.clip(np.round(imu), -32768, 32767).astype(int).tolist()
        return out
