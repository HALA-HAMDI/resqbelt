#!/usr/bin/env python3
"""Download the public datasets into data/raw/ (git-ignored). Run once on the laptop (needs internet):

    python ml/datasets/download.py              # default set (~0.6 GB)
    python ml/datasets/download.py --all        # + all 18 NSRDB records (~0.6 GB more) + full CEBS
    python ml/datasets/convert.py               # -> data/segments/*.npz used by train/evaluate (--real)

Licences (checked 4 Dec 2026): all PhysioNet sets below are Open Access, Open Data Commons Attribution v1.0
-> cite them (see ml/datasets/README.md).  The UEA "Epilepsy" set states no licence: research use, cite the paper.
"""
import argparse, pathlib, sys, urllib.request, zipfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
RAW = ROOT / "data" / "raw"

PHYSIONET = {
    "mitdb": None,                                   # MIT-BIH Arrhythmia, 48 x 30 min, 360 Hz
    "vfdb": None,                                    # MIT-BIH Malignant Ventricular Ectopy, 22 x 30 min, 250 Hz
    "cudb": None,                                    # Creighton University VT, 35 x 8.5 min, 250 Hz
    "nstdb": ["em", "ma", "bw"],                     # Noise Stress Test: electrode motion, muscle, baseline wander
    "nsrdb": ["16265", "16272", "16273", "16420", "16483", "16539"],   # Normal Sinus Rhythm (subset; --all for 18)
    "cebsdb": [f"b{i:03d}" for i in range(1, 21)],  # CEBS baseline records (ECG + respiration + SCG), 5 kHz
}
EPILEPSY_URL = "https://www.timeseriesclassification.com/aeon-toolkit/Epilepsy.zip"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--all", action="store_true", help="all NSRDB records and full CEBS (b, m, p records)")
    ap.add_argument("--only", nargs="*", help="subset, e.g. --only vfdb cudb epilepsy")
    a = ap.parse_args()
    try:
        import wfdb
    except ImportError:
        sys.exit("pip install wfdb   (it is in requirements.txt)")
    RAW.mkdir(parents=True, exist_ok=True)
    for db, recs in PHYSIONET.items():
        if a.only and db not in a.only: continue
        if a.all and db in ("nsrdb", "cebsdb"): recs = None
        out = RAW / db
        print(f"[{db}] -> {out}  ({'all records' if recs is None else len(recs)} records)")
        try:
            wfdb.dl_database(db, dl_dir=str(out), records=recs if recs else "all", overwrite=False)
        except Exception as e:
            print(f"   FAILED: {e}  (check the internet connection / https://physionet.org/content/{db}/)")
    if not a.only or "epilepsy" in a.only:
        out = RAW / "epilepsy"; out.mkdir(exist_ok=True); z = out / "Epilepsy.zip"
        if not z.exists():
            print(f"[epilepsy] {EPILEPSY_URL}")
            try: urllib.request.urlretrieve(EPILEPSY_URL, z)
            except Exception as e: print(f"   FAILED: {e}"); return
        with zipfile.ZipFile(z) as f: f.extractall(out)
        print("   extracted:", ", ".join(sorted(p.name for p in out.rglob("*.ts"))))
    print("done. Next: python ml/datasets/convert.py")


if __name__ == "__main__":
    main()
