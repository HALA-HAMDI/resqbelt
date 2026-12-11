"""Real dataset segments (data/segments/*.npz from convert.py) spliced into the synthetic belt episodes.

The IMU stays synthetic (no public dataset has a chest IMU while driving); the ECG, ECG noise and
seizure motion come from real recordings when available:
  normal ECG    NSRDB / MIT-BIH normal-sinus chunks (amplitude matched to the simulated driver)
  pause         real normal ECG with the beats removed (flat line + real baseline noise), or VFDB asystole
  VT / VF       VFDB / MIT-BIH / CUDB episodes
  EMG, EM noise NSTDB "ma" and "em" records
  seizure motion UEA Epilepsy seizure-mimicking accelerometer (wrist, 16 Hz -> 100 Hz, rescaled)
Records are split train/test by a hash of the record id (25 % test) -> no record is in both.
"""
from __future__ import annotations
import pathlib, zlib
import numpy as np

FS = 250


def _split_of(rid: str) -> str:
    return "test" if zlib.crc32(rid.encode()) % 4 == 0 else "train"


class RealSources:
    def __init__(self, root, split="train"):
        self.root, self.split = pathlib.Path(root), split
        self.d = {}
        for name in ("ecg_normal", "ecg_vt", "ecg_vf", "ecg_asys", "noise", "seizure_acc"):
            p = self.root / f"{name}.npz"
            if not p.exists(): continue
            z = np.load(p, allow_pickle=True)
            ids = list(z["ids"])
            if name == "noise":
                keep = list(range(len(ids)))
            elif name == "seizure_acc":                         # UEA has its own train/test files
                keep = [i for i in range(len(ids)) if ("TEST" in str(ids[i]).upper()) == (split == "test")
                        and ("EPILEPSY" in str(z["label"][i]) or "SEIZURE" in str(z["label"][i]))]
            else:
                keep = [i for i, r in enumerate(ids) if _split_of(str(r)) == split]
            self.d[name] = dict(ids=[ids[i] for i in keep], sig=[z["sig"][i] for i in keep],
                                **({"r": [z["r"][i] for i in keep]} if "r" in z else {}))
        if self.d.get("noise"):
            self.noises = {str(i): s / (np.std(s) + 1e-9) for i, s in zip(self.d["noise"]["ids"], self.d["noise"]["sig"])}

    def summary(self):
        return {k: len(v["sig"]) for k, v in self.d.items()}

    @property
    def has_noise(self): return bool(self.d.get("noise"))

    @property
    def has_seizure(self): return bool(self.d.get("seizure_acc", {}).get("sig"))

    def noise(self, kind, n, rng):
        x = self.noises.get(kind)
        if x is None: return rng.normal(0, 1, n)
        s = int(rng.integers(0, max(1, len(x) - n)))
        out = x[s:s + n]
        return np.resize(out, n) if len(out) < n else out

    def seizure_motion(self, n, rng):
        """(n, 3) unit-rms seizure-like motion at 100 Hz, or None."""
        if not self.has_seizure: return None
        segs = self.d["seizure_acc"]["sig"]; out = []
        while sum(len(o) for o in out) < n:
            s = np.asarray(segs[int(rng.integers(len(segs)))], float)
            s = s - s.mean(0); out.append(s / (np.sqrt(np.mean(np.sum(s ** 2, 1))) + 1e-9))
        return np.concatenate(out)[:n]

    def _chunk(self, name, n, rng):
        lst = self.d.get(name, {}).get("sig") or []
        if not lst: return None
        parts, total = [], 0
        while total < n:
            s = np.asarray(lst[int(rng.integers(len(lst)))], float); parts.append(s); total += len(s)
        return np.concatenate(parts)[:n]

    def clean_ecg(self, ecg_synth, bounds, subj, rng):
        """Real clean ECG (mV @ 250 Hz) for the whole episode + true R-peak times, or (None, None) to keep the
        synthetic one (seizure / stress episodes need the simulated HR rise)."""
        kinds = {k for k, _, _ in bounds}
        if kinds & {"seizure", "stress"} or not self.d.get("ecg_normal", {}).get("sig"): return None, None
        n = len(ecg_synth)
        lst = self.d["ecg_normal"]; out = np.zeros(n); rt = []; pos = 0
        while pos < n:
            i = int(rng.integers(len(lst["sig"]))); s = np.asarray(lst["sig"][i], float); r = np.asarray(lst["r"][i], int)
            m = min(len(s), n - pos)
            amp = np.median(np.abs(s[r[r < len(s)]] - np.median(s))) if len(r) else 1.0
            out[pos:pos + m] = (s[:m] - np.median(s)) * subj.r_mv / max(amp, 0.05)
            rt += [(pos + k) / FS for k in r if k < m]; pos += m
        rt = np.array(rt)
        for k, a, b in bounds:
            i0, i1 = int(a * FS), min(n, int(b * FS))
            if k == "pause":
                asys = self._chunk("ecg_asys", i1 - i0, rng) if rng.random() < 0.5 else None
                out[i0:i1] = asys * subj.r_mv if asys is not None else rng.normal(0, 0.01, i1 - i0)
                rt = rt[(rt < a) | (rt >= b)]
            elif k in ("vt", "vf"):
                seg = self._chunk("ecg_vt" if k == "vt" else "ecg_vf", i1 - i0, rng)
                if seg is None: seg = ecg_synth[i0:i1]
                w = np.clip(np.arange(i1 - i0) / (0.2 * FS), 0, 1)
                out[i0:i1] = (1 - w) * out[i0:i1] + w * seg * subj.r_mv
                rt = rt[(rt < a) | (rt >= b)]
        return out, rt
