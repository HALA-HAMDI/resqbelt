#!/usr/bin/env python3
"""Step 2b: check the AI on YOUR real belt recordings (made with tools/belt_monitor.py --record ... --label ...).

  python tools/belt_report.py data/rec/*.npz                 -> data/rec/report.md + data/rec/report.csv

For each recording it reports
  * signal calibration: R-wave amplitude (ADC counts and mV with the current COUNTS_PER_MV), heart rate,
    breathing rate, |acc| (should be ~1 g at rest), saturated / leads-off / IMU-error fractions;
  * what the medical ECU decided when replaying it: time in NORMAL / CHECKING / ALERT / UNRESPONSIVE / UNKNOWN,
    and every ALERT-level episode with its reason.
All recordings of normal life (quiet, talking, laughing, coughing, bumps, belt_adjust, steering ...) are NEGATIVES:
any ALERT or UNRESPONSIVE on them is a false alarm -> false alarms per hour on real data (a number for the paper).
A 'leads_off' recording should give UNKNOWN (sensor fault), never an emergency.
POSITIVE recordings: label starting with 'seizure' (e.g. --label seizure_sim: a helper shakes the wearer for 5-10 s
to simulate seizure jerks). They must give ALERT/SEIZURE; they are not counted as false alarms. The report gives
the detection time and the shaking numbers (strength, rhythm frequency, model probability) to tune the demo.

Diagnostics (why the ECU is not NORMAL):
  * time per ECU reason for every file (e.g. "UNKNOWN: no heartbeat found since start") -> console + report.md;
  * ECG noise per frequency band (mV rms; mains 50 Hz, 100 Hz = alias of 150 Hz, ...) -> report.md;
  * data/rec/report_timeline.csv: one row per second per file (state, reason, HR, signal-quality numbers).
    Only per-second summaries, no raw signal.
Start every recording with ~10 s of sitting still: the ECU must lock onto the heartbeat first (warm-up).
"""
import argparse, csv, glob, re, sys, pathlib
import numpy as np
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from common import protocol as P
from common.belt_crypto import BeltSample
from ecu.pipeline import MedicalEcu, DEFAULT_MODEL
from ml.features import COUNTS_PER_MV
from tools.belt_monitor import ecg_filtered, heart_rate, breathing

FS = P.BLE_ECG_RATE_HZ
WARMUP_S = 8.0
ALARM = {P.DriverState.ALERT, P.DriverState.UNRESPONSIVE}


