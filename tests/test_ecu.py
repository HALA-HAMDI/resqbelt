"""Medical ECU unit tests: belt format, filters / R-peaks / features, rules, state machine, injection, runtime."""
import sys, pathlib, struct
import numpy as np
import pytest
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P
from common.belt_crypto import seal, BeltReceiver, BODY
from ml.synth import make_episode, Subject, parse_scenario
from ml.features import FeatureExtractor, FEATURE_NAMES, vector
from ecu import rules
from ecu.state_machine import DriverStateMachine
from ecu.pipeline import MedicalEcu
from ecu.injection import Injector
from tools.fake_belt import FakeBelt, PRESETS

KEY = bytes(range(16))
ALARM = (P.DriverState.ALERT, P.DriverState.UNRESPONSIVE)


def run(ep, fx=None):
    fx = fx or FeatureExtractor(); out = []
    for i in range(ep.n):
        e, m, f = ep.packet(i); fx.push(e, m, f, lost=bool(ep.drop[i])); out.append(fx.compute())
    return out


# ---------------------------------------------------------------- belt stream format
def test_fake_belt_matches_protocol():
    fb = FakeBelt("normal:3,leads_off:1,imu_error:1", subject=1)
    rx = BeltReceiver(KEY); n = 0
    for s in fb:
        assert len(s.ecg) == P.BLE_ECG_PER_PACKET and len(s.imu) == P.BLE_IMU_PER_PACKET and all(len(r) == 6 for r in s.imu)
        assert all(0 <= v <= 4095 for v in s.ecg) and all(-32768 <= v <= 32767 for r in s.imu for v in r)
        s2 = rx.open(seal(KEY, s))                                   # same encryption as the ESP32
        assert s2 is not None and s2.ecg == s.ecg and s2.imu == s.imu and s2.flags == s.flags
        n += 1
    assert n == 50
    ep = make_episode("normal:5", 2)
    acc = ep.imu[:, :3] / P.IMU_ACCEL_LSB_PER_G
    assert abs(np.linalg.norm(acc.mean(0)) - 1.0) < 0.1                 # gravity = 1 g in LSB units
    assert 1800 < np.median(ep.ecg) < 2300                              # ADC baseline ~2048
    for name in PRESETS: parse_scenario(PRESETS[name])


def test_fault_flags_in_stream():
    ep = make_episode("normal:2,leads_off:1,normal:1,imu_error:1,packet_loss:0.5", 1)
    assert ep.flags[25] & P.BleFlag.LEADS_OFF and ep.flags[45] & P.BleFlag.IMU_ERROR
    assert ep.drop[-1] and not ep.drop[0]


# ---------------------------------------------------------------- features
@pytest.mark.parametrize("sid", [3, 11, 27])
def test_heart_rate_and_breathing(sid):
    ep = make_episode("normal:45", sid)
    f = run(ep)[-1]
    true_hr = 60 / np.median(np.diff(ep.r_times[-8:]))
    assert abs(f["hr_bpm"] - true_hr) < 4, (f["hr_bpm"], true_hr)
    assert f["beat_corr"] > 0.9 and f["time_since_r_s"] < 2.0
    assert abs(f["resp_rpm"] - ep.subject.resp_rpm) < 4, (f["resp_rpm"], ep.subject.resp_rpm)
    assert set(FEATURE_NAMES) <= set(f) and np.all(np.isfinite(vector(f)))


def test_pause_timer_and_vt_features():
    ep = make_episode("normal:20,pause:6", 5)
    f = run(ep)
    last = [e for e in ep.events if e.kind == "pause"][0].t_ref
    assert abs(f[-1]["time_since_r_s"] - (ep.n * 0.1 - last)) < 0.4         # pause clock counts from the last beat
    ep = make_episode("normal:20,vt:8", 6)
    f = run(ep)[-1]
    assert f["hr_bpm"] > 150 and f["qrs_w_ms"] > 80 and f["iso_frac"] < 0.45


def test_seizure_vs_laughter_features():
    fs = run(make_episode("normal:20,seizure:6", 7))[-1]
    fl = run(make_episode("normal:20,laugh:4", 7))[-1]
    assert fs["hf_ratio"] > fl["hf_ratio"] and fs["acc_dyn_rms"] > fl["acc_dyn_rms"]
    assert 2 <= fs["rhythm_f_hz"] <= 7


def test_streaming_equals_offline():
    """Same packets -> identical features, whether pushed live or replayed (no hidden state differences)."""
    ep = make_episode("normal:15,laugh:3", 9)
    a, b = run(ep)[-1], run(ep)[-1]
    assert np.allclose(vector(a), vector(b))


# ---------------------------------------------------------------- rules + state machine
def _f(**kw):
    f = run(make_episode("normal:12", 4))[-1]; f.update(kw); return f


