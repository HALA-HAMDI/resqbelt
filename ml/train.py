#!/usr/bin/env python3
"""Train the medical classifier (normal / cardiac / seizure / artefact) on belt-format episodes.

    python ml/train.py              # synthetic drivers only (works without downloads)
    python ml/train.py --real       # + real PhysioNet / UEA segments from data/segments (run ml/datasets/*.py first)

Writes:
    ml/models/medical_model.joblib      gradient boosting (used by the ECU) + feature list + classes + version
    ml/models/medical_model_rf.joblib   random forest (comparison in ml/evaluate.py)
    ml/models/model_card.json           readable metadata (data, features, sizes, versions)
    ml/results/feature_importance.csv   random-forest importances (for the paper)
Same feature code as the live ECU (ml/features.py); subjects are split train/test (ml/dataset.py).
"""
import argparse, datetime, json, pathlib, subprocess, sys, time
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np
from ml.features import FEATURE_NAMES
from ml import dataset
from ecu.rules import CLASSES

MODELS, RESULTS = ROOT / "ml" / "models", ROOT / "ml" / "results"
SEG = ROOT / "data" / "segments"


def git_rev():
    try: return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip() or "nogit"
    except Exception: return "nogit"


def make_models():
    from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
    hgb = HistGradientBoostingClassifier(max_iter=250, learning_rate=0.08, max_leaf_nodes=31, min_samples_leaf=40,
                                         l2_regularization=1.0, class_weight="balanced", random_state=0)
    rf = RandomForestClassifier(n_estimators=150, min_samples_leaf=5, max_depth=18, class_weight="balanced_subsample",
                                n_jobs=1, random_state=0)
    return hgb, rf


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--real", action="store_true", help="use real segments from data/segments (see ml/datasets/)")
    ap.add_argument("--jobs", type=int, default=None, help="parallel processes for feature extraction")
    ap.add_argument("--subjects", type=int, default=len(dataset.TRAIN_SUBJECTS), help="number of simulated training drivers")
    a = ap.parse_args()
    real = str(SEG) if a.real else None
    if a.real and not SEG.exists(): sys.exit("data/segments missing: run ml/datasets/download.py then ml/datasets/convert.py")
    subjects = list(dataset.TRAIN_SUBJECTS)[:a.subjects]
    tag = f"{'real' if real else 'synth'}_{len(subjects)}"
    t0 = time.time()
    print(f"building training features for {len(subjects)} drivers ({'synthetic + real segments' if real else 'synthetic'}) ...")
    X, y, kind, subj = dataset.build(subjects, real_dir=real, split="train", jobs=a.jobs, cache=ROOT / "data" / "features" / f"train_{tag}.npz")
    print(f"  {len(y)} rows x {X.shape[1]} features in {time.time() - t0:.0f} s; classes: " + ", ".join(f"{c} {np.sum(y == c)}" for c in CLASSES))
    hgb, rf = make_models()
    MODELS.mkdir(parents=True, exist_ok=True); RESULTS.mkdir(parents=True, exist_ok=True)
    import joblib, sklearn
    version = f"{datetime.date.today():%Y%m%d}-{git_rev()}-{tag}"
    for name, clf, path in (("gradient boosting", hgb, MODELS / "medical_model.joblib"), ("random forest", rf, MODELS / "medical_model_rf.joblib")):
        t = time.time(); clf.fit(X, y)
        assert list(clf.classes_) == sorted(CLASSES)
        joblib.dump({"model": clf, "features": FEATURE_NAMES, "classes": list(clf.classes_), "version": version, "kind": name}, path, compress=3)
        print(f"  {name}: trained in {time.time() - t:.1f} s -> {path.relative_to(ROOT)}")
    imp = sorted(zip(FEATURE_NAMES, rf.feature_importances_), key=lambda v: -v[1])
    (RESULTS / "feature_importance.csv").write_text("feature,importance\n" + "".join(f"{k},{v:.4f}\n" for k, v in imp))
    card = {"version": version, "classes": list(hgb.classes_), "features": FEATURE_NAMES, "rows": int(len(y)),
            "rows_per_class": {c: int(np.sum(y == c)) for c in CLASSES}, "train_subjects": [subjects[0], subjects[-1]],
            "data": "synthetic belt episodes" + (" + PhysioNet (NSRDB, MIT-BIH, VFDB, CUDB, NSTDB) + UEA Epilepsy segments" if real else ""),
            "window": "features every 300 ms on 2-10 s sliding windows (ml/features.py)", "sklearn": sklearn.__version__,
            "top_features_rf": [k for k, _ in imp[:10]]}
    (MODELS / "model_card.json").write_text(json.dumps(card, indent=2))
    print("  top features:", ", ".join(f"{k} {v:.3f}" for k, v in imp[:8]))
    print(f"done in {time.time() - t0:.0f} s. Next: python ml/evaluate.py")


if __name__ == "__main__":
    main()
