"""FRDM #1 supervisor (step 5): behaviour scenarios, run through the Python twin AND the C firmware code
(compiled on the PC when gcc is available) - both must take the same decision at every 10 ms step."""
import ctypes, shutil, subprocess, sys, pathlib
import pytest
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P
from common.supervisor import Supervisor, SupIn, NEVER

Ph, R, D, E, H = P.MrmPhase, P.MrmReason, P.DriverState, P.EventClass, P.HandsOn
FW = ROOT / "firmware" / "common"
HAVE_GCC = shutil.which("gcc") is not None and shutil.which("make") is not None


class CIn(ctypes.Structure):
    _fields_ = [("med_age_ms", ctypes.c_uint32), ("med_state", ctypes.c_uint8), ("med_class", ctypes.c_uint8), ("hands", ctypes.c_uint8),
                ("speed_x10", ctypes.c_uint16), ("ok_event", ctypes.c_uint8), ("reset_event", ctypes.c_uint8), ("manual_event", ctypes.c_uint8)]


class CSup(ctypes.Structure):
    _fields_ = [("phase", ctypes.c_uint8), ("reason", ctypes.c_uint8), ("phase_t0", ctypes.c_uint32), ("v_at_decel", ctypes.c_uint16),
                ("stop_sent", ctypes.c_uint8), ("ok_hold", ctypes.c_uint8), ("ok_hold_until", ctypes.c_uint32),
                ("nosigns_active", ctypes.c_uint8), ("nosigns_since", ctypes.c_uint32), ("send_stop", ctypes.c_uint8),
                ("changed", ctypes.c_uint8), ("msg", ctypes.c_char * 112)]


@pytest.fixture(scope="module")
def clib():
    if not HAVE_GCC:
        return None
    subprocess.run(["make", "-s", "build/librq.so"], cwd=FW, check=True)
    L = ctypes.CDLL(str(FW / "build" / "librq.so"))
    L.rq_sup_target_speed.restype = ctypes.c_uint16
    L.rq_sup_hazard.restype = ctypes.c_uint8
    return L


def run(scn, clib, seconds=30.0, drive=400):
    """scn(t_ms) -> dict of SupIn fields for this step (events are one-shot). A small car model follows the target
    speed like FRDM #2 (6 x0.1 km/h per 10 ms). Returns the timeline of (t_ms, phase, reason, target, send_stop)."""
    py, speed, tl = Supervisor(0), 0, []
    cs = CSup()
    if clib: clib.rq_sup_init(ctypes.byref(cs), 0)
    for k in range(int(seconds * 100)):
        t = k * 10
        f = scn(t)
        lim = py.target_speed(t)
        tgt = min(f.pop("drive", drive), lim)
        speed = min(tgt, speed + 6) if speed < tgt else max(tgt, speed - 6)
        i = SupIn(speed_x10=speed, **f)
        py.step(i, t)
        row = (t, int(py.phase), int(py.reason), py.target_speed(t), int(py.send_stop))
        if clib:
            ci = CIn(i.med_age_ms & 0xFFFFFFFF, i.med_state, i.med_class, i.hands, i.speed_x10, int(i.ok_event), int(i.reset_event), int(i.manual_event))
            clib.rq_sup_step(ctypes.byref(cs), ctypes.byref(ci), t)
            crow = (t, cs.phase, cs.reason, clib.rq_sup_target_speed(ctypes.byref(cs), t), cs.send_stop)
            assert crow == row, f"C and Python disagree at t={t} ms: C {crow} vs Python {row}"
        tl.append(row)
    return tl


def first(tl, phase):
    return next((t for t, p, *_ in tl if p == phase), None)


def med(state, cls=E.NONE, hands=H.ON, age=50, **ev):
    return dict(med_age_ms=age, med_state=state, med_class=cls, hands=hands, **ev)


def test_alert_without_answer_runs_the_full_mrm(clib):
    tl = run(lambda t: med(D.ALERT, E.SEIZURE) if t >= 1000 else med(D.NORMAL), clib)
    assert first(tl, Ph.WARN) == 1000 and first(tl, Ph.HAZARD) == 5000 and first(tl, Ph.DECEL) == 5500
    assert 5500 < first(tl, Ph.STOPPED) <= 11000 and first(tl, Ph.ECALL) == first(tl, Ph.STOPPED) + 500
    assert sum(r[4] for r in tl) == 1                                   # exactly one signed STOP
    assert tl[-1][1] == Ph.ECALL and tl[-1][2] == R.MEDICAL_ALERT       # latched, reason kept


def test_ok_cancels_and_is_respected_for_15_s(clib):
    tl = run(lambda t: med(D.ALERT, E.CARDIAC, ok_event=(t == 2000)) if t >= 1000 else med(D.NORMAL), clib, seconds=25)
    assert first(tl, Ph.WARN) == 1000
    assert [p for t, p, *_ in tl if t == 2000][0] == Ph.NONE
    re_ask = next(t for t, p, *_ in tl if t > 2000 and p == Ph.WARN)
    assert re_ask == 2000 + P.OK_HOLD_MS                                # same alert still there -> asked again after the hold


