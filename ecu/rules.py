"""Medical rules layer: hard safety rules on top of the ML model. Every decision carries a readable reason.

Input each 100 ms: the feature dict (ml.features) + the model probabilities.  Output: `Evidence` for this
instant (no memory here; debouncing/hysteresis is in ecu/state_machine.py).

Rule list (also printed by `python -m ecu.rules`):
  F1 link lost      no belt packet for > 500 ms                                   -> sensor fault (ECG + IMU)
  F2 leads off      AD8232 leads-off flag in >= 3 of the last 10 packets          -> ECG fault
  F3 flat-line      raw ECG std < 3 counts over 1 s (wire/ADC fault; real asystole still has noise)
  F4 saturated      stuck at an ADC rail >= 0.3 s (or > 70 % of 1 s) -> ECG fault  (big VT/VF complexes only clip briefly)
  F5 IMU error      IMU error flag or all-zero IMU                                -> IMU fault
  F6 recovering     after any fault, wait 4 s of clean signal (the analysis windows still hold the fault)
  C1 pause          no heartbeat for >= 3 s (ECG valid)                           -> CARDIAC, at once; >= 6 s -> UNRESPONSIVE
  C2 fast rhythm    HR >= 150, consistent WIDE complexes (VT), ECG not muscle-dominated, little motion -> CARDIAC
                    (narrow fast rhythms = sinus tachycardia, e.g. after exertion or a seizure: no alarm from this rule)
  C3 VF-like        fast, irregular, no isoelectric baseline, 2.5-9 Hz dominant rhythm, little motion -> CARDIAC; >= 6 s -> UNRESPONSIVE
  C4 model cardiac  model p(cardiac) >= 0.7 with valid ECG and little motion      -> CARDIAC (after debounce), unless
                    Q1 the rhythm is regular, normal-rate and every beat looks alike (HR 45-120, beat corr >= 0.9,
                       RR CV <= 0.15): that is not VT/VF/asystole, whatever the model says;
                    Q2 the wearer's own normal beats reach the ADC rail (clip-prone electrode placement) and the last
                       4 s contain clipped samples: the QRS shape the model looks at is distorted.
                    (Real-belt finding, 10 Dec: the synthetic-trained model said 'cardiac' p~1 on the wearer's normal
                    sinus rhythm.)  C1 pause, C2 VT and C3 VF-like rules are not affected.
  S1 seizure        model p(seizure) >= 0.5 AND (rhythmic 2-7 Hz chest motion OR muscle noise on the ECG) -> SEIZURE
  S2 artefact guard short motion burst (< 3 s) with a clean, normal heart rhythm  -> ARTEFACT (suppresses S1)
  S3 seizure + apnea / prolonged seizure                                           -> UNRESPONSIVE (state machine)
  The ECU never raises an emergency from a sensor fault alone; an event seen by the remaining sensor still counts.
"""
from __future__ import annotations
from dataclasses import dataclass, field

CLASSES = ["normal", "cardiac", "seizure", "artefact"]       # ML classes (model output order)

# thresholds (one place, so the paper can list them)
T = dict(
    warmup_s=6.0, recover_s=4.0, link_lost_s=0.5, leads_off_frac=0.3, sat_frac=0.7, sat_run_s=0.3,
    pause_s=3.0, pause_severe_s=6.0,
    fast_hr=150, beat_corr=0.8, qrs_wide_ms=80, emg_ratio_max=0.06, motion_max_g=0.15,
    vf_iso_max=0.35, vf_conc_min=0.5, vf_f_lo=2.5, vf_f_hi=9.0,
    p_cardiac=0.7, p_seizure=0.5, p_seizure_strong=0.8,
    rhythm_ratio=0.35, seiz_motion_g=0.10, seiz_emg_ratio=0.05,
    guard_corr=0.85, guard_hr=(40, 135), guard_emg=0.05, guard_run_s=3.0,
    apnea_mg=1.0, clip_max=0.002, norm_hr=(45, 120), norm_corr=0.9, norm_rr_cv=0.15, imu_recover_s=1.0,
)


