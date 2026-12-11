"""Step 2b: real-belt path into the ECU (jitter buffer, BLE decrypt path, replay of own recordings)."""
import sys, pathlib, time
import numpy as np
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P
from common.belt_crypto import seal
from common.belt_link import BeltStats
from tools.ecu_live import JitterBuffer, ReplayBelt
from tools.fake_belt import FakeBelt
from ecu.pipeline import MedicalEcu

KEY = bytes(range(16))


def test_jitter_buffer_smooths_bursts_and_reports_real_gaps():
    jb = JitterBuffer(depth=2, max_depth=5)
    out = []
    arrivals = [2, 0, 2, 0, 1, 1, 2, 0] + [0, 0, 0] + [1] * 6      # bursts, then a real 300 ms outage
    for k, n in enumerate(arrivals):
        for _ in range(n): jb.put(k)
        out.append(len(jb.get()))
    assert out[:8] == [1, 1, 1, 1, 1, 1, 1, 1]                      # steady 1 per tick despite bursts
    assert 0 in out[8:12]                                           # the real outage is still seen as a gap
    jb2 = JitterBuffer(depth=2, max_depth=5)
    for i in range(12): jb2.put(i)
    assert len(jb2.get()) == 8                                      # fell behind: catch up, latency stays bounded


def test_ble_decrypt_path_feeds_ecu_normal_driving():
    """Sealed packets (like the ESP32) -> BeltStats (BLE handler) -> jitter buffer -> MedicalEcu: NORMAL after warm-up."""
    fb, st, jb, ecu = FakeBelt("normal:40", subject=3), BeltStats(KEY), JitterBuffer(), MedicalEcu()
    states = []
    for k in range(300):                                            # 30 s
        s = next(fb)
        if s is not None:
            got = st.feed(seal(KEY, s))
            assert got is not None
            jb.put(got)
        for x in (jb.get() or [None]):
            a = ecu.feed(x)
        states.append(a.state)
    assert st.rejected == 0
    assert states[-1] == P.DriverState.NORMAL and P.DriverState.ALERT not in states[100:]


def test_replay_own_recording_format(tmp_path):
    """A file saved by tools/belt_monitor.py --record replays as a live stream (looping, seq increasing)."""
    fb = FakeBelt("normal:20", subject=1)
    ecg, imu, seq, flags = [], [], [], []
    for i in range(100):
        s = next(fb); ecg += s.ecg; imu += s.imu; seq.append((5 << 20) + i); flags.append(s.flags)
    f = tmp_path / "quiet_1.npz"
    np.savez_compressed(f, ecg=np.array(ecg, np.int16), imu=np.array(imu, np.int16).reshape(-1, 6), seq=np.array(seq, np.uint32),
                        flags=np.array(flags, np.uint8), label="quiet", ecg_t_ms=np.zeros(len(ecg)), imu_t_ms=np.zeros(len(imu)))
    rb = ReplayBelt(str(f))
    got = [rb.get()[0] for _ in range(250)]                          # 2.5 loops
    assert rb.truth == "quiet" and len(got[0].ecg) == 25 and len(got[0].imu) == 10
    assert all(b.seq > a.seq for a, b in zip(got, got[1:]))


def test_belt_report_runs_on_recordings(tmp_path):
    """tools/belt_report.py: calibration + replay of own recordings -> report with false alarms per hour."""
    import subprocess
    fb = FakeBelt("normal:40", subject=4)
    ecg, imu, seq, flags = [], [], [], []
    for i in range(400):
        s = next(fb); ecg += s.ecg; imu += s.imu; seq.append((2 << 20) + i); flags.append(s.flags)
    np.savez_compressed(tmp_path / "quiet_1.npz", ecg=np.array(ecg, np.int16), imu=np.array(imu, np.int16).reshape(-1, 6),
                        seq=np.array(seq, np.uint32), flags=np.array(flags, np.uint8), label="quiet")
    fb = FakeBelt("normal:15,seizure:12,normal:15", subject=2)             # positive: a seizure_sim recording
    ecg, imu, seq, flags = [], [], [], []
    for i in range(420):
        s = next(fb); ecg += s.ecg; imu += s.imu; seq.append((3 << 20) + i); flags.append(s.flags)
    np.savez_compressed(tmp_path / "shake_seizure_sim_1.npz", ecg=np.array(ecg, np.int16), imu=np.array(imu, np.int16).reshape(-1, 6),
                        seq=np.array(seq, np.uint32), flags=np.array(flags, np.uint8), label="seizure_sim")
    r = subprocess.run([sys.executable, str(ROOT / "tools/belt_report.py"), str(tmp_path / "*.npz"), "--out", str(tmp_path / "report")],
                       capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr
    rep = (tmp_path / "report.md").read_text(encoding="utf-8")
    assert "False alarms on real negative recordings: 0" in rep and "quiet_1.npz" in rep
    assert "| shake_seizure_sim_1.npz | YES |" in rep                                # positive detected, not a false alarm
    assert "SEIZURE SIM shake_seizure_sim_1.npz: detected YES" in r.stdout
    assert "Why not NORMAL" in rep and "ECG noise per band" in rep                  # diagnostics sections
    tl = (tmp_path / "report_timeline.csv").read_text(encoding="utf-8").splitlines()
    assert tl[0].startswith("file,t_s,state") and len(tl) >= 30                     # one row per second


def _real_like_belt(scenario, seed=0):
    """FakeBelt made to look like the real belt (10 Dec recordings): ESP32 ADC broadband noise (~70 counts rms,
    hf_ratio ~0.13 at rest) and a big ECG whose R tops reach the ADC rail (~2 % of samples at 4095)."""
    from common.belt_crypto import BeltSample
    fb, rng = FakeBelt(scenario, subject=2, seed=seed), np.random.default_rng(seed)
    for s in fb:
        e = (np.asarray(s.ecg, float) - 2048) * 2.3 + 2048 + rng.normal(0, 70, 25)
        yield BeltSample(s.node_id, s.seq, s.t_ms, np.clip(np.round(e), 0, 4095).astype(int).tolist(), s.imu, s.flags)


def test_real_like_noisy_belt_reaches_normal_and_stays():
    """Noise floor learned from the wearer: the ECU locks on within ~8 s and never says UNKNOWN or ALERT afterwards."""
    ecu, states = MedicalEcu(), []
    for k, s in enumerate(_real_like_belt("normal:60")):
        if k >= 600: break
        states.append(ecu.feed(s).state)
    assert states[85] == P.DriverState.NORMAL
    assert all(x == P.DriverState.NORMAL for x in states[100:])


def test_simulated_events_still_detected_on_real_like_belt():
    """Operator keys (1 seizure, 2 pause, 3 VF) overlaid on the noisy, clipping belt still give an alert in time."""
    from ecu.injection import Injector
    limits = {"seizure": 6.0, "pause": 4.0, "vf": 7.0}
    for kind, lim in limits.items():
        ecu, inj, t_alert = MedicalEcu(), Injector(use_datasets=False), None
        for k, s in enumerate(_real_like_belt("normal:60", seed=3)):
            if k == 200: inj.start(kind, 20)
            a = ecu.feed(inj.apply(s))
            if k < 200: assert a.state not in (P.DriverState.ALERT, P.DriverState.UNRESPONSIVE)
            elif a.state in (P.DriverState.ALERT, P.DriverState.UNRESPONSIVE): t_alert = (k - 200) / 10; break
            if k > 400: break
        assert t_alert is not None and t_alert <= lim, (kind, t_alert)
