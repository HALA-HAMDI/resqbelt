#!/usr/bin/env python3
"""Reproduce every result table and figure of the medical ECU (numbers for the paper).

    python ml/evaluate.py                 # full run (about 20-30 min on 2 cores)
    python ml/evaluate.py --quick         # smoke run (a few minutes)
    python ml/evaluate.py --real          # test episodes use the real (held-out) PhysioNet / UEA segments

Test data = drivers never seen in training (ml/dataset.TEST_SUBJECTS / FA_SUBJECTS), and held-out records for --real.
Outputs in ml/results/:
  window_metrics.csv     per-class sensitivity / precision / F1 per 300 ms window (gradient boosting vs random forest)
  confusion_<model>.csv  window confusion matrices                     confusion_matrix.png
  events.csv             one line per test event: detected?, latency, final state
  detection_summary.csv  per event type and mode: sensitivity, median / p95 latency vs target
  false_alarms.csv       ALERT-level false alarms per hour on normal driving with artefacts (and CHECKING per hour)
  runtime.csv            processing time per 100 ms update
  breathing.csv          breathing-rate error (IMU / EDR) in quiet driving
  latency.png  ablation_sensitivity.png  example_<event>.png  summary.md
Modes: "model+rules" (the ECU), "rules only" (no model), "model only" (no medical rules) = ablation.
"""
import argparse, json, os, pathlib, sys, time
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np
from common.protocol import DriverState as S, EventClass as E
from ml import dataset
from ml.synth import make_episode, Subject, PKT_S
from ecu.rules import CLASSES

RES, SEG = ROOT / "ml" / "results", ROOT / "data" / "segments"
MODES = {"model+rules": dict(use_model=True), "rules only": dict(use_model=False), "model only": dict(use_model=True, ml_only=True)}
TARGET_S = {"pause": 3.5, "vt": 5.0, "vf": 5.0, "seizure": 3.0, "leads_off": 1.0, "flatline": 1.0, "saturation": 1.0,
            "packet_loss": 1.0, "imu_error": 1.0}
EXPECT = {"pause": E.CARDIAC, "vt": E.CARDIAC, "vf": E.CARDIAC, "seizure": E.SEIZURE}
FAULT_PLAN = ["normal:25,leads_off:5,normal:15", "normal:25,flatline:4,normal:15", "normal:25,packet_loss:1.5,normal:15",
              "normal:25,saturation:3,normal:15", "normal:25,imu_error:4,normal:15"]
COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600"]          # categorical slots 1-4 (fixed order)
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"


def fa_scenario(sid, minutes):
    """Long normal drive with everyday artefacts every 0.5-2 min (no medical event)."""
    r = np.random.default_rng(sid); parts, t = [], 0.0
    arte = [("talk", 5, 30), ("laugh", 1.5, 7), ("cough", 2, 4), ("bump", 1.5, 3), ("belt_adjust", 1.5, 4),
            ("rough_road", 10, 40), ("stress", 30, 60), ("laugh", 1.5, 7), ("cough", 2, 4)]
    while t < minutes * 60:
        d = float(r.uniform(30, 120)); parts.append(f"normal:{d:.1f}"); t += d
        k, a, b = arte[int(r.integers(len(arte)))]; d = float(r.uniform(a, b)); parts.append(f"{k}:{d:.1f}"); t += d
    parts.append("normal:20")
    return ",".join(parts)


def run_episode(args):
    """Replay one episode through the ECU. Returns per-packet state/class and processing times."""
    sid, scenario, seed, mode, real = args
    from ecu.pipeline import MedicalEcu
    rs = None
    if real:
        from ml.datasets.real_sources import RealSources
        rs = RealSources(real, split="test")
    ep = make_episode(scenario, Subject.random(sid), seed=seed, real=rs)
    ecu = MedicalEcu(**MODES[mode])
    st, cl, ms, resp, hr = (np.zeros(ep.n, np.int8) for _ in range(5))
    ms = np.zeros(ep.n, np.float32); resp = np.zeros(ep.n, np.float32)
    for i, s in enumerate(ep.samples()):
        a = ecu.feed(s); st[i], cl[i], ms[i], resp[i] = a.state, a.event_class, a.proc_ms, a.features.get("resp_rpm", 0)
    return dict(sid=sid, scenario=scenario, mode=mode, events=ep.events, kind=ep.kind.astype(str), state=st, cls=cl, ms=ms,
                resp=resp, resp_true=ep.subject.resp_rpm)


