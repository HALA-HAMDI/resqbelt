"""Medical ECU pipeline: BeltSample (every 100 ms) -> features -> model + medical rules -> driver-state machine.

    ecu = MedicalEcu()                     # loads ml/models/medical_model.joblib if present (else rules only)
    a = ecu.feed(sample)                   # sample = common.belt_crypto.BeltSample, or None = no packet this 100 ms
    msg = ecu.to_msg(a)                    # common.protocol.MedicalStateMsg for CAN 0x080

Same code offline (ml/evaluate.py) and live (tools/ecu_live.py).
"""
from __future__ import annotations
import json, os, pathlib, time
os.environ.setdefault("OMP_NUM_THREADS", "1")          # see Model: single-row prediction is fastest on one thread
from dataclasses import dataclass, field
import numpy as np
from common import protocol as P
from ml.features import FeatureExtractor, FEATURE_NAMES, vector
from ecu import rules
from ecu.state_machine import DriverStateMachine

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_MODEL = ROOT / "ml" / "models" / "medical_model.joblib"


@dataclass
class Assessment:
    state: int
    event_class: int
    confidence: int
    hr_bpm: int
    resp_rpm: int
    sensor_ok: bool
    reason: str
    probs: dict = field(default_factory=dict)
    t_s: float = 0.0               # ECU time (packets x 100 ms)
    proc_ms: float = 0.0           # processing time of this update
    features: dict = field(default_factory=dict)

    @property
    def state_name(self): return P.DriverState(self.state).name

    @property
    def class_name(self): return P.EventClass(self.event_class).name


class Model:
    """Exported classifier (joblib) + its metadata (feature list must match ml.features.FEATURE_NAMES)."""
    def __init__(self, path):
        import joblib
        from threadpoolctl import threadpool_limits
        d = joblib.load(path)
        # one row every 100 ms: OpenMP threads only add overhead, and stall for seconds when the CPU is busy.
        # (must be applied AFTER loading: threadpoolctl only limits libraries that are already loaded)
        self._limits = threadpool_limits(limits=1, user_api="openmp")
        self.clf, self.features, self.classes, self.version = d["model"], d["features"], d["classes"], d.get("version", "?")
        missing = [k for k in self.features if k not in FEATURE_NAMES]
        if missing: raise ValueError(f"model expects unknown features {missing}; retrain with python ml/train.py")
        self.idx = [FEATURE_NAMES.index(k) for k in self.features]

    def proba(self, fvec):
        p = self.clf.predict_proba(fvec[self.idx][None, :])[0]
        return {c: float(v) for c, v in zip(self.classes, p)}


class MedicalEcu:
    def __init__(self, model_path=DEFAULT_MODEL, use_model=True, hands=P.HandsOn.ON, smooth=3, ml_only=False):
        self.fx, self.sm = FeatureExtractor(), DriverStateMachine()
        self.model = None
        if use_model and model_path and pathlib.Path(model_path).exists():
            self.model = Model(model_path)
        self.hands, self.last_seq, self.lost_ms, self.t = hands, None, 1e9, 0.0
        self.hist, self.smooth = [], smooth
        self.hr_disp, self.resp_disp = 0.0, 0.0
        self.ml_only = ml_only
        self.ecg_clean_s = self.imu_clean_s = 0.0
        self.grace_s = 0.0          # > 0 after a service reset: old medical evidence still in the windows is ignored

    def service_reset(self, grace_s=10.0):
        """Demo / service reset (operator key R): restart the driver-state machine at NORMAL and ignore, for grace_s,
        the medical evidence that is still inside the 10 s analysis windows (e.g. a simulated seizure that was just
        stopped). Sensor faults are still reported during the grace time."""
        self.sm, self.hist, self.grace_s = DriverStateMachine(), [], float(grace_s)

    def end_grace(self):
        """A new event is injected: detect it at once."""
        self.grace_s = 0.0

    @property
    def mode(self): return f"model {self.model.version} + rules" if self.model else "rules only (no model file)"

    def feed(self, sample) -> Assessment:
        t0 = time.perf_counter()
        if sample is None:
            self.fx.push(lost=True); self.lost_ms += 100
        else:
            if self.last_seq is not None and 1 < sample.seq - self.last_seq <= 50:     # missed packets: keep the timeline
                for _ in range(sample.seq - self.last_seq - 1): self.fx.push(lost=True)
            self.last_seq = sample.seq
            self.fx.push(sample.ecg, sample.imu, sample.flags)
            self.lost_ms = 0.0
        self.t += 0.1
        return self._assess(t0)

    def _assess(self, t0) -> Assessment:
        f = self.fx.compute()
        probs = None
        if self.model is not None:
            p = self.model.proba(vector(f))
            self.hist = (self.hist + [p])[-self.smooth:]                      # average over the last 0.3 s
            probs = {c: float(np.mean([h[c] for h in self.hist])) for c in p}
        f["ecg_clean_s"], f["imu_clean_s"] = self.ecg_clean_s, self.imu_clean_s
        ev = rules.evaluate(f, probs, self.lost_ms, ml_only=self.ml_only)
        if self.grace_s > 0:                                                  # after a service reset (see service_reset)
            self.grace_s = max(0.0, self.grace_s - 0.1)
            ev.cardiac, ev.cardiac_conf, ev.cardiac_severe, ev.seizure, ev.apnea = "", 0.0, False, 0.0, False
            ev.reasons[:] = [f"service reset: analysis windows refreshing ({self.grace_s:.0f} s)"]
        if not ev.ecg_ok:                                                      # restart the pause clock after an ECG fault
            self.fx.last_r_abs = self.fx.abs_e
        # windows still contain the faulty signal for a few seconds after a fault: count clean time
        self.ecg_clean_s = self.ecg_clean_s + 0.1 if (ev.ecg_ok or ev.recovering_ecg) else 0.0
        self.imu_clean_s = self.imu_clean_s + 0.1 if (ev.imu_ok or ev.recovering_imu) else 0.0
        out = self.sm.step(ev)
        hr = f["hr_bpm"] if ev.ecg_ok else 0.0
        self.hr_disp = hr if (hr == 0 or self.hr_disp == 0) else 0.7 * self.hr_disp + 0.3 * hr
        resp = f["resp_rpm"] if (ev.imu_ok or ev.ecg_ok) else 0.0
        self.resp_disp = resp
        return Assessment(out.state, out.event_class, out.confidence, int(np.clip(round(self.hr_disp), 0, 255)),
                          int(np.clip(round(resp), 0, 255)), out.sensor_ok, out.reason, probs or {}, round(self.t, 1),
                          (time.perf_counter() - t0) * 1000, f)

    def to_msg(self, a: Assessment) -> P.MedicalStateMsg:
        return P.MedicalStateMsg(state=a.state, event_class=a.event_class, confidence_pct=max(0, min(100, a.confidence)),
                                 hands=int(self.hands), sensor_ok=int(a.sensor_ok), hr_bpm=a.hr_bpm, resp_rpm=a.resp_rpm)