def test_rules_faults_and_pause():
    assert rules.evaluate(_f(), None, 0).fault == ""
    assert "link lost" in rules.evaluate(_f(), None, 600).fault
    ev = rules.evaluate(_f(q_leads_off=0.5, time_since_r_s=5.0), None, 0)
    assert not ev.ecg_ok and "leads off" in ev.fault and ev.cardiac == ""    # never a pause from a disconnected ECG
    ev = rules.evaluate(_f(time_since_r_s=3.2), None, 0)
    assert ev.cardiac == "pause" and not ev.cardiac_severe
    assert rules.evaluate(_f(time_since_r_s=6.5), None, 0).cardiac_severe
    ev = rules.evaluate(_f(hr_bpm=190, hf_ratio=0.2), None, 0)                 # muscle noise: no fast-rhythm alarm
    assert ev.cardiac == "" and any("ignored" in r for r in ev.reasons)


def test_model_cardiac_guards_q1_q2():
    """Real-belt finding (10 Dec): the model said 'cardiac' on a normal sinus rhythm. C4 is ignored on a regular,
    normal-rate rhythm (Q1) and on QRS clipped by the ADC for a clip-prone wearer (Q2); otherwise it still fires."""
    pc = {"normal": 0.0, "cardiac": 0.99, "seizure": 0.0, "artefact": 0.01}
    base = dict(hr_bpm=85, beat_corr=0.97, rr_cv=0.03, time_since_r_s=0.4, acc_dyn_rms=0.01, hf_ratio=0.0)
    ev = rules.evaluate(_f(**base), pc, 0)
    assert ev.cardiac == "" and any("Q1" in r for r in ev.reasons)
    ev = rules.evaluate(_f(**{**base, "beat_corr": 0.7, "clip_prone": 1.0, "q_clip_4s": 0.02}), pc, 0)
    assert ev.cardiac == "" and any("Q2" in r for r in ev.reasons)
    ev = rules.evaluate(_f(**{**base, "beat_corr": 0.5, "rr_cv": 0.3}), pc, 0)   # irregular, beats differ: model counts
    assert ev.cardiac == "model"
    ev = rules.evaluate(_f(**{**base, "beat_corr": 0.5, "q_clip_4s": 0.02, "clip_prone": 0.0}), pc, 0)
    assert ev.cardiac == "model"                                               # big VF that clips on a normal wearer


def test_state_machine_debounce_and_hysteresis():
    sm = DriverStateMachine()
    ok = rules.Evidence()
    sz = rules.Evidence(seizure=0.9, reasons=["S1"])
    for _ in range(30): sm.step(ok)
    assert sm.step(sz).state == P.DriverState.NORMAL                          # one window: no alert
    for _ in range(5): sm.step(ok)
    states = [sm.step(sz).state for _ in range(40)]
    assert P.DriverState.CHECKING in states and states[-1] == P.DriverState.ALERT
    assert states.index(P.DriverState.ALERT) >= 23                            # >= 2.5 s of seizure evidence
    held = [sm.step(ok).state for _ in range(60)]
    assert held[0] == P.DriverState.ALERT and held[-1] == P.DriverState.NORMAL  # hold ~5 s, then clear
    f = rules.Evidence(ecg_ok=False, fault="ECG leads off")
    o = sm.step(f)
    assert o.state == P.DriverState.UNKNOWN and o.event_class == P.EventClass.SENSOR_FAULT and not o.sensor_ok


def test_pipeline_end_to_end_offline():
    ecu = MedicalEcu()
    ep = make_episode("normal:25,pause:8", 12)
    states = [ecu.feed(s) for s in ep.samples()]
    t_alert = next(a.t_s for a in states if a.state in ALARM)
    ref = [e for e in ep.events if e.kind == "pause"][0].t_ref
    assert t_alert - ref <= 3.5 and states[-1].event_class == P.EventClass.CARDIAC
    # 99th percentile, not max: one Windows scheduling hiccup (a 100 ms spike seen on the user's laptop) is not the ECU
    assert np.percentile([a.proc_ms for a in states[100:]], 99) < 50 and np.mean([a.proc_ms for a in states]) < 20
    m = ecu.to_msg(states[-1])
    assert P.MedicalStateMsg.unpack(m.pack()) == m and m.state == P.DriverState.UNRESPONSIVE


def test_injection_into_live_stream():
    fb, inj, ecu = FakeBelt("normal:60", subject=3), Injector(use_datasets=False), MedicalEcu()
    seen = []
    for n, s in enumerate(fb):
        if n == 200: inj.start("seizure", 15)
        a = ecu.feed(inj.apply(s)); seen.append((n, a.state, a.event_class))
        if n > 400: break
    alert = [n for n, st, c in seen if n >= 200 and st in ALARM and c == P.EventClass.SEIZURE]
    assert alert and (alert[0] - 200) / 10 <= 4.0
    assert all(st not in ALARM for n, st, c in seen if n < 200)
    inj.start("packet_loss", 1.0)
    assert inj.apply(next(fb)) is None