def load(path):
    d = np.load(path)
    label = str(d["label"]) if "label" in d.files else pathlib.Path(path).stem
    ecg, imu, seq, flags = d["ecg"].astype(int), d["imu"].astype(int), d["seq"].astype(np.int64), d["flags"].astype(int)
    n = min(len(seq), len(ecg) // 25, len(imu) // 10)
    return label, ecg[:n * 25], imu[:n * 10], seq[:n], flags[:n]


def signal_check(ecg, imu, flags):
    y = ecg_filtered(ecg)
    hr, pk = heart_rate(y)
    r_counts = float(np.median(np.abs(y[pk]))) if len(pk) >= 3 else float("nan")
    _, rr = breathing(imu)
    acc = np.linalg.norm(imu[:, :3] / P.IMU_ACCEL_LSB_PER_G, axis=1)
    return {"hr_bpm": round(hr, 1) if hr else None, "r_amp_counts": round(r_counts, 0), "r_amp_mv": round(r_counts / COUNTS_PER_MV, 2),
            "resp_rpm": round(rr, 1) if rr else None, "acc_mean_g": round(float(np.mean(acc)), 3),
            "saturated_pct": round(100 * float(np.mean((ecg <= 5) | (ecg >= 4090))), 1),
            "leads_off_pct": round(100 * float(np.mean(flags & P.BleFlag.LEADS_OFF > 0)), 1),
            "imu_error_pct": round(100 * float(np.mean(flags & P.BleFlag.IMU_ERROR > 0)), 1)}


def _reason_key(state, reason):
    """Group reasons: numbers removed, first part only (e.g. 'UNKNOWN: ECG recovering after a fault (# s clean)')."""
    r = re.sub(r"-?\d+(\.\d+)?", "#", reason.split(";")[0].strip())
    return f"{state}: {r[:90] or '-'}"


def noise_bands(ecg):
    """ECG power per frequency band, in mV rms (Welch over the whole file, raw counts -> mV)."""
    from scipy.signal import welch
    x = (np.asarray(ecg, float) - np.mean(ecg)) / COUNTS_PER_MV
    if len(x) < FS * 8: return {}
    f, pxx = welch(x, fs=FS, nperseg=FS * 4)
    df = f[1] - f[0]
    out = {}
    for name, lo, hi in BANDS:
        m = (f >= lo) & (f < hi)
        out[name] = round(float(np.sqrt(np.sum(pxx[m]) * df)), 4)
    return out


BANDS = [("ecg 0.5-40", 0.5, 40), ("40-48", 40, 48), ("mains 48-52", 48, 52), ("52-90", 52, 90),
         ("90-110 (100 Hz)", 90, 110), ("110-125", 110, 125.1)]
TL_KEYS = ["hf_ratio", "hf_rms_mv", "ecg_rms_mv", "acc_dyn_rms", "rhythm_ratio", "rhythm_f_hz", "vib_ratio", "active_run_s", "q_leads_off", "q_flat", "q_sat", "q_sat_run_s",
           "seen_beats", "ecg_clean_s", "time_since_r_s", "beat_corr"]


def is_positive(label):
    return str(label).lower().startswith("seizure")


MOTION_G = 0.05            # acc_dyn_rms above this = the wearer is moving (start of the shaking)


def positive_summary(name, tl, first_sz):
    """Shaking numbers for a seizure_sim recording (per-second timeline after the warm-up)."""
    rows = [r for r in tl if r["t_s"] >= WARMUP_S]
    runs, cur = [], []                                     # continuous stretches of motion (1 row = 1 s)
    for r in rows:
        if r["acc_dyn_rms"] >= MOTION_G: cur.append(r)
        elif cur: runs.append(cur); cur = []
    if cur: runs.append(cur)
    if first_sz is not None:                               # the stretch during which the alarm came
        before = [ru for ru in runs if ru[0]["t_s"] <= first_sz]
        mv = before[-1] if before else []
    else:
        mv = max(runs, key=len) if runs else []            # the shaking = the longest stretch of motion
    onset = round(mv[0]["t_s"] - 1.0, 1) if mv else None  # row t_s = end of that second
    med = lambda k: round(float(np.median([r[k] for r in mv])), 3) if mv else float("nan")
    mx = lambda k: round(float(np.max([r[k] for r in mv])), 3) if mv else float("nan")
    return {"file": name, "detected": first_sz is not None, "first_seizure_s": first_sz, "motion_onset_s": onset,
            "latency_s": round(first_sz - onset, 1) if (first_sz is not None and onset is not None) else None,
            "moving_s": len(mv), "acc_dyn_rms_max_g": mx("acc_dyn_rms"), "acc_dyn_rms_med_g": med("acc_dyn_rms"),
            "rhythm_f_hz_med": med("rhythm_f_hz"), "rhythm_ratio_max": mx("rhythm_ratio"), "vib_ratio_med": med("vib_ratio"),
            "hf_ratio_med": med("hf_ratio"), "p_seizure_max": mx("p_seizure"), "active_run_s_max": mx("active_run_s")}


def replay_ecu(ecg, imu, seq, flags, model, name=""):
    ecu, t_state, episodes, prev, cur = MedicalEcu(model), {}, [], None, None
    why, timeline = {}, []
    for i in range(len(seq)):
        if i and 1 < seq[i] - seq[i - 1] <= 50:                       # lost packets in the recording
            for _ in range(int(seq[i] - seq[i - 1] - 1)): a = ecu.feed(None)
        s = BeltSample(P.NodeId.BELT, int(seq[i]), 0, ecg[i * 25:(i + 1) * 25].tolist(), imu[i * 10:(i + 1) * 10].tolist(), int(flags[i]))
        a = ecu.feed(s)
        if i % 10 == 9:                                               # timeline: one row per second (also during warm-up)
            f = a.features
            timeline.append({"file": name, "t_s": round(a.t_s, 1), "state": a.state_name, "class": a.class_name, "hr_bpm": a.hr_bpm,
                             "p_seizure": round(float(a.probs.get("seizure", 0.0)), 3),
                             **{k: (round(float(f.get(k, 0)), 4) if not isinstance(f.get(k), bool) else int(f.get(k))) for k in TL_KEYS},
                             "reason": a.reason[:160]})
        if a.t_s < WARMUP_S: continue
        if a.state in ALARM and a.class_name == "SEIZURE" and "first_seizure_s" not in why:
            why["first_seizure_s"] = round(a.t_s, 1)
        t_state[a.state_name] = t_state.get(a.state_name, 0) + 0.1
        if a.state_name != "NORMAL" and not (a.state in ALARM and a.class_name == "SEIZURE"):
            k = _reason_key(a.state_name, a.reason); why[k] = why.get(k, 0) + 0.1
        if a.state in ALARM and prev not in ALARM:
            cur = {"t_s": round(a.t_s, 1), "state": a.state_name, "class": a.class_name, "reason": a.reason[:200]}; episodes.append(cur)
        prev = a.state
    return t_state, episodes, why, timeline


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="+", help="recordings (.npz) - wildcards allowed")
    ap.add_argument("--model", default=str(DEFAULT_MODEL))
    ap.add_argument("--out", default="data/rec/report")
    a = ap.parse_args()
    files = sorted({f for pat in a.files for f in (glob.glob(pat) or [pat])})
    rows, md, total_h, total_fa = [], [], 0.0, 0
    md += ["# ResQBelt — AI on own belt recordings", "",
           f"Model: `{pathlib.Path(a.model).name}` · COUNTS_PER_MV = {COUNTS_PER_MV:.0f} · warm-up {WARMUP_S:.0f} s ignored", "",
           "| file | label | min | HR | R amp (counts / mV) | breathing /min | \\|acc\\| g | sat % | leads-off % | IMU err % | NORMAL % | CHECKING % | UNKNOWN % | alarms |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    details, why_md, noise_md, timeline, positives = [], [], [], [], []
    total_valid_h = 0.0
    for f in files:
        label, ecg, imu, seq, flags = load(f)
        dur_min = len(seq) / 600
        sc = signal_check(ecg, imu, flags)
        t_state, eps, why, tl = replay_ecu(ecg, imu, seq, flags, a.model, pathlib.Path(f).name)
        timeline += tl
        first_sz = why.pop("first_seizure_s", None)
        if is_positive(label): positives.append(positive_summary(pathlib.Path(f).name, tl, first_sz))
        nb = noise_bands(ecg)
        valid_s = sum(v for k, v in t_state.items() if k != "UNKNOWN")
        tot = max(sum(t_state.values()), 1e-9)
        pct = {k: round(100 * t_state.get(k, 0) / tot, 1) for k in ("NORMAL", "CHECKING", "ALERT", "UNRESPONSIVE", "UNKNOWN")}
        negative = label != "leads_off" and not is_positive(label)
        if negative: total_h += tot / 3600; total_fa += len(eps); total_valid_h += valid_s / 3600
        rows.append({"file": pathlib.Path(f).name, "label": label, "minutes": round(dur_min, 2), **sc, **{f"{k}_pct": v for k, v in pct.items()}, "alarms": len(eps)})
        md.append(f"| {pathlib.Path(f).name} | {label} | {dur_min:.1f} | {sc['hr_bpm'] or '--'} | {sc['r_amp_counts']:.0f} / {sc['r_amp_mv']} | {sc['resp_rpm'] or '--'} | "
                  f"{sc['acc_mean_g']} | {sc['saturated_pct']} | {sc['leads_off_pct']} | {sc['imu_error_pct']} | {pct['NORMAL']} | {pct['CHECKING']} | {pct['UNKNOWN']} | "
                  f"{len(eps)}{'' if negative else (' (positive)' if is_positive(label) else ' (expected UNKNOWN)')} |")
        for e in (eps if negative else []): details.append(f"- `{pathlib.Path(f).name}` at {e['t_s']} s: **{e['state']} / {e['class']}** — {e['reason']}")
        print(f"  {pathlib.Path(f).name:28s} {label:12s} {dur_min:4.1f} min  HR {sc['hr_bpm']}  R {sc['r_amp_mv']} mV  resp {sc['resp_rpm']}  "
              f"NORMAL {pct['NORMAL']}%  UNKNOWN {pct['UNKNOWN']}%  alarms {len(eps)}")
        top = sorted(why.items(), key=lambda kv: -kv[1])
        for k, v in top[:4]: print(f"      {v:5.1f} s  {k}")
        for e in eps: print(f"      ALARM at {e['t_s']} s: {e['state']}/{e['class']} - {e['reason'][:150]}")
        why_md += [f"**{pathlib.Path(f).name}** ({label}): " + ("; ".join(f"{v:.1f} s {k}" for k, v in top[:6]) or "always NORMAL"), ""]
        hfr = [r["hf_ratio"] for r in tl if r["t_s"] >= WARMUP_S]
        noise_md.append(f"| {pathlib.Path(f).name} | " + " | ".join(str(nb.get(b[0], '--')) for b in BANDS)
                        + f" | {np.median(hfr) if hfr else float('nan'):.3f} |")
    fa_h = total_fa / total_h if total_h else float("nan")
    r_mv = [r["r_amp_mv"] for r in rows if r["label"] == "quiet" and np.isfinite(r["r_amp_mv"])]
    md += ["", f"**False alarms on real negative recordings: {total_fa} in {total_h * 60:.1f} min → {fa_h:.2f} per hour.**",
           f"(The ECU had a valid verdict - not UNKNOWN - for {total_valid_h * 60:.1f} min of it.)", ""]
    if r_mv:
        med = float(np.median(r_mv))
        ok = 0.15 <= med <= 4.0          # belt electrodes give smaller R waves than a hospital lead
        md += [f"Calibration: median R-wave in quiet recordings = {med:.2f} mV with COUNTS_PER_MV = {COUNTS_PER_MV:.0f} → "
               + ("plausible for belt electrodes (0.15–4 mV): keep the value." if ok else
                  f"outside 0.15–4 mV: the module gain probably differs. Try COUNTS_PER_MV ≈ {COUNTS_PER_MV * med / 1.0:.0f} "
                  "(sets the median R to 1.0 mV) in ml/features.py, then re-run this report."), ""]
    if positives:
        md += ["## Seizure simulation (shaking) - must give ALERT/SEIZURE", "",
               f"Rule S1 needs: rhythmic 2-7 Hz motion (rhythm_ratio >= 0.35) with acc_dyn_rms >= 0.10 g, OR muscle noise on the ECG "
               f"(hf_ratio >= 0.05) with motion; model p(seizure) >= 0.5; motion lasting > 3 s; then 1.5 s confirmation.", "",
               "| file | detected | latency s | moving s | acc_dyn max / median g | rhythm Hz | rhythm_ratio max | vib_ratio | hf_ratio | p(seizure) max |",
               "|---|---|---|---|---|---|---|---|---|---|"]
        for r in positives:
            md.append(f"| {r['file']} | {'YES' if r['detected'] else 'NO'} | {r['latency_s'] if r['latency_s'] is not None else '--'} | {r['moving_s']} | "
                      f"{r['acc_dyn_rms_max_g']} / {r['acc_dyn_rms_med_g']} | {r['rhythm_f_hz_med']} | {r['rhythm_ratio_max']} | {r['vib_ratio_med']} | "
                      f"{r['hf_ratio_med']} | {r['p_seizure_max']} |")
            lat = "" if r["latency_s"] is None else f" after {r['latency_s']} s"
            print(f"  SEIZURE SIM {r['file']}: detected {'YES' if r['detected'] else 'NO'}{lat} | "
                  f"moving {r['moving_s']} s, acc_dyn max {r['acc_dyn_rms_max_g']} g, rhythm {r['rhythm_f_hz_med']} Hz "
                  f"(ratio max {r['rhythm_ratio_max']}), hf_ratio {r['hf_ratio_med']}, p(seizure) max {r['p_seizure_max']}")
        md.append("")
    if details: md += ["## Alarm episodes on negative recordings (false alarms)", ""] + details + [""]
    md += ["## Why not NORMAL (time per ECU reason, after the warm-up)", ""] + why_md
    md += ["## ECG noise per band (mV rms) and median hf_ratio", "",
           "hf_ratio = ECG power above 40 Hz / ECG 0.5-40 Hz. The rules treat > 0.05 as muscle noise "
           "(a clean belt ECG should be ~0.02).", "",
           "| file | " + " | ".join(b[0] for b in BANDS) + " | hf_ratio |", "|---" * (len(BANDS) + 2) + "|"] + noise_md
    out = pathlib.Path(a.out); out.parent.mkdir(parents=True, exist_ok=True)
    out.with_suffix(".md").write_text("\n".join(md) + "\n", encoding="utf-8")
    with open(out.with_suffix(".csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys())); w.writeheader(); w.writerows(rows)
    if timeline:
        with open(out.parent / (out.name + "_timeline.csv"), "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(timeline[0].keys())); w.writeheader(); w.writerows(timeline)
    print(f"\n  false alarms: {total_fa} in {total_h * 60:.1f} min of negatives -> {fa_h:.2f}/h "
          f"(valid ECU verdict for {total_valid_h * 60:.1f} min of it)")
    print(f"  report: {out.with_suffix('.md')}  +  {out.with_suffix('.csv')}  +  {out.parent / (out.name + '_timeline.csv')}")


if __name__ == "__main__":
    main()