def score(run):
    """Event-level results for one replayed episode."""
    n = len(run["state"]); t = (np.arange(n) + 1) * PKT_S
    alarm = (run["state"] == S.ALERT) | (run["state"] == S.UNRESPONSIVE)
    rows = []
    for e in run["events"]:
        w = (t >= e.t_on) & (t <= e.t_off + 3)
        row = dict(mode=run["mode"], subject=run["sid"], kind=e.kind, label=e.label, duration_s=round(e.t_off - e.t_on, 1))
        if e.kind in EXPECT:
            ok = w & alarm & (run["cls"] == EXPECT[e.kind])
            idx = np.flatnonzero(ok)
            row.update(detected=bool(len(idx)), latency_s=round(float(t[idx[0]] - e.t_ref), 2) if len(idx) else None,
                       unresponsive=bool(np.any(w & (run["state"] == S.UNRESPONSIVE))),
                       wrong_class=bool(np.any(w & alarm & (run["cls"] != EXPECT[e.kind]))))
        elif e.label == "fault":
            idx = np.flatnonzero(w & (run["state"] == S.UNKNOWN))
            row.update(detected=bool(len(idx)), latency_s=round(float(t[idx[0]] - e.t_on), 2) if len(idx) else None,
                       false_emergency=bool(np.any(((t >= e.t_on) & (t <= e.t_off + 5)) & alarm)))
        else:                                                   # artefact / stress: must not alarm
            w2 = (t >= e.t_on) & (t <= e.t_off + 6)
            row.update(false_alarm=bool(np.any(w2 & alarm)), checking=bool(np.any(w2 & (run["state"] == S.CHECKING))))
        rows.append(row)
    return rows


def onsets(mask):
    return int(np.sum(mask[1:] & ~mask[:-1]) + (1 if len(mask) and mask[0] else 0))


def pmap(fn, args, jobs):
    if jobs > 1:
        import multiprocessing as mp                      # "spawn": safe after OpenMP threads (and what Windows uses)
        with mp.get_context("spawn").Pool(jobs) as p: return p.map(fn, args, chunksize=1)
    return [fn(a) for a in args]


# ------------------------------------------------------------------------------------------- figures
def _style(ax):
    for s in ("top", "right"): ax.spines[s].set_visible(False)
    for s in ("left", "bottom"): ax.spines[s].set_color(INK2)
    ax.tick_params(colors=INK2, labelsize=9); ax.yaxis.label.set_color(INK); ax.xaxis.label.set_color(INK)
    ax.grid(axis="y", color=GRID, lw=0.8); ax.set_axisbelow(True)


def fig_confusion(cm, classes, path):
    import matplotlib.pyplot as plt
    from matplotlib.colors import LinearSegmentedColormap
    cmn = cm / cm.sum(1, keepdims=True)
    fig, ax = plt.subplots(figsize=(4.6, 3.9))
    im = ax.imshow(cmn, cmap=LinearSegmentedColormap.from_list("b", ["#ffffff", "#257de0", "#0b3d7a"]), vmin=0, vmax=1)
    for i in range(len(classes)):
        for j in range(len(classes)):
            ax.text(j, i, f"{100 * cmn[i, j]:.1f}%\n({cm[i, j]})", ha="center", va="center", fontsize=8, color="white" if cmn[i, j] > 0.55 else INK)
    ax.set_xticks(range(len(classes)), classes); ax.set_yticks(range(len(classes)), classes)
    ax.set_xlabel("predicted"); ax.set_ylabel("true"); ax.set_title("Window classification (test drivers)", fontsize=10, color=INK)
    ax.tick_params(labelsize=9, colors=INK2)
    fig.colorbar(im, ax=ax, fraction=0.046, label="share of true class"); fig.tight_layout(); fig.subplots_adjust(left=0.2)
    fig.savefig(path, dpi=160); plt.close(fig)


