"""Dataset scripts without internet: write tiny PhysioNet-format records (wfdb) and a UEA .ts file, then run
convert.py and splice the segments into belt episodes with RealSources."""
import sys, pathlib
import numpy as np
import pytest
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
wfdb = pytest.importorskip("wfdb")


def _fake_raw(raw):
    from ml.synth import make_episode
    rng = np.random.default_rng(0)
    # NSRDB-like: 130 s normal ECG at 128 Hz with beat annotations
    ep = make_episode("normal:130", 3)
    x = (ep.ecg.astype(float) - 2048) / 1365.0
    from scipy import signal
    x128 = signal.resample_poly(x, 64, 125)
    d = raw / "nsrdb"; d.mkdir(parents=True)
    wfdb.wrsamp("16265", fs=128, units=["mV"], sig_name=["ECG1"], p_signal=x128[:, None], fmt=["16"], write_dir=str(d))
    beats = np.round(ep.r_times * 128).astype(int); beats = beats[beats < len(x128)]
    wfdb.wrann("16265", "atr", beats, symbol=["N"] * len(beats), write_dir=str(d))
    # VFDB-like: rhythm annotations (+ with aux "(N", "(VT", "(VF", "(ASYS") at 250 Hz
    ep2 = make_episode("normal:10,vt:10,vf:10,pause:10", 4)
    x2 = (ep2.ecg.astype(float) - 2048) / 1365.0
    d = raw / "vfdb"; d.mkdir()
    wfdb.wrsamp("418", fs=250, units=["mV"], sig_name=["ECG"], p_signal=x2[:, None], fmt=["16"], write_dir=str(d))
    wfdb.wrann("418", "atr", np.array([0, 2500, 5000, 7500]), symbol=["+"] * 4, aux_note=["(N", "(VT", "(VF", "(ASYS"], write_dir=str(d))
    # NSTDB-like noise
    d = raw / "nstdb"; d.mkdir()
    for rec in ("em", "ma"):
        wfdb.wrsamp(rec, fs=360, units=["mV", "mV"], sig_name=["a", "b"], p_signal=rng.normal(0, 0.2, (3600, 2)), fmt=["16", "16"], write_dir=str(d))
    # UEA Epilepsy .ts (3 dims x 207 @ 16 Hz)
    d = raw / "epilepsy" / "Epilepsy"; d.mkdir(parents=True)
    for part in ("TRAIN", "TEST"):
        lines = ["@problemName Epilepsy", "@timeStamps false", "@univariate false", "@classLabel true EPILEPSY WALKING", "@data"]
        for k in range(4):
            dims = [",".join(f"{v:.3f}" for v in np.sin(np.arange(207) * (1.5 + k) / 16 * 6.28) + rng.normal(0, .1, 207)) for _ in range(3)]
            lines.append(":".join(dims) + (":EPILEPSY" if k % 2 == 0 else ":WALKING"))
        (d / f"Epilepsy_{part}.ts").write_text("\n".join(lines))


def test_convert_and_splice(tmp_path, monkeypatch):
    import ml.datasets.convert as C
    raw, seg = tmp_path / "raw", tmp_path / "segments"
    _fake_raw(raw)
    monkeypatch.setattr(C, "RAW", raw); monkeypatch.setattr(C, "OUT", seg)
    C.main()
    for name in ("ecg_normal", "ecg_vt", "ecg_vf", "ecg_asys", "noise", "seizure_acc"):
        assert (seg / f"{name}.npz").exists(), name
    from ml.datasets.real_sources import RealSources
    from ml.synth import make_episode
    for split in ("train", "test"):
        rs = RealSources(seg, split)
        assert rs.has_noise
    rs = RealSources(seg, "train" if RealSources(seg, "train").d.get("ecg_normal", {}).get("sig") else "test")
    ep = make_episode("normal:20,pause:8,normal:10", 7, real=rs)
    assert ep.ecg.dtype == np.int16 and 0 <= ep.ecg.min() and ep.ecg.max() <= 4095
    pause = [e for e in ep.events if e.kind == "pause"][0]
    assert pause.t_ref <= pause.t_on
    assert not np.any((ep.r_times > pause.t_on + 0.5) & (ep.r_times < pause.t_off))      # beats really removed
    ep2 = make_episode("normal:15,seizure:10", 8, real=RealSources(seg, "test"))
    assert ep2.n == 250


def test_cebs_breathing_script(tmp_path, monkeypatch):
    """CEBS-like record (ECG lead II + RESP at 500 Hz): EDR breathing rate close to the reference."""
    from scipy import signal
    from ml.synth import make_episode
    import ml.datasets.cebs_breathing as C
    ep = make_episode("normal:70", 21)
    ecg = signal.resample_poly((ep.ecg.astype(float) - 2048) / 1365.0, 2, 1)         # 250 -> 500 Hz
    t = np.arange(len(ecg)) / 500
    resp = np.sin(2 * np.pi * ep.subject.resp_rpm / 60 * t)
    d = tmp_path / "cebsdb"; d.mkdir()
    wfdb.wrsamp("b001", fs=500, units=["mV", "mV"], sig_name=["II", "RESP"], p_signal=np.stack([ecg, resp], 1), fmt=["16", "16"], write_dir=str(d))
    rows = C.run_record(d / "b001")
    assert rows and all(abs(r[2] - ep.subject.resp_rpm) < 1.5 for r in rows)          # reference rate parsed correctly
    assert np.median([abs(r[3] - r[2]) for r in rows]) < 4                             # EDR estimate (synthetic EDR)
