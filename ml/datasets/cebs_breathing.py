#!/usr/bin/env python3
"""Validate the ECU breathing estimate on PhysioNet CEBS (ECG + reference respiration + chest SCG).

    python ml/datasets/download.py --only cebsdb
    python ml/datasets/cebs_breathing.py          # -> ml/results/cebs_breathing.csv

For each record: the ECG (lead II) is resampled to 250 Hz and scaled to belt ADC counts, then replayed through the
SAME FeatureExtractor as the live ECU (the IMU is fed as 'still', so the EDR path is what is tested). The reference
rate is the spectral peak of the respiration channel over the same 32 s window. Reported: mean absolute error
(breaths/min) and the share of windows within 3 breaths/min.
"""
import pathlib, sys, warnings
import numpy as np
from scipy import signal
ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from ml.features import FeatureExtractor, COUNTS_PER_MV, ECG_BASELINE

RAW, RES = ROOT / "data" / "raw" / "cebsdb", ROOT / "ml" / "results"


def ref_rate(resp, fs):
    x = signal.detrend(resp); x = signal.sosfiltfilt(signal.butter(2, [0.08, 0.7], "bandpass", fs=fs, output="sos"), x)
    f, p = signal.welch(x, fs, nperseg=min(len(x), int(fs * 32)), nfft=int(fs * 128))
    b = (f >= 0.1) & (f <= 0.6)
    return float(f[b][np.argmax(p[b])] * 60)


def run_record(path):
    import wfdb
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        r = wfdb.rdrecord(str(path))
    names = [n.upper() for n in r.sig_name]
    ie = next((i for i, n in enumerate(names) if n in ("II", "ECG II", "ECG2")), 0)
    ir = next((i for i, n in enumerate(names) if "RESP" in n), None)
    if ir is None: return []
    fs = int(r.fs)
    ecg = signal.resample_poly(np.nan_to_num(r.p_signal[:, ie]), 250, fs)
    resp = signal.resample_poly(np.nan_to_num(r.p_signal[:, ir]), 10, fs)
    counts = np.clip(np.round(ECG_BASELINE + (ecg - np.median(ecg)) * COUNTS_PER_MV), 0, 4095)
    still = np.tile([0, 0, 8192, 0, 0, 0], (10, 1))                      # IMU: 1 g, no motion
    fx, out = FeatureExtractor(), []
    for k in range(len(counts) // 25):
        fx.push(counts[k * 25:(k + 1) * 25], still, 0)
        if k >= 350 and k % 50 == 0:                                     # every 5 s once 35 s are buffered
            f = fx.compute()
            ref = ref_rate(resp[max(0, k - 320):k], 10)
            out.append((path.stem, k / 10, ref, f["resp_rate_edr"], f["resp_q_edr"]))
        elif k % 10 == 0:
            fx.compute()
    return out


def main():
    recs = sorted({p.with_suffix("") for p in RAW.glob("*.hea")}) if RAW.exists() else []
    if not recs: sys.exit("no CEBS records: python ml/datasets/download.py --only cebsdb")
    rows = [r for p in recs for r in run_record(p)]
    if not rows: sys.exit("no respiration channel found")
    err = np.array([abs(r[3] - r[2]) for r in rows])
    RES.mkdir(parents=True, exist_ok=True)
    (RES / "cebs_breathing.csv").write_text("record,t_s,ref_rpm,edr_rpm,edr_quality\n" + "".join(f"{a},{b:.1f},{c:.1f},{d:.1f},{e:.2f}\n" for a, b, c, d, e in rows))
    print(f"{len(recs)} records, {len(rows)} windows: EDR breathing-rate MAE {err.mean():.2f} /min, within 3 /min {100 * np.mean(err <= 3):.0f} %")


if __name__ == "__main__":
    main()