def fig_latency(ev, path):
    import matplotlib.pyplot as plt
    kinds = [k for k in ("seizure", "pause", "vt", "vf", "leads_off", "flatline", "packet_loss", "saturation", "imu_error")
             if any(r["kind"] == k and r.get("latency_s") is not None for r in ev)]
    fig, ax = plt.subplots(figsize=(7.5, 3.6)); rng = np.random.default_rng(0)
    for i, k in enumerate(kinds):
        v = np.array([r["latency_s"] for r in ev if r["kind"] == k and r.get("latency_s") is not None])
        ax.scatter(i + rng.uniform(-0.18, 0.18, len(v)), v, s=14, color=COLORS[0], alpha=0.6, lw=0, label="event" if i == 0 else None)
        ax.plot([i - 0.3, i + 0.3], [np.median(v)] * 2, color=INK, lw=2, label="median" if i == 0 else None)
        ax.plot([i - 0.3, i + 0.3], [TARGET_S[k]] * 2, color=COLORS[1], lw=2, ls="--", label="target" if i == 0 else None)
    ax.set_xticks(range(len(kinds)), [k.replace("_", "\n") for k in kinds]); ax.set_ylabel("detection latency (s)")
    ax.set_title("Event onset -> ALERT (medical) or UNKNOWN (sensor fault)", fontsize=10, color=INK)
    _style(ax); ax.legend(frameon=False, fontsize=8, loc="upper right"); fig.tight_layout(); fig.savefig(path, dpi=160); plt.close(fig)


def fig_ablation(summary, path):
    import matplotlib.pyplot as plt
    kinds = ["seizure", "pause", "vt", "vf"]; modes = [m for m in MODES if any(s["mode"] == m for s in summary)]
    fig, ax = plt.subplots(figsize=(6.5, 2.9)); w = 0.8 / len(modes)
    for j, m in enumerate(modes):
        vals = [next((s["sensitivity"] for s in summary if s["mode"] == m and s["kind"] == k), 0) for k in kinds]
        ax.bar(np.arange(len(kinds)) + (j - (len(modes) - 1) / 2) * w, vals, w * 0.92, color=COLORS[j], label=m)
    ax.set_xticks(range(len(kinds)), kinds); ax.set_ylabel("event sensitivity"); ax.set_ylim(0, 1.05)
    ax.set_title("Ablation: medical rules and model", fontsize=10, color=INK)
    _style(ax); ax.legend(frameon=False, fontsize=8, ncol=len(modes), loc="upper center", bbox_to_anchor=(0.5, -0.12))
    fig.tight_layout(); fig.savefig(path, dpi=160); plt.close(fig)