@dataclass
class Evidence:
    ecg_ok: bool = True
    imu_ok: bool = True
    fault: str = ""                 # sensor fault description ("" = none)
    link_lost: bool = False
    warm: bool = True
    cardiac: str = ""               # "", "pause", "fast", "vf", "model"
    cardiac_conf: float = 0.0
    cardiac_severe: bool = False
    seizure: float = 0.0            # 0..1 strength (0 = none)
    artefact: bool = False
    apnea: bool = False
    recovering_ecg: bool = False    # signal is good again but the analysis windows still hold the fault
    recovering_imu: bool = False
    reasons: list = field(default_factory=list)


def evaluate(f: dict, probs: dict | None, lost_ms: float, ml_only: bool = False) -> Evidence:
    """f = features (ml.features.FeatureExtractor.compute), probs = {class: p} or None (rules only),
    lost_ms = time since the last received belt packet.  ml_only=True: ablation, model decisions without the
    medical rules C1-C3/S2 (sensor-quality rules F1-F5 kept)."""
    ev = Evidence(); R = ev.reasons
    p = probs or {}
    # ---------------- sensor quality
    if lost_ms > T["link_lost_s"] * 1000:
        ev.ecg_ok = ev.imu_ok = False; ev.link_lost = True; ev.fault = f"belt link lost ({lost_ms:.0f} ms without a packet)"
        return ev
    if f.get("warm_s", 99) < T["warmup_s"]:
        ev.warm = False; ev.ecg_ok = ev.imu_ok = False; ev.recovering_ecg = ev.recovering_imu = True; ev.fault = f"warming up ({f.get('warm_s', 0):.1f} s of data)"
        return ev
    if f["q_leads_off"] >= T["leads_off_frac"]: ev.ecg_ok = False; ev.fault = "ECG leads off (electrode contact lost)"
    elif f["q_flat"]: ev.ecg_ok = False; ev.fault = "ECG flat-line (wire or ADC fault, not physiological)"
    elif f.get("q_sat_run_s", 0) >= T["sat_run_s"] or f["q_sat"] > T["sat_frac"]:
        ev.ecg_ok = False; ev.fault = f"ECG saturated (stuck at an ADC rail {f.get('q_sat_run_s', 0):.2f} s)"
    if ev.ecg_ok and not f.get("seen_beats", True):
        ev.ecg_ok = False; ev.fault = "no heartbeat found since start (check electrodes)"
    if f["q_imu_error"]:
        ev.imu_ok = False; ev.fault = (ev.fault + "; " if ev.fault else "") + "IMU error"
    if ev.ecg_ok and f.get("ecg_clean_s", 99) < T["recover_s"]:
        ev.ecg_ok, ev.recovering_ecg = False, True; ev.fault = (ev.fault + "; " if ev.fault else "") + f"ECG recovering after a fault ({f['ecg_clean_s']:.1f} s clean)"
    if ev.imu_ok and f.get("imu_clean_s", 99) < T["imu_recover_s"]:    # bad IMU packets are replaced (ml.features)
        ev.imu_ok, ev.recovering_imu = False, True; ev.fault = (ev.fault + "; " if ev.fault else "") + f"IMU recovering ({f['imu_clean_s']:.1f} s clean)"
    motion = f["acc_dyn_rms"]
    if ml_only:                                       # ablation: plain classifier decisions
        if ev.ecg_ok and p.get("cardiac", 0) >= 0.5:
            ev.cardiac, ev.cardiac_conf = "model", p["cardiac"]; R.append(f"model cardiac p={p['cardiac']:.2f}")
        if ev.imu_ok and p.get("seizure", 0) >= 0.5:
            ev.seizure = p["seizure"]; R.append(f"model seizure p={p['seizure']:.2f}")
        ev.artefact = p.get("artefact", 0) >= 0.5
        return ev
    # ---------------- cardiac (ECG must be valid)
    if ev.ecg_ok:
        clean = f["hf_ratio"] < T["emg_ratio_max"]
        quiet = motion < T["motion_max_g"]
        if f["time_since_r_s"] >= T["pause_s"]:
            ev.cardiac, ev.cardiac_conf = "pause", 0.97
            ev.cardiac_severe = f["time_since_r_s"] >= T["pause_severe_s"]
            R.append(f"C1 no heartbeat for {f['time_since_r_s']:.1f} s (pause/asystole)")
        elif f["hr_bpm"] >= T["fast_hr"] and clean and quiet and (
                f["iso_frac"] < T["vf_iso_max"] and f["spec_conc"] >= T["vf_conc_min"] and T["vf_f_lo"] <= f["dom_freq_hz"] <= T["vf_f_hi"]
                and (f["rr_cv"] >= 0.1 or f["beat_corr"] < 0.9)):
            ev.cardiac, ev.cardiac_conf = "vf", 0.92
            R.append(f"C3 fast chaotic ventricular rhythm ({f['hr_bpm']:.0f}/min, dominant {f['dom_freq_hz']:.1f} Hz, no baseline)")
        elif f["hr_bpm"] >= T["fast_hr"] and clean and quiet and f["beat_corr"] >= T["beat_corr"] and f["qrs_w_ms"] >= T["qrs_wide_ms"]:
            ev.cardiac, ev.cardiac_conf = "fast", 0.9
            R.append(f"C2 fast ventricular rhythm {f['hr_bpm']:.0f} bpm, QRS {f['qrs_w_ms']:.0f} ms, RR CV {f['rr_cv']:.2f} (VT/VF-like)")
        elif p.get("cardiac", 0) >= T["p_cardiac"] and quiet:
            normal_rhythm = (T["norm_hr"][0] <= f["hr_bpm"] <= T["norm_hr"][1] and f["beat_corr"] >= T["norm_corr"]
                             and f["rr_cv"] <= T["norm_rr_cv"])
            clipped = f.get("clip_prone", 0) > 0 and f.get("q_clip_4s", 0) > T["clip_max"]
            if normal_rhythm or clipped:
                R.append(f"model cardiac p={p['cardiac']:.2f} ignored: "
                         + ("regular normal-rate rhythm (Q1)" if normal_rhythm else "QRS clipped by the ADC (Q2)"))
            else:
                ev.cardiac, ev.cardiac_conf = "model", p["cardiac"]
                R.append(f"C4 model: cardiac pattern (p={p['cardiac']:.2f})")
        elif f["hr_bpm"] >= T["fast_hr"] and not clean:
            R.append(f"fast 'HR' {f['hr_bpm']:.0f} ignored: ECG dominated by muscle noise")
    # ---------------- seizure (needs the IMU; ECG muscle noise is extra evidence)
    if ev.imu_ok:
        rhythmic = f["rhythm_ratio"] >= T["rhythm_ratio"] and motion >= T["seiz_motion_g"]
        emg = ev.ecg_ok and f["hf_ratio"] >= T["seiz_emg_ratio"] and motion >= T["seiz_motion_g"] * 0.7
        ps = p.get("seizure", 0.0) if probs is not None else (0.8 if (rhythmic and emg) else 0.0)
        guard = (ev.ecg_ok and f["beat_corr"] >= T["guard_corr"] and T["guard_hr"][0] <= f["hr_bpm"] <= T["guard_hr"][1]
                 and f["hf_ratio"] < T["guard_emg"] and f["active_run_s"] < T["guard_run_s"])
        if ps >= T["p_seizure"] and (rhythmic or emg) and not guard:
            ev.seizure = ps
            R.append(f"S1 seizure-like: {'rhythmic jerks %.1f Hz' % f['rhythm_f_hz'] if rhythmic else 'strong motion'}"
                     f"{', muscle noise on ECG' if emg else ''} (p={ps:.2f}, {f['active_run_s']:.1f} s)")
        elif motion >= 0.08 and (guard or p.get("artefact", 0) >= 0.5):
            ev.artefact = True
            R.append("S2 short movement burst with a normal heart rhythm (laughing/coughing/bump-like)")
        if f["resp_amp_10s_mg"] < T["apnea_mg"] and f["still_10s"] < 0.05 and f.get("warm_s", 0) > 35:
            ev.apnea = True
    return ev


if __name__ == "__main__":
    print(__doc__)
    for k, v in T.items(): print(f"  {k:16s} {v}")
