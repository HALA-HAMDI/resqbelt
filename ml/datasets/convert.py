#!/usr/bin/env python3
"""Convert the raw datasets (data/raw/) into labelled segments at the belt rates (data/segments/*.npz).

  ecg_normal.npz   60 s normal-sinus chunks (NSRDB, MIT-BIH rhythm "(N" with only N beats), mV @ 250 Hz + R-peaks
  ecg_vt.npz       ventricular tachycardia episodes (VFDB "(VT", MIT-BIH "(VT")         mV @ 250 Hz
  ecg_vf.npz       ventricular flutter/fibrillation (VFDB "(VFL" "(VF", CUDB "[" ... "]")
  ecg_asys.npz     asystole (VFDB "(ASYS")
  noise.npz        NSTDB electrode motion "em" and muscle "ma" noise, mV @ 250 Hz
  seizure_acc.npz  UEA Epilepsy: seizure-mimicking (label EPILEPSY) and other activities, 3-axis @ 100 Hz

Every segment keeps its record id so train/test can be split by record (no leakage).
The ADC scaling to ESP32/AD8232 counts is done later by ml/synth.py (same front end as the synthetic data).
"""
import pathlib, sys
import numpy as np
from scipy import signal

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
RAW, OUT = ROOT / "data" / "raw", ROOT / "data" / "segments"
FS = 250


def resample(x, fs):
    from fractions import Fraction
    fr = Fraction(FS, int(round(fs))).limit_denominator(1000)
    return signal.resample_poly(x, fr.numerator, fr.denominator, axis=0)


def _rd(path):
    """rdrecord/rdann work in wfdb 4.x and 5.x (5.x marks them deprecated; the new API has another signature)."""
    import warnings, wfdb
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        return wfdb.rdrecord(path)


def _ann(path):
    import warnings, wfdb
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)
        return wfdb.rdann(path, "atr")


def records(db):
    d = RAW / db
    return sorted({p.stem for p in d.glob("*.hea")}) if d.exists() else []


def rhythm_segments(ann):
    """[(label, start, end)] from rhythm annotations ('(N', '(VT', ...) or CUDB '[' ']' VF markers."""
    segs, cur, start = [], None, 0
    for s, sym, aux in zip(ann.sample, ann.symbol, ann.aux_note):
        aux = (aux or "").strip("\x00 ")
        if sym == "+" and aux.startswith("("):
            if cur is not None: segs.append((cur, start, s))
            cur, start = aux, s
        elif sym == "[":
            if cur is not None: segs.append((cur, start, s))
            cur, start = "(VF", s
        elif sym == "]":
            if cur is not None: segs.append((cur, start, s))
            cur, start = "(N", s
    if cur is not None: segs.append((cur, start, None))
    return segs


def save(name, ids, sigs, extra=None):
    OUT.mkdir(parents=True, exist_ok=True)
    d = dict(ids=np.array(ids, dtype=object), sig=np.array(sigs + [None], dtype=object)[:-1])
    if extra: d.update({k: np.array(v + [None], dtype=object)[:-1] for k, v in extra.items()})
    np.savez_compressed(OUT / f"{name}.npz", **d)
    dur = sum(len(s) for s in sigs) / (FS if name != "seizure_acc" else 100)
    print(f"  {name:12s} {len(sigs):4d} segments, {dur / 60:7.1f} min")


def convert_ecg():
    import wfdb
    normal, nr, vt, vf, asys = [], [], [], [], []
    for db in ("nsrdb", "mitdb", "vfdb", "cudb"):
        for rec in records(db):
            path = str(RAW / db / rec)
            try:
                r = _rd(path); ann = _ann(path)
            except Exception as e:
                print(f"  skip {db}/{rec}: {e}"); continue
            x = r.p_signal[:, 0].astype(float); x = np.nan_to_num(x - np.nanmedian(x))
            fs = r.fs; rid = f"{db}/{rec}"
            if db == "nsrdb":
                segs = [("(N", 0, len(x))]
            else:
                segs = rhythm_segments(ann)
            for lab, a, b in segs:
                b = len(x) if b is None else b
                if b - a < 4 * fs: continue
                seg = resample(x[a:b], fs)
                if lab == "(N" and db in ("nsrdb", "mitdb"):
                    step = int(60 * fs)
                    for c in range(a, b - step, step):
                        bb = [s for s, sym in zip(ann.sample, ann.symbol) if c <= s < c + step and sym not in "+~|\"[]!x"]
                        syms = [sym for s, sym in zip(ann.sample, ann.symbol) if c <= s < c + step and sym not in "+~|\"[]!x"]
                        if len(bb) < 40 or any(sym not in "N." for sym in syms): continue
                        normal.append((rid, resample(x[c:c + step], fs), np.round((np.array(bb) - c) * FS / fs).astype(int)))
                        if len(normal) > 4000: break
                elif lab == "(VT": vt.append((rid, seg))
                elif lab in ("(VFL", "(VF", "(VFIB"): vf.append((rid, seg))
                elif lab == "(ASYS": asys.append((rid, seg))
    if normal: save("ecg_normal", [n[0] for n in normal], [n[1] for n in normal], {"r": [n[2] for n in normal]})
    for name, lst in (("ecg_vt", vt), ("ecg_vf", vf), ("ecg_asys", asys)):
        if lst: save(name, [l[0] for l in lst], [l[1] for l in lst])


def convert_noise():
    import wfdb
    ids, sigs = [], []
    for rec in ("em", "ma"):
        p = RAW / "nstdb" / rec
        if not (p.with_suffix(".hea")).exists(): continue
        r = _rd(str(p)); x = r.p_signal[:, 0]; x = x - np.mean(x)
        ids.append(rec); sigs.append(resample(x, r.fs))
    if sigs: save("noise", ids, sigs)


def read_ts(path):
    """Minimal reader for the sktime/aeon .ts format: returns (list of (dims, length) arrays, labels)."""
    X, y, data = [], [], False
    for line in open(path, encoding="utf-8", errors="replace"):
        line = line.strip()
        if not line or line.startswith("#"): continue
        if line.lower().startswith("@data"): data = True; continue
        if not data or line.startswith("@"): continue
        parts = line.split(":")
        dims = [np.array([float(v) if v not in ("?", "NaN") else np.nan for v in p.split(",")]) for p in parts[:-1]]
        X.append(np.stack(dims)); y.append(parts[-1].strip())
    return X, y


def convert_epilepsy():
    files = sorted((RAW / "epilepsy").rglob("*.ts"))
    if not files: return
    ids, sigs, labs = [], [], []
    for f in files:
        X, y = read_ts(f)
        for i, (x, lab) in enumerate(zip(X, y)):
            x = np.nan_to_num(x.T)                                  # (length, 3) @ 16 Hz
            up = signal.resample_poly(x, 25, 4, axis=0)             # 16 Hz -> 100 Hz
            ids.append(f"{f.stem}/{i}"); sigs.append(up); labs.append(lab.upper())
    save("seizure_acc", ids, sigs, {"label": labs})
    print("     classes:", {l: labs.count(l) for l in sorted(set(labs))})


def main():
    print(f"raw data: {RAW}")
    try:
        import wfdb  # noqa
        convert_ecg(); convert_noise()
    except ImportError:
        print("wfdb not installed: pip install wfdb")
    convert_epilepsy()
    print(f"segments written to {OUT}")


if __name__ == "__main__":
    main()