def fig_example(kind, scenario, sid, path, real=None):
    import matplotlib.pyplot as plt
    from ecu.pipeline import MedicalEcu
    ep = make_episode(scenario, Subject.random(sid), seed=1, real=real)
    ecu = MedicalEcu(); st, pr = [], []
    for s in ep.samples():
        a = ecu.feed(s); st.append(a.state); pr.append([a.probs.get(c, 0) for c in ("cardiac", "seizure", "artefact")])
    st, pr = np.array(st), np.array(pr); t = (np.arange(ep.n) + 1) * PKT_S
    te = np.arange(len(ep.ecg)) / 250; ti = np.arange(len(ep.imu)) / 100
    fig, ax = plt.subplots(4, 1, figsize=(8, 6.2), sharex=True, gridspec_kw=dict(height_ratios=[1.3, 1, 1, 0.9]))
    ax[0].plot(te, ep.ecg, lw=0.5, color=COLORS[0]); ax[0].set_ylabel("ECG\n(ADC counts)")
    acc = ep.imu[:, :3] / 8192.0
    ax[1].plot(ti, np.linalg.norm(acc - acc.mean(0), axis=1), lw=0.6, color=COLORS[0]); ax[1].set_ylabel("|acc - mean|\n(g)")
    for j, c in enumerate(("cardiac", "seizure", "artefact")): ax[2].plot(t, pr[:, j], lw=1.5, color=COLORS[j + 1 if j else 1], label=f"p({c})")
    ax[2].set_ylabel("model\nprobability"); ax[2].set_ylim(-0.05, 1.05); ax[2].legend(frameon=False, fontsize=7, ncol=3, loc="upper left")
    ax[3].step(t, st, where="post", color=INK, lw=1.5)
    ax[3].set_yticks([0, 1, 2, 3, 4], ["NORMAL", "CHECKING", "ALERT", "UNRESP.", "UNKNOWN"], fontsize=7); ax[3].set_ylabel("ECU state")
    for e in ep.events:
        for a_ in ax: a_.axvspan(e.t_on, e.t_off, color=COLORS[3], alpha=0.15, lw=0)
    ax[3].set_xlabel("time (s)  (shaded = true event)")
    for a_ in ax: _style(a_)
    ax[0].set_title(f"Example: {kind}", fontsize=10, color=INK); fig.tight_layout(); fig.savefig(path, dpi=150); plt.close(fig)


