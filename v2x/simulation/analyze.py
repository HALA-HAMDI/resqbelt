#!/usr/bin/env python3
"""ResQBelt V2X analysis: tables (mean +/- 95 % CI, CSV + markdown), IEEE figures (PDF + PNG), paper text.
   python3 analyze.py                 (reads results/raw.csv, results/runs/*/lat.csv, old results/ctl_* runs)
   python3 analyze.py --bg 5          (background level of the main sweep, default: the most used one)
Outputs in results/analysis/: table_main.{csv,md}, table_attack.{csv,md}, table_controller.{csv,md},
table_calibration.md, fig_*.pdf/png, paper_text.md"""
import argparse, glob, json, math, os
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

HERE = os.path.dirname(os.path.abspath(__file__))
RES = os.path.join(HERE, "results")
OUT = os.path.join(RES, "analysis")
CFG_LABEL = {"c1": "RSU OK, no priority", "c2": "RSU OK, priority", "c3": "RSU failed, V2V relay + priority",
             "c2r": "RSU OK, priority, dual-path eCall", "c3r": "RSU failed, relay + priority, dual-path eCall"}
CFG_STYLE = {"c1": dict(color="#d62728", ls="-", marker="o"), "c2": dict(color="#1f77b4", ls="--", marker="s"),
             "c3": dict(color="#2ca02c", ls="-.", marker="^"), "c2r": dict(color="#9ecae1", ls=":", marker="D"),
             "c3r": dict(color="#a1d99b", ls=":", marker="v")}
BASE = ("c1", "c2", "c3")                                 # configs shown in the latency / PDR / eCall figures
CTL_RUNS = {"off": ["adapt0_s*", "probe_adapt0"], "binary": ["ctl_binary_s*"], "gradual": ["ctl_gradual_s*"]}
T975 = [12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228, 2.201, 2.179, 2.160, 2.145,
        2.131, 2.120, 2.110, 2.101, 2.093, 2.086, 2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042]

plt.rcParams.update({"font.size": 8, "axes.labelsize": 8, "legend.fontsize": 7, "xtick.labelsize": 7,
                     "ytick.labelsize": 7, "font.family": "serif", "axes.grid": True, "grid.alpha": 0.3,
                     "savefig.bbox": "tight", "savefig.pad_inches": 0.02})
W = 3.5                                                   # IEEE single column width (inches)


def ci(x):
    """mean and half-width of the 95 % confidence interval (Student t)."""
    x = np.asarray([v for v in x if v == v], dtype=float)
    if len(x) == 0:
        return float("nan"), float("nan"), 0
    if len(x) == 1:
        return float(x[0]), float("nan"), 1
    h = T975[min(len(x) - 1, 30) - 1] * x.std(ddof=1) / math.sqrt(len(x))
    return float(x.mean()), float(h), len(x)


def fmt(m, h, d=1):
    if m != m:
        return "-"
    return f"{m:.{d}f}" if h != h else f"{m:.{d}f} ± {h:.{d}f}"


def save(fig, name):
    for ext in ("pdf", "png"):
        fig.savefig(os.path.join(OUT, f"{name}.{ext}"), dpi=300)
    plt.close(fig)
    print("  figure", name)


def md_table(df, path, title):
    with open(path, "w") as f:
        f.write(f"### {title}\n\n| " + " | ".join(df.columns) + " |\n|" + "---|" * len(df.columns) + "\n")
        for _, r in df.iterrows():
            f.write("| " + " | ".join(str(v) for v in r.values) + " |\n")