def test_ok_on_a_non_medical_question_does_not_block_a_new_alert(clib):
    """OK on the 'no signs of life' question, then a real seizure 3 s later: it must be asked at once."""
    def scn(t):
        if t < 13000: return med(D.UNKNOWN, E.SENSOR_FAULT, hands=H.OFF, ok_event=(t == 12500))
        if t < 16000: return med(D.NORMAL)
        return med(D.ALERT, E.SEIZURE)
    tl = run(scn, clib, seconds=20)
    assert first(tl, Ph.WARN) == P.NO_SIGNS_MS                          # no hands since t=0 -> asked at 10 s
    assert [p for t, p, *_ in tl if t == 12500][0] == Ph.NONE
    assert next(t for t, p, *_ in tl if t > 12500 and p == Ph.WARN) == 16000


def test_ok_restarts_the_no_signs_timer(clib):
    tl = run(lambda t: med(D.UNKNOWN, E.SENSOR_FAULT, hands=H.OFF, ok_event=(t == 11000)), clib, seconds=25)
    assert first(tl, Ph.WARN) == P.NO_SIGNS_MS
    assert next(t for t, p, *_ in tl if t > 11000 and p == Ph.WARN) == 11010 + P.NO_SIGNS_MS


def test_unresponsive_skips_the_question(clib):
    tl = run(lambda t: med(D.UNRESPONSIVE, E.CARDIAC) if t >= 1000 else med(D.NORMAL), clib)
    assert first(tl, Ph.WARN) is None and first(tl, Ph.HAZARD) == 1000
    assert tl[-1][2] == R.UNRESPONSIVE


def test_unknown_alone_never_stops_the_car(clib):
    tl = run(lambda t: med(D.UNKNOWN, E.SENSOR_FAULT, hands=H.ON), clib, seconds=60)
    assert all(p == Ph.NONE for _, p, *_ in tl)


def test_unknown_and_no_hands_asks_after_10_s(clib):
    tl = run(lambda t: med(D.UNKNOWN, E.SENSOR_FAULT, hands=H.OFF if t >= 2000 else H.ON), clib)
    assert first(tl, Ph.WARN) == 2000 + P.NO_SIGNS_MS and tl[-1][2] == R.NO_SIGNS_OF_LIFE


def test_ecu_lost_while_moving_stops_but_not_when_parked(clib):
    tl = run(lambda t: med(D.NORMAL, age=(t - 3000) if t >= 3000 else 50), clib)
    assert first(tl, Ph.HAZARD) == 3000 + P.ECU_LOST_MS + 10 and tl[-1][2] == R.ECU_LOST
    parked = run(lambda t: dict(med(D.NORMAL, age=(t - 3000) if t >= 3000 else 50), drive=0), clib)
    assert all(p == Ph.NONE for _, p, *_ in parked)


def test_ok_during_decel_only_aborts_if_driver_is_fine(clib):
    ok_t = 6500
    fine = run(lambda t: med(D.ALERT if t < 6000 else D.NORMAL, E.SEIZURE if t < 6000 else E.NONE, ok_event=(t == ok_t))
               if t >= 1000 else med(D.NORMAL), clib, seconds=12)
    assert [p for t, p, *_ in fine if t == ok_t][0] == Ph.NONE
    still_ill = run(lambda t: med(D.ALERT, E.SEIZURE, ok_event=(t == ok_t)) if t >= 1000 else med(D.NORMAL), clib, seconds=12)
    assert [p for t, p, *_ in still_ill if t == ok_t][0] == Ph.DECEL      # OK ignored, the stop continues


def test_stop_is_latched_until_reset(clib):
    tl = run(lambda t: (med(D.ALERT, E.SEIZURE) if t < 20000 else med(D.NORMAL, ok_event=(t == 22000), reset_event=(t == 25000)))
             if t >= 1000 else med(D.NORMAL), clib, seconds=27)
    assert [p for t, p, *_ in tl if t == 24000][0] == Ph.ECALL            # recovery + OK do not restart the car
    assert [p for t, p, *_ in tl if t == 25000][0] == Ph.NONE             # service reset does


def test_manual_button(clib):
    tl = run(lambda t: med(D.NORMAL, manual_event=t in (1000, 2000, 3000)), clib, seconds=12)
    assert [p for t, p, *_ in tl if t == 1000][0] == Ph.WARN and [r for t, p, r, *_ in tl if t == 1000][0] == R.MANUAL
    assert [p for t, p, *_ in tl if t == 2000][0] == Ph.NONE
    assert [p for t, p, *_ in tl if t == 3000][0] == Ph.WARN


@pytest.mark.skipif(not HAVE_GCC, reason="needs gcc + make")
def test_c_and_python_really_were_compared(clib):
    assert clib is not None
