"""Training / test data: belt episodes (synthetic, optionally with real PhysioNet/UEA segments spliced in) replayed
packet by packet through ml.features (the live code), giving one feature row per 300 ms with its label.

Subject-wise split: train and test use different simulated drivers (different seeds) and, with real data,
different PhysioNet records -> no leakage between train and test.
"""
from __future__ import annotations
import os, pathlib
import numpy as np
from ml.synth import make_episode, Subject, PKT_S
from ml.features import FeatureExtractor, FEATURE_NAMES, FEATURES_VERSION, vector

ROOT = pathlib.Path(__file__).resolve().parent.parent
TRAIN_SUBJECTS = range(1000, 1048)
TEST_SUBJECTS = range(5000, 5020)
FA_SUBJECTS = range(9000, 9010)


def plan(sid: int):
    """Scenarios recorded for one simulated driver (about 11 min)."""
    r = np.random.default_rng(sid)
    u = lambda a, b: round(float(r.uniform(a, b)), 1)
    return [
        f"normal:{u(40, 70)},talk:{u(8, 20)},normal:{u(30, 50)}",
        f"normal:25,laugh:{u(1.5, 4)},normal:15,laugh:{u(3, 7)},normal:15",
        f"normal:25,cough:{u(2, 4)},normal:12,bump:2,normal:12,bump:2,normal:12",
        f"normal:25,belt_adjust:{u(1.5, 4)},normal:15,rough_road:{u(10, 30)},normal:15",
        f"normal:25,stress:{u(30, 50)},normal:10",
        f"normal:25,seizure:{u(20, 60)},normal:10",
        f"normal:25,pause:{u(6, 15)},normal:10",
        f"normal:25,vt:{u(10, 30)},normal:10",
        f"normal:25,vf:{u(10, 25)},normal:10",
    ]


def labels(ep):
    """Per-packet training label ('' = not used: transition, fault, or contaminated window)."""
    n = ep.n; t = np.arange(n) * PKT_S + PKT_S
    lab = np.array(["normal"] * n, dtype=object)
    lab[t < 8] = ""                                                  # warm-up
    for e in ep.events:
        on, off = e.t_on, e.t_off
        if e.label == "artefact":
            lab[(t >= on + 0.3) & (t < off + 2)] = "artefact"; lab[(t >= off + 2) & (t < off + 4)] = ""
        elif e.label == "seizure":
            lab[(t >= on) & (t < on + 0.5)] = ""; lab[(t >= on + 0.5) & (t < off)] = "seizure"; lab[(t >= off) & (t < off + 6)] = ""
        elif e.kind == "pause":
            lab[(t >= on) & (t < off + 6)] = ""; lab[(t >= e.t_ref + 2.0) & (t < off)] = "cardiac"
        elif e.label == "cardiac":
            lab[(t >= on) & (t < on + 1.0)] = ""; lab[(t >= on + 1.0) & (t < off)] = "cardiac"; lab[(t >= off) & (t < off + 6)] = ""
        elif e.label == "fault":
            lab[(t >= on) & (t < off + 3)] = ""
    return lab


def featurize(ep, stride=3):
    fx = FeatureExtractor(); lab = labels(ep)
    X, y, kinds, ts = [], [], [], []
    for i in range(ep.n):
        e, m, f = ep.packet(i)
        fx.push(e, m, f, lost=bool(ep.drop[i]))
        if i % stride == 0 and lab[i]:
            X.append(vector(fx.compute())); y.append(lab[i]); kinds.append(ep.kind[i]); ts.append((i + 1) * PKT_S)
        elif i % 10 == 0:
            fx.compute()                                             # keep the adaptive state as in live use
    return np.array(X), np.array(y, dtype=object), np.array(kinds, dtype=object), np.array(ts)


def _subject_rows(args):
    sid, real_dir, split = args
    real = None
    if real_dir:
        from ml.datasets.real_sources import RealSources
        real = RealSources(real_dir, split=split)
    out = []
    for k, sc in enumerate(plan(sid)):
        ep = make_episode(sc, Subject.random(sid), seed=k, real=real)
        X, y, kinds, ts = featurize(ep)
        out.append((X, y, kinds, np.full(len(y), sid)))
    return [np.concatenate([o[i] for o in out]) for i in range(4)]


def build(subjects, real_dir=None, split="train", jobs=None, cache=None):
    """Feature table for a list of subjects -> (X, y, kind, subject). Cached as .npz if `cache` is given."""
    if cache: cache = pathlib.Path(cache).with_name(pathlib.Path(cache).stem + f"_v{FEATURES_VERSION}.npz")
    if cache and pathlib.Path(cache).exists():
        d = np.load(cache, allow_pickle=True)
        if list(d["features"]) == FEATURE_NAMES:
            return d["X"], d["y"], d["kind"], d["subject"]
    jobs = jobs or max(1, (os.cpu_count() or 2) - 0)
    args = [(s, real_dir, split) for s in subjects]
    if jobs > 1:
        import multiprocessing as mp
        with mp.get_context("spawn").Pool(jobs) as pool: parts = pool.map(_subject_rows, args)
    else:
        parts = [_subject_rows(a) for a in args]
    X, y, kind, subj = [np.concatenate([p[i] for p in parts]) for i in range(4)]
    if cache:
        pathlib.Path(cache).parent.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(cache, X=X, y=y, kind=kind, subject=subj, features=np.array(FEATURE_NAMES))
    return X, y, kind, subj