# ------------------------------------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--quick", action="store_true", help="few drivers, 0.5 h of false-alarm driving")
    ap.add_argument("--real", action="store_true", help="use held-out real segments (data/segments)")
    ap.add_argument("--fa-hours", type=float, default=3.0, help="hours of normal driving for the false-alarm rate")
    ap.add_argument("--modes", default="model+rules,rules only,model only")
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    a = ap.parse_args()
    import matplotlib; matplotlib.use("Agg")
    RES.mkdir(parents=True, exist_ok=True)
    real = str(SEG) if a.real else None
    test_subj = list(dataset.TEST_SUBJECTS)[:6 if a.quick else None]
    fa_subj = list(dataset.FA_SUBJECTS)[:4 if a.quick else None]
    fa_hours = 0.5 if a.quick else a.fa_hours
    modes = [m.strip() for m in a.modes.split(",")]
    model_ok = (ROOT / "ml/models/medical_model.joblib").exists()
    if not model_ok:
        print("no model found -> only 'rules only' (run python ml/train.py first)"); modes = ["rules only"]
    t0 = time.time(); out = {}

    # 1) window-level classification
    if model_ok:
        import joblib
        from sklearn.metrics import confusion_matrix, precision_recall_fscore_support
        tag = f"{'real' if real else 'synth'}_{len(test_subj)}"
        print(f"[1/4] window features for {len(test_subj)} test drivers ...")
        X, y, kind, subj = dataset.build(test_subj, real_dir=real, split="test", jobs=a.jobs, cache=ROOT / "data/features" / f"test_{tag}.npz")
        lines = ["model,class,sensitivity,precision,f1,support"]
        for name, fn in (("gradient_boosting", "medical_model.joblib"), ("random_forest", "medical_model_rf.joblib")):
            p = ROOT / "ml/models" / fn
            if not p.exists(): continue
            d = joblib.load(p); clf = d["model"]
            yp = clf.predict(X)
            pr, rc, f1, sup = precision_recall_fscore_support(y, yp, labels=CLASSES, zero_division=0)
            for c, a1, b1, c1, s1 in zip(CLASSES, rc, pr, f1, sup): lines.append(f"{name},{c},{a1:.3f},{b1:.3f},{c1:.3f},{s1}")
            cm = confusion_matrix(y, yp, labels=CLASSES)
            (RES / f"confusion_{name}.csv").write_text("true\\pred," + ",".join(CLASSES) + "\n" + "".join(f"{c}," + ",".join(map(str, r)) + "\n" for c, r in zip(CLASSES, cm)))
            if name == "gradient_boosting": fig_confusion(cm, CLASSES, RES / "confusion_matrix.png")
            tt = time.perf_counter()
            for i in range(200): clf.predict_proba(X[i:i + 1])
            out[f"predict_ms_{name}"] = (time.perf_counter() - tt) / 200 * 1000
        (RES / "window_metrics.csv").write_text("\n".join(lines) + "\n")
        print("   " + "\n   ".join(lines))

    # 2) events (medical, artefacts, faults) end to end
    print(f"[2/4] end-to-end replay of test events, modes: {', '.join(modes)} ...")
    jobs_ev = [(s, sc, k, m, real) for m in modes for s in test_subj for k, sc in enumerate(dataset.plan(s) + FAULT_PLAN)]
    runs = pmap(run_episode, jobs_ev, a.jobs)
    events = [r for run in runs for r in score(run)]
    keys = ["mode", "subject", "kind", "label", "duration_s", "detected", "latency_s", "unresponsive", "wrong_class", "false_emergency", "false_alarm", "checking"]
    (RES / "events.csv").write_text(",".join(keys) + "\n" + "".join(",".join("" if r.get(k) is None else str(r.get(k)) for k in keys) + "\n" for r in events))
    summary = []
    for m in modes:
        for k in ("seizure", "pause", "vt", "vf", "leads_off", "flatline", "packet_loss", "saturation", "imu_error"):
            rr = [r for r in events if r["mode"] == m and r["kind"] == k]
            if not rr: continue
            lat = np.array([r["latency_s"] for r in rr if r.get("latency_s") is not None])
            s = dict(mode=m, kind=k, n=len(rr), sensitivity=round(np.mean([r["detected"] for r in rr]), 3),
                     median_s=round(float(np.median(lat)), 2) if len(lat) else None, p95_s=round(float(np.percentile(lat, 95)), 2) if len(lat) else None,
                     target_s=TARGET_S[k], within_target=round(float(np.mean([r.get("latency_s") is not None and r["latency_s"] <= TARGET_S[k] for r in rr])), 3),
                     unresponsive=round(np.mean([r.get("unresponsive", False) for r in rr]), 3) if k in EXPECT else None,
                     wrong_class_or_false_emergency=round(np.mean([bool(r.get("wrong_class") or r.get("false_emergency")) for r in rr]), 3))
            summary.append(s)
        for k in ("laugh", "cough", "bump", "belt_adjust", "rough_road", "stress"):
            rr = [r for r in events if r["mode"] == m and r["kind"] == k]
            if rr: summary.append(dict(mode=m, kind=k, n=len(rr), false_alarm_rate=round(np.mean([r["false_alarm"] for r in rr]), 3),
                                       checking_rate=round(np.mean([r["checking"] for r in rr]), 3)))
    cols = ["mode", "kind", "n", "sensitivity", "median_s", "p95_s", "target_s", "within_target", "unresponsive", "wrong_class_or_false_emergency", "false_alarm_rate", "checking_rate"]
    (RES / "detection_summary.csv").write_text(",".join(cols) + "\n" + "".join(",".join("" if s.get(c) is None else str(s.get(c)) for c in cols) + "\n" for s in summary))
    for s in summary: print("   " + "  ".join(f"{c}={s[c]}" for c in cols if s.get(c) is not None))
    fig_latency([r for r in events if r["mode"] == "model+rules" or modes == ["rules only"]], RES / "latency.png")
    if len(modes) > 1: fig_ablation(summary, RES / "ablation_sensitivity.png")

    # 3) false alarms per hour on long drives without medical events
    print(f"[3/4] false alarms on {fa_hours:.1f} h of driving with artefacts ...")
    minutes = fa_hours * 60 / len(fa_subj)
    fa_runs = pmap(run_episode, [(s, fa_scenario(s, minutes), 99, m, real) for m in modes for s in fa_subj], a.jobs)
    fa_lines = ["mode,hours,alert_onsets,alerts_per_hour,checking_onsets,checking_per_hour,unknown_onsets,artefact_events"]
    for m in modes:
        rr = [r for r in fa_runs if r["mode"] == m]
        hrs = sum(len(r["state"]) for r in rr) * PKT_S / 3600
        al = sum(onsets((r["state"] == S.ALERT) | (r["state"] == S.UNRESPONSIVE)) for r in rr)
        ch = sum(onsets(r["state"] == S.CHECKING) for r in rr)
        un = sum(onsets(r["state"] == S.UNKNOWN) - 1 for r in rr)            # minus the start-up warm-up
        na = sum(len(r["events"]) for r in rr)
        fa_lines.append(f"{m},{hrs:.2f},{al},{al / hrs:.2f},{ch},{ch / hrs:.1f},{un},{na}")
    (RES / "false_alarms.csv").write_text("\n".join(fa_lines) + "\n"); print("   " + "\n   ".join(fa_lines))

    # 4) runtime + breathing
    print("[4/4] runtime, breathing, example figures ...")
    allms = np.concatenate([r["ms"] for r in runs + fa_runs if r["mode"] == modes[0]])
    rt = dict(updates=len(allms), mean_ms=float(allms.mean()), p50_ms=float(np.percentile(allms, 50)), p95_ms=float(np.percentile(allms, 95)),
              p99_ms=float(np.percentile(allms, 99)), max_ms=float(allms.max()), budget_ms=20.0, share_over_budget=float(np.mean(allms > 20)))
    rt.update({k: v for k, v in out.items()})
    (RES / "runtime.csv").write_text("metric,value\n" + "".join(f"{k},{v:.4g}\n" for k, v in rt.items()))
    print("   runtime: " + ", ".join(f"{k}={v:.3g}" for k, v in rt.items()))
    br = []
    for r in fa_runs:
        if r["mode"] != modes[0]: continue
        q = (r["kind"] == "normal"); q[:400] = False
        br.append(np.abs(r["resp"][q] - r["resp_true"]))
    br = np.concatenate(br) if br else np.zeros(1)
    (RES / "breathing.csv").write_text(f"metric,value\nmae_rpm,{br.mean():.2f}\nmedian_abs_err_rpm,{np.median(br):.2f}\nwithin_3rpm,{np.mean(br <= 3):.3f}\n")
    print(f"   breathing rate error: MAE {br.mean():.1f} /min, within 3/min {100 * np.mean(br <= 3):.0f} %")
    rs = None
    if real:
        from ml.datasets.real_sources import RealSources
        rs = RealSources(real, "test")
    for kind, sc in (("seizure", "normal:25,seizure:30,normal:10"), ("pause", "normal:25,pause:10,normal:10"), ("vt", "normal:25,vt:15,normal:10"),
                     ("vf", "normal:25,vf:15,normal:10"), ("laughter", "normal:25,laugh:6,normal:10,cough:3,normal:10"), ("leads_off", "normal:25,leads_off:5,normal:12")):
        fig_example(kind, sc, test_subj[0], RES / f"example_{kind}.png", rs)

    # summary.md
    md = ["# Medical ECU — evaluation results", "", f"Generated by `python ml/evaluate.py{' --quick' if a.quick else ''}{' --real' if a.real else ''}` "
          f"({time.strftime('%Y-%m-%d %H:%M')}, {time.time() - t0:.0f} s). Test drivers: {len(test_subj)}; false-alarm driving: {fa_hours:.1f} h.", ""]
    for name in ("window_metrics.csv", "detection_summary.csv", "false_alarms.csv", "runtime.csv", "breathing.csv"):
        txt = (RES / name).read_text().strip().splitlines()
        md += [f"## {name}", "", "| " + " | ".join(txt[0].split(",")) + " |", "|" + "---|" * len(txt[0].split(","))]
        md += ["| " + " | ".join(l.split(",")) + " |" for l in txt[1:]] + [""]
    (RES / "summary.md").write_text("\n".join(md))
    print(f"done in {time.time() - t0:.0f} s -> {RES.relative_to(ROOT)}/")


if __name__ == "__main__":
    main()