# ---------------------------------------------------------------- old controller runs (small topology)
def old_run(d):
    t0 = json.load(open(os.path.join(d, "t0.json")))["t0_ms"]
    pos = pd.read_csv(os.path.join(d, "positions.csv"))
    tx = pd.read_csv(os.path.join(d, "ego_tx.csv"))
    ego = pos[pos.veh == 0][["wall_ms", "x", "y"]]
    delays, n_ok, n_rx = [], 0, 0
    for f in glob.glob(os.path.join(d, "rx_car*.csv")):
        veh = int(os.path.basename(f)[6:-4]) - 1
        p = pos[pos.veh == veh].merge(ego, on="wall_ms", suffixes=("", "_e"))
        if p.empty:
            continue
        d0 = (((p.x - p.x_e) ** 2 + (p.y - p.y_e) ** 2) ** 0.5).iloc[(p.wall_ms - t0).abs().to_numpy().argmin()]
        if d0 > 300:
            continue
        r = pd.read_csv(f)
        ok = r[r.status == "ok"].merge(tx, on="seq")
        delays += list(ok.rx_ms - ok.tx_ms)
        n_ok += len(ok); n_rx += 1
    bg = pd.read_csv(os.path.join(d, "bg_rx_car4.csv")) if os.path.exists(os.path.join(d, "bg_rx_car4.csv")) else None
    ctl = pd.read_csv(os.path.join(d, "ctl_rsu.csv")) if os.path.exists(os.path.join(d, "ctl_rsu.csv")) else None
    ch = 0
    if ctl is not None and len(ctl):
        lv = ctl.state.astype(str) + "/" + (ctl.level.astype(str) if "level" in ctl.columns else "0")
        ch = int((lv != lv.shift()).sum() - 1)
    return dict(run=os.path.basename(d), p50=float(np.percentile(delays, 50)) if delays else float("nan"),
                p95=float(np.percentile(delays, 95)) if delays else float("nan"),
                pdr=100.0 * n_ok / (len(tx) * n_rx) if n_rx else float("nan"),
                bg=float(bg.bytes.iloc[1:-1].mean() * 8 / 1e6) if bg is not None and len(bg) > 2 else float("nan"),
                changes=ch)


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bg", type=float, default=None)
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    raw = pd.read_csv(os.path.join(RES, "raw.csv"))
    main_runs = raw[raw.attack == 0]
    bg = a.bg if a.bg is not None else float(main_runs.bg_mbps.mode().iloc[0])
    M = main_runs[main_runs.bg_mbps == bg].copy()
    ECALL_WIN = 18000.0                                   # eCall not acknowledged in the run -> counted as 18 s
    M["ecall_ack_c"] = M.ecall_ack_ms.fillna(ECALL_WIN)
    M["relay_per_msg"] = M.relay_tx / M.hz_sent
    dens = sorted(int(d) for d in M.density.unique())
    cfgs = [c for c in ("c1", "c2", "c3", "c2r", "c3r") if c in set(M.config)]
    base = [c for c in BASE if c in cfgs]
    print(f"{len(M)} sweep runs (background {bg:g} Mbit/s), densities {dens}, configs {cfgs}, "
          f"seeds per cell: {M.groupby(['density', 'config']).size().min()}-{M.groupby(['density', 'config']).size().max()}")

    # ---------- main table
    rows, num = [], {}
    for d in dens:
        for c in cfgs:
            g = M[(M.density == d) & (M.config == c)]
            if g.empty:
                continue
            k, n = int(g.warn_ok.sum()), int(g.warn_n.sum())
            e = {key: ci(g[col]) for key, col in [("pdr", "hz_pdr"), ("p50", "hz_p50_ms"), ("p95", "hz_p95_ms"),
                                                  ("ack", "ecall_ack_c"), ("att", "ecall_attempts"),
                                                  ("a2", "ecall_ack_2s"), ("bg", "bg_radio_mbps"),
                                                  ("w1", "bg_wired1_mbps"), ("w2", "bg_wired2_mbps"),
                                                  ("rel", "hz_via_relay_pct"), ("cpu", "cpu_idle_median"),
                                                  ("lead", "warn_lead_s"), ("rpm", "relay_per_msg")]}
            num[(d, c)] = dict(n=len(g), warn_k=k, warn_n=n, ack_median=float(g.ecall_ack_c.median()),
                               ack_q1=float(g.ecall_ack_c.quantile(.25)), ack_q3=float(g.ecall_ack_c.quantile(.75)),
                               acked=int(g.ecall_acked.sum()), relay_tx=float(g.relay_tx.mean()),
                               **{key: v[0] for key, v in e.items()}, **{key + "_h": v[1] for key, v in e.items()})
            rows.append({"Density (veh/km)": d, "Config": CFG_LABEL[c], "Runs": len(g),
                         "Hazard PDR (%)": fmt(100 * e["pdr"][0], 100 * e["pdr"][1]),
                         "Hazard p50 (ms)": fmt(*e["p50"][:2], 2), "Hazard p95 (ms)": fmt(*e["p95"][:2], 1),
                         "Warned before 100 m": f"{k}/{n} ({100 * k / n:.0f} %)" if n else "-",
                         "Warning lead (s)": fmt(*e["lead"][:2], 1),
                         "eCall ACK median (ms)": f"{g.ecall_ack_c.median():.1f}",
                         "eCall not ACKed in 18 s (runs)": int((g.ecall_acked == 0).sum()),
                         "eCall ACK mean (ms)": fmt(*e["ack"][:2], 0),
                         "eCall attempts": fmt(*e["att"][:2], 2),
                         "eCall ACK ≤ 2 s (%)": fmt(100 * e["a2"][0], 100 * e["a2"][1], 0),
                         "Radio BG (Mbit/s)": fmt(*e["bg"][:2], 2),
                         "Wired BG rsu1/rsu2 (Mbit/s)": f"{fmt(e['w1'][0], float('nan'), 2)} / {fmt(e['w2'][0], float('nan'), 2)}",
                         "Hazard via relay (%)": fmt(*e["rel"][:2], 1),
                         "Relayed copies per warning": fmt(*e["rpm"][:2], 1),
                         "CPU idle (%)": fmt(*e["cpu"][:2], 0)})
    T = pd.DataFrame(rows)
    T.to_csv(os.path.join(OUT, "table_main.csv"), index=False)
    md_table(T, os.path.join(OUT, "table_main.md"), f"Main results (mean ± 95 % CI over seeds, background {bg:g} Mbit/s; "
             f"an eCall not acknowledged within the run counts as 18 s)")
    print("  table table_main")

    # ---------- attack table
    A = raw[raw.attack == 1].copy()
    if len(A):
        A["flood_set"] = [json.load(open(os.path.join(RES, "runs", r, "atk_meta.json")))["flood_pps"]
                          if os.path.exists(os.path.join(RES, "runs", r, "atk_meta.json")) else float("nan") for r in A.run]
    if len(A):
        ta = pd.DataFrame([{
            "Flood set (frames/s)": f"{fs:g}", "CPU idle (%)": fmt(*ci(A.cpu_idle_median)[:2], 0),
            "Runs": len(A), "Harmful receptions": int(A.atk_receptions.sum()),
            "Harmful accepted": int(A.atk_accepted.sum()),
            "Rejected (%)": fmt(*ci(A.atk_reject_pct)[:2], 2),
            "seq_replay accepted (genuine bytes)": int(A.atk_seq_replay_accepted.sum()),
            "Flood rate achieved (frames/s)": fmt(*ci(A.flood_pps)[:2], 0),
            "PDR flood / no flood (%)": f"{fmt(*[100 * v for v in ci(A.flood_pdr)[:2]])} / {fmt(*[100 * v for v in ci(A.noflood_pdr)[:2]])}",
            "p50 flood / no flood (ms)": f"{fmt(*ci(A.flood_p50_ms)[:2], 2)} / {fmt(*ci(A.noflood_p50_ms)[:2], 2)}",
            "p95 flood / no flood (ms)": f"{fmt(*ci(A.flood_p95_ms)[:2], 1)} / {fmt(*ci(A.noflood_p95_ms)[:2], 1)}"}
            for fs, A in A.groupby("flood_set")])
        ta.to_csv(os.path.join(OUT, "table_attack.csv"), index=False)
        md_table(ta, os.path.join(OUT, "table_attack.md"), "Attacker station (density 30 veh/km, config c2)")
        print("  table table_attack")

    # ---------- controller (old small-topology runs, 40 Mbit/s background)
    C = {}
    for mode, pats in CTL_RUNS.items():
        dirs = sorted({d for p in pats for d in glob.glob(os.path.join(RES, p)) if os.path.isdir(d)})
        rs = []
        for d in dirs:
            try:
                rs.append(old_run(d))
            except Exception as e:
                print(f"  ! skipped {d}: {e!r}")
        if rs:
            C[mode] = pd.DataFrame(rs)
    if C:
        tc = pd.DataFrame([{"Mode": m, "Runs": f"{len(r)} ({', '.join(r.run)})",
                            "Hazard p50 (ms)": fmt(*ci(r.p50)[:2], 1), "Hazard p95 (ms)": fmt(*ci(r.p95)[:2], 1),
                            "PDR (%)": fmt(*ci(r.pdr)[:2], 1), "Background (Mbit/s)": fmt(*ci(r.bg)[:2], 1),
                            "Level changes": fmt(*ci(r.changes)[:2], 1)} for m, r in C.items()])
        tc.to_csv(os.path.join(OUT, "table_controller.csv"), index=False)
        md_table(tc, os.path.join(OUT, "table_controller.md"),
                 "Congestion detection with automatic reconfiguration, 6-node topology, 40 Mbit/s radio background "
                 "(mean ± 95 % CI)")
        print("  table table_controller")

    # ---------- calibration table (60 cars, config c1, seed 1)
    cal = main_runs[(main_runs.density == 60) & (main_runs.config == "c1") & (main_runs.seed == 1)].sort_values("bg_mbps")
    if cal.bg_mbps.nunique() > 1:
        tcal = pd.DataFrame({"Radio BG offered (Mbit/s)": cal.bg_mbps,
                             "Received (Mbit/s)": [f"{v:.2f}" if v == v else "–" for v in cal.bg_radio_mbps],
                             "Hazard p50 (ms)": cal.hz_p50_ms.round(2), "Hazard p95 (ms)": cal.hz_p95_ms.round(1),
                             "PDR (%)": (100 * cal.hz_pdr).round(1), "CPU idle (%)": cal.cpu_idle_median.round(0)})
        md_table(tcal, os.path.join(OUT, "table_calibration.md"),
                 "Emulator calibration (60 vehicles, config c1, one seed only: seed 1)")
        print("  table table_calibration")

    # ---------- figure 1: latency CDF per config
    fig, ax = plt.subplots(figsize=(W, 2.3))
    cdf_q = {}
    for c in base:
        L = [pd.read_csv(os.path.join(RES, "runs", r, "lat.csv")) for r in M[M.config == c].run
             if os.path.exists(os.path.join(RES, "runs", r, "lat.csv"))]
        if not L:
            continue
        x = np.sort(pd.concat(L).delay_ms.dropna().clip(lower=0.05).to_numpy())
        cdf_q[c] = (np.percentile(x, 50), np.percentile(x, 95), 100.0 * (x < 100).mean())
        st = CFG_STYLE[c]
        ax.plot(x, np.arange(1, len(x) + 1) / len(x), color=st["color"], ls=st["ls"], lw=1.2, label=CFG_LABEL[c])
    ax.set_xscale("log"); ax.set_xlabel("Hazard warning latency (ms)"); ax.set_ylabel("CDF")
    ax.axvline(100, color="grey", lw=0.6, ls=":"); ax.legend(loc="lower right"); ax.set_ylim(0, 1.01)
    save(fig, "fig_latency_cdf")

    # ---------- figure 2: PDR vs density
    fig, ax = plt.subplots(figsize=(W, 2.1))
    for c in base:
        m = [100 * num[(d, c)]["pdr"] for d in dens if (d, c) in num]
        h = [100 * (num[(d, c)]["pdr_h"] if num[(d, c)]["pdr_h"] == num[(d, c)]["pdr_h"] else 0) for d in dens if (d, c) in num]
        st = CFG_STYLE[c]
        ax.errorbar([d for d in dens if (d, c) in num], m, yerr=[h, [min(x, 100 - y) for x, y in zip(h, m)]],
                    capsize=2, lw=1.2, ms=4, label=CFG_LABEL[c], **st)                 # a PDR cannot exceed 100 %
    ax.set_ylim(top=100.5)
    ax.set_xlabel("Vehicle density (veh/km, both directions)"); ax.set_ylabel("Hazard PDR within 300 m (%)")
    ax.set_xticks(dens); ax.legend(loc="best")
    save(fig, "fig_pdr_density")

    # ---------- figure 3: eCall ACK time (median, IQR)
    fig, ax = plt.subplots(figsize=(W, 2.2))
    wbar = 0.8 / len(base)
    for k, c in enumerate(base):
        xs = [i + (k - (len(base) - 1) / 2) * wbar for i, d in enumerate(dens) if (d, c) in num]
        med = [num[(d, c)]["ack_median"] for d in dens if (d, c) in num]
        lo = [num[(d, c)]["ack_median"] - num[(d, c)]["ack_q1"] for d in dens if (d, c) in num]
        hi = [num[(d, c)]["ack_q3"] - num[(d, c)]["ack_median"] for d in dens if (d, c) in num]
        ax.bar(xs, med, wbar, yerr=[lo, hi], capsize=2, color=CFG_STYLE[c]["color"], alpha=0.85, label=CFG_LABEL[c],
               error_kw=dict(lw=0.7))
    ax.set_yscale("log"); ax.set_xticks(range(len(dens))); ax.set_xticklabels([f"{d} veh/km" for d in dens])
    ax.axhline(2000, color="grey", lw=0.6, ls=":"); ax.set_ylabel("eCall latency, issue to ACK (ms)")
    ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, fontsize=6, frameon=False)
    save(fig, "fig_ecall")

    # ---------- figure 4: relay (RSU failed) vs RSU OK, both with priority
    if "c2" in cfgs and "c3" in cfgs:
        fig, (a1, a2) = plt.subplots(2, 1, figsize=(W, 3.2), sharex=True)
        for k, c in enumerate(["c2", "c3"]):
            xs = [i + (k - 0.5) * 0.38 for i, d in enumerate(dens)]
            pm = [100 * num[(d, c)]["pdr"] for d in dens]
            ph = [100 * np.nan_to_num(num[(d, c)]["pdr_h"]) for d in dens]
            a1.bar(xs, pm, 0.38, color=CFG_STYLE[c]["color"], alpha=0.85,
                   yerr=[ph, [min(x, 100 - y) for x, y in zip(ph, pm)]], capsize=2, label=CFG_LABEL[c])
            a2.bar(xs, [num[(d, c)]["ack_median"] for d in dens], 0.38, color=CFG_STYLE[c]["color"], alpha=0.85)
        low = min(100 * num[(d, c)]["pdr"] for d in dens for c in ("c2", "c3"))
        a1.set_ylabel("Hazard PDR (%)"); a1.set_ylim(max(0, 10 * math.floor(low / 10) - 10), 100.5)
        a1.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, fontsize=6, frameon=False)
        a2.set_ylabel("eCall ACK median (ms)"); a2.set_xticks(range(len(dens)))
        a2.set_xticklabels([f"{d} veh/km" for d in dens])
        save(fig, "fig_relay_vs_rsu")

    # ---------- figure 4b: single-path vs dual-path eCall
    dual = [c for c in ("c2", "c2r", "c3", "c3r") if c in cfgs]
    if "c2r" in cfgs or "c3r" in cfgs:
        fig, (a1, a2) = plt.subplots(2, 1, figsize=(W, 3.2), sharex=True)
        wb = 0.8 / len(dual)
        for k, c in enumerate(dual):
            xs = [i + (k - (len(dual) - 1) / 2) * wb for i in range(len(dens))]
            short = {"c2": "RSU OK, single path", "c2r": "RSU OK, dual path",
                     "c3": "RSU failed (relay), single path", "c3r": "RSU failed (relay), dual path"}[c]
            a1.bar(xs, [100 * num[(d, c)]["a2"] if (d, c) in num else 0 for d in dens], wb,
                   color=CFG_STYLE[c]["color"], label=short, edgecolor="k", lw=0.3)
            a2.bar(xs, [num[(d, c)]["ack_median"] if (d, c) in num else 0 for d in dens], wb,
                   color=CFG_STYLE[c]["color"], edgecolor="k", lw=0.3)
        a1.set_ylabel("ACK ≤ 2 s (% of runs)"); a1.set_ylim(0, 105)
        a1.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, fontsize=6, frameon=False)
        a2.set_ylabel("eCall ACK median (ms)"); a2.set_yscale("log"); a2.set_xticks(range(len(dens)))
        a2.set_xticklabels([f"{d} veh/km" for d in dens])
        save(fig, "fig_ecall_dual")

    # ---------- figure 5: controller off / binary / gradual
    if C:
        fig, ax = plt.subplots(figsize=(W, 2.1))
        modes = list(C.keys())
        for k, (q, col) in enumerate([("p50", "#1f77b4"), ("p95", "#ff7f0e")]):
            vals = [ci(C[m][q]) for m in modes]
            m_ = [v[0] for v in vals]
            h_ = [np.nan_to_num(v[1]) for v in vals]
            ax.bar([i + (k - 0.5) * 0.38 for i in range(len(modes))], m_, 0.38,
                   yerr=[[min(h, m) for h, m in zip(h_, m_)], h_], capsize=2, color=col, label=f"hazard {q}")
        ax.set_xticks(range(len(modes)))
        ax.set_xticklabels([f"{m}\n(BG {C[m].bg.mean():.1f} Mbit/s)" for m in modes])
        ax.set_ylim(bottom=0); ax.set_xlabel("Reconfiguration mode (40 Mbit/s offered)")
        ax.set_ylabel("Hazard latency (ms)")
        ax.legend(loc="lower center", bbox_to_anchor=(0.5, 1.0), ncol=2, frameon=False)
        save(fig, "fig_controller")

    # ---------- paper text
    hi_d = max(dens)
    g = lambda d, c, k: num.get((d, c), {}).get(k, float("nan"))

    def rng(k, cs, scale=1.0, f=".0f", dd=None):
        v = [scale * g(d, c, k) for d in (dd or dens) for c in cs if (d, c) in num and g(d, c, k) == g(d, c, k)]
        if not v:
            return "-"
        lo, hi = f"{min(v):{f}}", f"{max(v):{f}}"
        return lo if lo == hi else f"{lo}–{hi}"

    bad_cpu = int((M.cpu_idle_median < 20).sum())
    n_unacked = int((M[M.config == "c1"].ecall_acked == 0).sum())
    warn_k = sum(num[(d, "c1")]["warn_k"] for d in dens)
    warn_n = sum(num[(d, "c1")]["warn_n"] for d in dens)
    c3_2s = " / ".join(f"{100 * g(d, 'c3', 'a2'):.0f}" for d in dens)
    lo_d = min(dens)
    base_lo = f"less at low density; median {g(lo_d, 'c1', 'p50'):.1f} ms at {lo_d} veh/km"
    c3r_runs = M[(M.config == "c3r") & (M.density == hi_d)]
    HW_ECALL = "16–63 ms"
    txt = ["# Simulation results — text for the paper (numbers filled in by analyze.py; check and edit)\n"]
    txt.append("## Definitions\n")
    txt.append("- **t0** = start of the minimal-risk manoeuvre (MRM, HAZARD phase): the car starts the safe stop and "
               "sends its first hazard warning. In the real system t0 comes after about 3–5 s of AI detection (on real "
               "belt data: seizure ≈ 3.2–3.7 s, VF-like rhythm ≈ 5 s), plus the 4 s \"Are you OK?\" window when the "
               "driver is still responsive (ALERT); it is skipped when the ECU reports UNRESPONSIVE (direct HAZARD). "
               "If the belt gives no usable signal and the driver's hands are off the wheel for 10 s, the system also "
               "starts the 4 s \"Are you OK?\" window (no-signs-of-life path), so t0 comes about 14 s after the last "
               "sign of life. For the medical-event paths, detection -> first warning ≈ 3–9 s + the radio latency "
               "reported here.\n"
               "- **Hazard-warning latency** = signing by the ego car (during the manoeuvre or once stopped) -> "
               "verified reception by a vehicle.\n"
               "- **eCall latency** = issue of the eCall (first attempt) -> PSAP acknowledgement received by the car. "
               "In the simulation the eCall is issued at t0; in the real system it is issued once the car is stopped "
               "(protocol.yaml: HAZARD 0.5 s + DECEL 5.5 s + 0.5 s, i.e. at most 6.5 s after t0, earlier if the car "
               "is already stopped before the end of DECEL). `--ecall-delay 6.5` reproduces this timing; because the "
               "latency is measured from the issue, the waiting time is not included.\n")
    txt.append("## Figure paragraphs\n")
    if cdf_q:
        s = "; ".join(f"{CFG_LABEL[c]}: median {v[0]:.1f} ms, 95th percentile {v[1]:.1f} ms, "
                      f"{v[2]:.1f} % below 100 ms" for c, v in cdf_q.items())
        txt.append(f"**Latency CDF.** Fig. X shows the distribution of hazard-warning latency for all vehicles within "
                   f"300 m of the stopped car, pooled over densities {', '.join(map(str, dens))} veh/km and "
                   f"{M.seed.nunique()} seeds. {s}. The dotted line marks the 100 ms bound commonly used for "
                   f"safety-critical V2X messages. These values include an emulator baseline of about 4 ms with "
                   f"61 vehicles ({base_lo}; calibration table).\n")
    txt.append(f"**PDR vs density.** Fig. X gives the packet delivery ratio within 300 m: "
               f"{rng('pdr', ['c1', 'c2', 'c2r'], 100, '.1f')} % with the RSU available. Every vehicle approaching from "
               f"100–300 m behind was warned before it came within 100 m of the stopped car "
               f"({warn_k}/{warn_n} per configuration), {rng('lead', cfgs, 1, '.0f')} s "
               f"in advance. The warning is broadcast directly by the ego car, so the RSU outage does not remove "
               f"it; with the RSU failed, {rng('rel', ['c3'], 1, '.0f')} % of the accepted warnings reached vehicles only "
               f"through a relay. The relay also costs channel capacity: {rng('rpm', ['c3'], 1, '.1f', [min(dens)])}, "
               f"{rng('rpm', ['c3'], 1, '.1f', [d for d in dens if d not in (min(dens), hi_d)])} and "
               f"{rng('rpm', ['c3'], 1, '.1f', [hi_d])} relayed copies per warning at {', '.join(map(str, dens))} veh/km, "
               f"and at {hi_d} veh/km the PDR drops to {100 * g(hi_d, 'c3', 'pdr'):.1f} % (against "
               f"{100 * g(hi_d, 'c2', 'pdr'):.1f} % with the RSU available).\n")
    txt.append(f"**eCall and priority.** Fig. X shows the eCall latency. To show the effect of priority, the RSU–PSAP "
               f"backhaul is deliberately overloaded (15 Mbit/s of best-effort traffic on a 10 Mbit/s link); in an "
               f"unloaded network the eCall is fast without priority too. Without priority the eCall needs "
               f"{rng('att', ['c1'], 1, '.1f')} attempts on average (2 s retry), its median latency is "
               f"{rng('ack_median', ['c1'], 0.001, '.1f')} s and only {rng('a2', ['c1'], 100, '.0f')} % of the runs are "
               f"acknowledged within 2 s ({n_unacked} {'run' if n_unacked == 1 else 'runs'} not acknowledged within the 18 s window, counted as 18 s). "
               f"With the HTB priority class the median falls to {rng('ack_median', ['c2'], 1, '.0f')} ms while the "
               f"best-effort background keeps about {g(hi_d, 'c2', 'w1'):.1f} Mbit/s. The remaining slow cases were each "
               f"caused by one radio frame lost between the car and the RSU, which costs the 2 s retry.\n")
    if "c2r" in cfgs or "c3r" in cfgs:
        def pooled(c):
            g_ = M[M.config == c]
            return 100 * g_.ecall_ack_2s.mean(), g_.ecall_attempts.mean(), g_.ecall_ack_c.median(), len(g_)
        parts = []
        for single, dual_ in (("c2", "c2r"), ("c3", "c3r")):
            if single in cfgs and dual_ in cfgs:
                s1, s2 = pooled(single), pooled(dual_)
                parts.append(f"{'with the RSU available' if single == 'c2' else 'with the RSU failed (relay)'}, the share "
                             f"acknowledged within 2 s goes from {s1[0]:.0f} % to {s2[0]:.0f} % (mean attempts "
                             f"{s1[1]:.2f} -> {s2[1]:.2f}, median {s1[2]:.0f} -> {s2[2]:.0f} ms, {s1[3]} runs each)")
        txt.append("**Dual-path eCall.** Each attempt is sent twice (20 ms apart to the RSU, or to the two best relay "
                   "vehicles, with the RSU acknowledging its two most recent senders); the message format and the "
                   "2 s retry are unchanged. Fig. X shows that " + "; ".join(parts) + ".\n")
    txt.append(f"**RSU failure and V2V relay.** When the RSU next to the stopped car is switched off 5 s before t0, "
               f"neighbouring vehicles forward the eCall to the next RSU, 500 m away, with a median latency of "
               f"{rng('ack_median', ['c3'], 1, '.0f')} ms (within 2 s: "
               f"{c3_2s} % at "
               f"{' / '.join(map(str, dens))} veh/km, single path). At {min(dens)} veh/km, in 2 of 5 seeds no vehicle "
               f"within radio range could reach a working RSU for 6–8 s: this coverage gap cannot be removed by "
               f"sending twice; more RSUs, or the eCall also going over the cellular network as in a real car, "
               f"would close it." + (
                   f" With the RSU failed and the dual-path eCall at {hi_d} veh/km, the hazard PDR is "
                   f"{100 * g(hi_d, 'c3r', 'pdr'):.1f} ± {100 * g(hi_d, 'c3r', 'pdr_h'):.1f} % (one run at "
                   f"{100 * c3r_runs.hz_pdr.min():.1f} %) with {g(hi_d, 'c3r', 'rpm'):.1f} relayed copies per warning: "
                   f"sending each eCall twice adds relay load at high density." if len(c3r_runs) else "") + "\n")
    if C:
        cm = {m: (C[m].p50.mean(), C[m].p95.mean(), C[m].bg.mean()) for m in C}
        txt.append("**Congestion detection with automatic reconfiguration.** The roadside monitor measures the probe "
                   "delay (moving average of 10 probes at 10 Hz) and, above 15 ms, reduces the best-effort background "
                   "rate; it reacts to congestion, it does not predict it. Fig. X (6-node topology, 40 Mbit/s offered "
                   "background, 3 seeds per mode): " + "; ".join(f"{m}: p50 {v[0]:.1f} ms, p95 {v[1]:.1f} ms, background "
                                                                f"{v[2]:.1f} Mbit/s" for m, v in cm.items()) +
                   ". The binary mode removes the median delay but its release overshoots and the tail stays "
                   "high; the gradual mode (100/50/25 %, fast decrease, slow increase) has a lower tail on "
                   "average (one seed of three reached 32 ms) while the background keeps part of its throughput.\n")
    if len(A):
        txt.append(f"**Attacks.** The attacker station sent forged, re-signed, unsigned, tampered (including "
                   f"warning -> CANCEL), stale-replayed and malformed frames and a flood of forged frames. None of the "
                   f"{int(A.atk_receptions.sum())} harmful receptions was accepted. " + " ".join(
                       f"With a flood of {fs:g} frames/s ({g_.flood_pps.mean():.0f} achieved), the genuine warnings had "
                       f"a PDR of {100 * g_.flood_pdr.mean():.1f} % and a median latency of {g_.flood_p50_ms.mean():.1f} ms "
                       f"during the flood, against {100 * g_.noflood_pdr.mean():.1f} % and {g_.noflood_p50_ms.mean():.1f} ms "
                       f"without it." for fs, g_ in A.groupby("flood_set")) +
                   f" In the emulation the signature checks of all receivers share the two CPU cores of the VM (with "
                   f"three receivers the 1000 frames/s flood added only about 1 ms). About "
                   f"{int(A.atk_seq_replay_accepted.sum() / max(1, A.flood_set.nunique()))} same-sequence replays per "
                   f"flood level were accepted: they are genuine, fresh frames re-delivered to vehicles that had missed "
                   f"the original, which the rules allow and which carry correct information.\n")
    txt.append("## Consistency with the hardware demo\n")
    txt.append("- **Messages:** the HAZARD_WARNING bytes (27-byte body + 64-byte ECDSA P-256 signature = 91 bytes) are "
               "identical in the simulation and in the live demo. The eCall JSON has the same 12 fields and the same "
               "value vocabulary; in the demo driver_state / event_class come from the ECU at that moment (for "
               "example \"UNKNOWN\" when there is no belt signal), in the simulation they are fixed "
               "(\"UNRESPONSIVE\", \"CARDIAC\"/\"SEIZURE\", mrm_phase \"ECALL\"); hr_bpm and resp_rpm are placeholders "
               "because the simulation has no ECU. In the sweep the eCall is issued at t0 with speed_kmh ≈ 40; in "
               "the demo it is issued once stopped (0 km/h).\n"
               "- **Security rules:** same acceptance rules everywhere: valid signature, |now − timestamp| ≤ 2 s, "
               "sequence number higher than the last one from that station.\n"
               "- **Three radios:** target = IEEE 802.11p / ITS-G5 at 5.9 GHz; simulation = 802.11p OCB on 5745 MHz "
               "(5.9 GHz is disabled in the VM's regulatory database); live demo = ESP-NOW on 2.4 GHz (Wi-Fi channel 1) "
               "between two ESP32. Same message bytes and security rules on all three.\n"
               "- **Repetition rate:** simulation 10 Hz for 6 s then 1 Hz (ETSI DENM-like); live demo 2 Hz during "
               "HAZARD/DECEL then 1 Hz once stopped, because the ESP32 verifies every ECDSA signature in software "
               "(in a 150-frame flood test it verified 20 and its input queue dropped 133).\n"
               "- **Clock:** the live demo sends a signed TIME_BEACON (1 Hz, ECDSA) because the ESP32 has no clock; the "
               "simulation uses the shared VM clock. The ±2 s freshness rule is the same.\n"
               "- **Timing:** both start the hazard warning at the HAZARD phase; the real system issues the eCall once "
               "the car is stopped (at most ≈ 6.5 s later), the simulation at t0, and the eCall latency is measured "
               "from its issue in both cases.\n"
               "- **End of the emergency:** after a reset the demo sends 3 signed CANCEL messages 0.5 s apart; the "
               "simulation does not model the end of the emergency.\n"
               "- **Security of the eCall:** TLS 1.3 + client certificates in the demo; not modelled in the "
               "simulation (plain UDP).")
    if cdf_q:
        txt.append(f"- **Numbers:** hazard warning, simulation median {min(v[0] for v in cdf_q.values()):.1f}–"
                   f"{max(v[0] for v in cdf_q.values()):.1f} ms (including an emulator baseline of about 4 ms with "
                   f"61 vehicles, {base_lo}) vs hardware "
                   "4 ms (laptop signs -> USB -> ESP-NOW -> ESP32 verifies): same order of magnitude, not a validation of "
                   f"each other. eCall: simulation {rng('ack_median', ['c2'], 1, '.0f')} ms (UDP, with priority) vs hardware "
                   f"{HW_ECALL} (MQTT over TLS 1.3, client certificates, local broker, "
                   "persistent connection): consistent.\n")
    txt.append("## Limitations and future work\n")
    txt.append(f"- 802.11p OCB on 5745 MHz in a VM; OCB data frames are non-QoS, so 802.11e/EDCA radio priority could not "
               f"be evaluated (priority is applied on the wired backhaul and by the congestion detection with "
               f"automatic reconfiguration).\n"
               f"- wmediumd processes every frame for every node: with 61 vehicles the radio background is limited to "
               f"about {bg:g} Mbit/s (calibration table) and a baseline delay of about 4 ms with 61 vehicles is added "
               f"({base_lo}); radio saturation "
               f"(40 Mbit/s) was studied in a 6-node topology. Relay suppression is limited by the emulator timing "
               f"(about {g(hi_d, 'c3', 'rpm'):.0f} relayed copies per warning at {hi_d} veh/km).\n"
               f"- Trust model: the simulation pre-loads the stations' public keys; real V2X uses certificates "
               f"(IEEE 1609.2 / ETSI TS 103 097) with changing pseudonym certificates for privacy.\n"
               f"- Relay coverage gap at {min(dens)} veh/km (2 of 5 seeds without a relay vehicle for 6–8 s); more RSUs "
               f"or a cellular eCall path would help.\n"
               f"- In the simulation the eCall is plain UDP JSON with application-level retries: it is neither "
               f"encrypted nor authenticated (relay vehicles can read it, and forged eCalls or ACKs were not tested), "
               f"so the simulation measures transport timing and reliability only. Confidentiality and authentication "
               f"of the eCall are shown in the hardware demo (MQTT over TLS 1.3 with client certificates and a "
               f"per-role ACL, ACK in {HW_ECALL}). eCall over MQTT/TLS inside Mininet, including through relay "
               f"vehicles, is future work.\n"
               f"- The network simulation is not connected live to the laptop driving simulator; both use the same "
               f"message code (common/v2x_msgs.py), protocol timings (protocol.yaml) and security rules, and the live "
               f"radio link of the prototype is the ESP-NOW demo.\n"
               f"- All nodes share the VM clock; applications are Python processes on 2 cores ({bad_cpu} of {len(M)} "
               f"sweep runs had a median idle CPU below 20 %).\n"
               f"- Future work: an ML-based congestion predictor (the current reconfiguration only reacts), a "
               f"monitoring dashboard for the RSU / PSAP side, a shorter first eCall retry, and a longer contention "
               f"timer to reduce the relayed copies at high density.\n")
    with open(os.path.join(OUT, "paper_text.md"), "w") as f:
        f.write("\n".join(txt))
    print(f"  text paper_text.md\nDone: {OUT}")


if __name__ == "__main__":
    main()
