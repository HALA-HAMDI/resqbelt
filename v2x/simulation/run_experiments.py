#!/usr/bin/env python3
"""ResQBelt V2X experiment runner: one command, resumable (finished runs are skipped).
   sudo -E python3 run_experiments.py --plan                 -> list of runs + time estimate, runs nothing
   sudo -E python3 run_experiments.py --calibrate            -> radio background calibration (60 cars, config 1)
   sudo -E python3 run_experiments.py --bg-mbps 5 --seeds 1 2 3 4 5
                                                             -> main sweep + attack runs
   sudo -E python3 run_experiments.py --summarize-only       -> rebuild results/raw.csv from finished runs
Configs (radio + wired background in all of them):
   c1 = RSU OK, no priority | c2 = RSU OK, priority (wired HTB + gradual congestion detection with automatic reconfiguration)
   c3 = rsu1 failed 5 s before t0 -> V2V relay (hazard + eCall), with priority
Attack runs: density 30, config c2, attacker mix + 1000 frames/s flood.
Each run: results/runs/<name>/ (logs, summary.json, lat.csv, cpu.json). results/raw.csv = one row per run."""
import argparse, glob, json, math, os, subprocess, sys, threading, time
import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
RUNS = os.path.join(HERE, "results", "runs")
CONFIGS = {"c1": dict(prio=0, adapt=0, relay=0, rsu_fail=0),
           "c2": dict(prio=1, adapt=1, relay=0, rsu_fail=0),
           "c3": dict(prio=1, adapt=1, relay=1, rsu_fail=1),
           "c2r": dict(prio=1, adapt=1, relay=0, rsu_fail=0, dup=1),     # c2 + dual-path eCall
           "c3r": dict(prio=1, adapt=1, relay=1, rsu_fail=1, dup=1)}     # c3 + dual-path eCall
EST_S = {10: 75, 30: 105, 60: 135}          # first guess of wall time per run (s), refined from finished runs
R_PDR, R_BEHIND, R_WARN = 300.0, 300.0, 100.0
ATK_IP = "10.0.0.104"


# ---------------------------------------------------------------- CPU sampling (main namespace)
class CPU(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.samples, self.stop = [], threading.Event()

    @staticmethod
    def read():
        v = [int(x) for x in open("/proc/stat").readline().split()[1:]]
        return v[3] + v[4], sum(v)                         # idle + iowait, total

    def run(self):
        i0, t0 = self.read()
        while not self.stop.wait(1.0):
            i1, t1 = self.read()
            if t1 > t0:
                self.samples.append((time.time() * 1000, 100.0 * (i1 - i0) / (t1 - t0)))
            i0, t0 = i1, t1


# ---------------------------------------------------------------- one run
def run_name(d, seed, cfg, bg, atk=False, flood=1000.0):
    pre = ("atk_" if flood == 1000 else f"atk{flood:g}_") if atk else ""      # atk_ = 1000 frames/s (first runs)
    return f"{pre}d{d}_s{seed}_{cfg}_bg{bg:g}"


def is_done(name):
    return os.path.exists(os.path.join(RUNS, name, "summary.json"))


def scenario(d, seed):
    cfg = os.path.join(HERE, "scenario", "gen", f"d{d}_s{seed}.sumocfg")
    if not os.path.exists(cfg):
        subprocess.run([sys.executable, os.path.join(HERE, "gen_scenario.py"), "--density", str(d),
                        "--seed", str(seed)], check=True, stdout=subprocess.DEVNULL)
    return cfg


def do_run(name, d, seed, cfg, a, atk=False):
    run = os.path.join(RUNS, name)
    os.makedirs(run, exist_ok=True)
    c = CONFIGS[cfg]
    cmd = [sys.executable, os.path.join(HERE, "topo.py"), "--scenario", scenario(d, seed), "--seed", str(seed),
           "--run-dir", run, "--t-end", str(a.t_end), "--bg-mbps", str(a.bg_mbps),
           "--wired-mbps", str(a.wired_mbps), "--bg-wired-mbps", str(a.bg_wired_mbps),
           "--prio", str(c["prio"]), "--adapt", str(c["adapt"]), "--relay", str(c["relay"]),
           "--rsu-fail", str(c["rsu_fail"]), "--ecall-dup", str(c.get("dup", 0))]
    if atk:
        cmd += ["--attack", "1", "--flood-pps", str(a.flood_pps)]
    for attempt in (1, 2):
        subprocess.run("pkill -x sumo; pkill -x sumo-gui; mn -c", shell=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cpu = CPU(); cpu.start()
        t = time.time()
        with open(os.path.join(run, "topo.log"), "w") as log:
            try:
                subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=900, cwd=HERE)
            except subprocess.TimeoutExpired:
                log.write("\n*** TIMEOUT\n")
        cpu.stop.set()
        with open(os.path.join(run, "cpu.json"), "w") as f:
            json.dump(cpu.samples, f)
        if os.path.exists(os.path.join(run, "run_info.json")):
            try:
                s = summarize(run, name, d, seed, cfg, atk)
                return s, time.time() - t
            except Exception as e:
                print(f"   ! summary failed ({e!r}), attempt {attempt}")
        else:
            print(f"   ! run failed (no run_info.json), attempt {attempt}: see {run}/topo.log")
    return None, time.time() - t


# ---------------------------------------------------------------- metrics of one run
def pct(x, q):
    return float(np.percentile(x, q)) if len(x) else float("nan")


def bg_mean(f, t_lo, t_hi):
    if not os.path.exists(f):
        return float("nan")
    b = pd.read_csv(f)
    b = b[(b.wall_s >= t_lo) & (b.wall_s < t_hi)]
    return float(b.bytes.mean() * 8 / 1e6) if len(b) else 0.0


def summarize(run, name, d, seed, cfg, atk):
    J = lambda f: json.load(open(os.path.join(run, f)))
    t0 = J("t0.json")["t0_ms"]
    info = J("run_info.json")
    pos = pd.read_csv(os.path.join(run, "positions.csv"))
    tx = pd.read_csv(os.path.join(run, "ego_tx.csv"))
    steps = np.sort(pos.wall_ms.unique())
    frames = {w: g.set_index("veh") for w, g in pos.groupby("wall_ms")}

    def frame_at(t):
        return frames[steps[min(np.searchsorted(steps, t), len(steps) - 1)]]

    first, hop2, n_ok = {}, 0, 0                          # veh -> {seq: first accepted rx time}
    for f in glob.glob(os.path.join(run, "rx_car*.csv")):
        veh = int(os.path.basename(f)[6:-4]) - 1
        r = pd.read_csv(f)
        ok = r[(r.status == "ok") & (r.station == 1)]
        first[veh] = ok.groupby("seq").rx_ms.min().to_dict()
        n_ok += len(ok)
        if "hop" in ok.columns:
            hop2 += int((ok.hop == 2).sum())

    # PDR + latency: every (message, vehicle within 300 m of the ego when the message was sent)
    rows = []
    for seq, t_tx in zip(tx.seq, tx.tx_ms):
        fr = frame_at(t_tx)
        if 0 not in fr.index:
            continue
        ex, ey = fr.loc[0, "x"], fr.loc[0, "y"]
        for veh, p in fr.iterrows():
            if veh == 0 or veh not in first:
                continue
            dist = math.hypot(p.x - ex, p.y - ey)
            if dist <= R_PDR:
                t_rx = first[veh].get(seq)
                rows.append((t_tx - t0, veh, dist, t_rx is not None, (t_rx - t_tx) if t_rx else float("nan")))
    L = pd.DataFrame(rows, columns=["t_ms", "veh", "dist", "ok", "delay_ms"])
    L.to_csv(os.path.join(run, "lat.csv"), index=False)
    dl = L.delay_ms.dropna().to_numpy()

    # warned before 100 m: vehicles in the ego's direction, 100..300 m behind it at t0
    f0 = frame_at(t0)
    ex0 = f0.loc[0, "x"]
    target = [v for v, p in f0.iterrows() if v != 0 and p.y < 100 and R_WARN < ex0 - p.x <= R_BEHIND]
    egop = pos[pos.veh == 0][["wall_ms", "x", "y"]]
    warned, lead = 0, []
    for v in target:
        pv = pos[(pos.veh == v) & (pos.wall_ms >= t0)].merge(egop, on="wall_ms", suffixes=("", "_e"))
        near = pv[((pv.x - pv.x_e) ** 2 + (pv.y - pv.y_e) ** 2) ** 0.5 <= R_WARN]
        t100 = near.wall_ms.min() if len(near) else float("inf")
        fr = min(first.get(v, {}).values(), default=None)
        if fr is not None and fr <= t100:
            warned += 1
            if t100 < float("inf"):
                lead.append((t100 - fr) / 1000)

    # eCall
    ec = pd.read_csv(os.path.join(run, "ecall.csv"))
    ack = ec[ec.event == "ack"]
    issued = float(ec.wall_ms.iloc[0]) if len(ec) else t0     # first attempt (tx or noroute) = eCall issued
    ack_ms = float(ack.wall_ms.iloc[0] - issued) if len(ack) else float("nan")   # latency from issue, not from t0
    sent = ec[ec.event == "tx"]
    via = str(sent.via.iloc[-1]).split(":")[0] if len(sent) and "via" in ec.columns else ""

    # background, congestion detection, relay, CPU (measurement window t0-5 s .. t0+17 s)
    lo, hi = t0 / 1000 - 5, t0 / 1000 + 17
    ctl = pd.read_csv(os.path.join(run, "ctl_rsu.csv")) if os.path.exists(os.path.join(run, "ctl_rsu.csv")) else None
    if ctl is not None:
        ctl = ctl[(ctl.wall_ms >= lo * 1000) & (ctl.wall_ms < hi * 1000)]
    rel = [x for x in (pd.read_csv(f) for f in glob.glob(os.path.join(run, "relay_car*.csv"))) if len(x)]
    rel = pd.concat(rel) if rel else pd.DataFrame(columns=["event"])
    cpu = [v for t, v in J("cpu.json") if lo * 1000 <= t < hi * 1000]
    stopped = pos[(pos.veh == 0) & (pos.wall_ms > t0) & (pos.speed < 0.1)]

    S = dict(run=name, density=d, seed=seed, config=cfg, attack=int(atk), n_cars=info["n_cars"],
             bg_mbps=info["bg_mbps"], wall_s=round(info["wall_s"], 1),
             ego_on_shoulder=int(len(stopped) > 0 and stopped.lane.iloc[0] == 0),
             hz_sent=len(tx), hz_pairs=len(L), hz_pdr=float(L.ok.mean()) if len(L) else float("nan"),
             hz_p50_ms=pct(dl, 50), hz_p95_ms=pct(dl, 95), hz_p99_ms=pct(dl, 99),
             hz_first_tx_ms=float(tx.tx_ms.iloc[0] - t0),
             warn_n=len(target), warn_ok=warned, warn_pct=100.0 * warned / len(target) if target else float("nan"),
             warn_lead_s=float(np.median(lead)) if lead else float("nan"),
             hz_via_relay_pct=100.0 * hop2 / n_ok if n_ok else 0.0,
             ecall_ack_ms=ack_ms, ecall_attempts=int(ack.attempt.iloc[0]) if len(ack) else (int(ec.attempt.max()) if len(ec) else 0),
             ecall_acked=int(len(ack) > 0), ecall_ack_2s=int(ack_ms <= 2000) if len(ack) else 0, ecall_via=via,
             ecall_issue_ms=issued - t0,
             bg_radio_mbps=bg_mean(os.path.join(run, "bg_rx_bgB.csv"), lo, hi),
             bg_wired1_mbps=bg_mean(os.path.join(run, "bg_rx_psap1.csv"), lo, hi),
             bg_wired2_mbps=bg_mean(os.path.join(run, "bg_rx_psap2.csv"), lo, hi),
             ctl_level_mean=float(ctl.level.mean()) if ctl is not None and len(ctl) else float("nan"),
             ctl_changes=int((ctl.level.diff().fillna(0) != 0).sum()) if ctl is not None and len(ctl) else 0,
             relay_tx=int((rel.event == "hz_relay").sum()), relay_suppressed=int((rel.event == "hz_suppressed").sum()),
             cpu_idle_median=float(np.median(cpu)) if cpu else float("nan"),
             cpu_idle_min=float(np.min(cpu)) if cpu else float("nan"))

    if atk and os.path.exists(os.path.join(run, "atk_tx.csv")):
        at = pd.read_csv(os.path.join(run, "atk_tx.csv"))
        kind = dict(zip(at.hash, at.kind))
        A = pd.concat([x for x in (pd.read_csv(f) for f in glob.glob(os.path.join(run, "rx_car*.csv"))) if len(x)])
        A = A[A.src == ATK_IP].copy()
        A["kind"] = A.hash.map(kind)
        H = A[A.kind != "seq_replay"]
        fl = at[at.kind == "flood"]
        S.update(atk_receptions=len(H), atk_accepted=int((H.status == "ok").sum()),
                 atk_reject_pct=100.0 * float((H.status != "ok").mean()) if len(H) else float("nan"),
                 atk_seq_replay_accepted=int(((A.kind == "seq_replay") & (A.status == "ok")).sum()),
                 flood_pps=float(len(fl) / ((fl.tx_ms.max() - fl.tx_ms.min()) / 1000)) if len(fl) > 1 else 0.0)
        if len(fl) > 1:
            w0, w1 = fl.tx_ms.min() - t0, fl.tx_ms.max() - t0
            fast = L[(L.t_ms >= 0) & (L.t_ms <= 6000)]
            inw, outw = fast[(fast.t_ms >= w0) & (fast.t_ms <= w1)], fast[(fast.t_ms < w0) | (fast.t_ms > w1)]
            S.update(flood_pdr=float(inw.ok.mean()), flood_p50_ms=pct(inw.delay_ms.dropna(), 50),
                     flood_p95_ms=pct(inw.delay_ms.dropna(), 95),
                     noflood_pdr=float(outw.ok.mean()), noflood_p50_ms=pct(outw.delay_ms.dropna(), 50),
                     noflood_p95_ms=pct(outw.delay_ms.dropna(), 95))
    with open(os.path.join(run, "summary.json"), "w") as f:
        json.dump(S, f, indent=1)
    return S


def rebuild_raw():
    rows = [json.load(open(f)) for f in sorted(glob.glob(os.path.join(RUNS, "*", "summary.json")))]
    if rows:
        pd.DataFrame(rows).to_csv(os.path.join(HERE, "results", "raw.csv"), index=False)
    return len(rows)


def line(s, wall):
    return (f"{s['run']:26s} {wall:5.0f} s | PDR {100 * s['hz_pdr']:5.1f} % p50 {s['hz_p50_ms']:6.2f} "
            f"p95 {s['hz_p95_ms']:7.2f} ms | warned {s['warn_ok']}/{s['warn_n']} | eCall "
            f"{s['ecall_ack_ms']:7.1f} ms ({s['ecall_attempts']} att, {s['ecall_via']}) | bg {s['bg_radio_mbps']:.1f} Mbit/s"
            f" | CPU idle {s['cpu_idle_median']:.0f} %")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seeds", type=int, nargs="+", default=[1, 2, 3, 4, 5])
    ap.add_argument("--densities", type=int, nargs="+", default=[10, 30, 60])
    ap.add_argument("--configs", nargs="+", default=["c1", "c2", "c3"])
    ap.add_argument("--bg-mbps", type=float, default=5.0)
    ap.add_argument("--wired-mbps", type=float, default=10.0)
    ap.add_argument("--bg-wired-mbps", type=float, default=15.0)
    ap.add_argument("--t-end", type=float, default=30.0)
    ap.add_argument("--flood-pps", type=float, default=1000.0)
    ap.add_argument("--attack-seeds", type=int, default=3)     # attack runs for the first N seeds
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--cal-bg", type=float, nargs="+", default=[0, 2, 5, 10])
    ap.add_argument("--summarize-only", action="store_true")
    ap.add_argument("--force", action="store_true")              # with --summarize-only: redo every summary
    a = ap.parse_args()
    os.makedirs(RUNS, exist_ok=True)

    if a.summarize_only:
        for d in sorted(glob.glob(os.path.join(RUNS, "*"))):
            s = json.load(open(os.path.join(d, "summary.json"))) if os.path.exists(os.path.join(d, "summary.json")) else None
            if (s is None or a.force) and os.path.exists(os.path.join(d, "run_info.json")):
                i = json.load(open(os.path.join(d, "run_info.json")))
                n = os.path.basename(d)
                dd, ss, cc = int(n.split("_")[-4][1:]), int(n.split("_")[-3][1:]), n.split("_")[-2]
                summarize(d, n, dd, ss, cc, n.startswith("atk"))
        print(f"results/raw.csv: {rebuild_raw()} runs")
        return

    if a.calibrate:
        jobs = [(run_name(60, 1, "c1", bg), 60, 1, "c1", False, bg) for bg in a.cal_bg]
    else:
        jobs = []
        for k, seed in enumerate(a.seeds):
            for d in a.densities:
                for cfg in a.configs:
                    jobs.append((run_name(d, seed, cfg, a.bg_mbps), d, seed, cfg, False, a.bg_mbps))
            if k < a.attack_seeds:
                jobs.append((run_name(30, seed, "c2", a.bg_mbps, atk=True, flood=a.flood_pps), 30, seed, "c2", True,
                             a.bg_mbps))
    done = [j for j in jobs if is_done(j[0])]
    todo = [j for j in jobs if not is_done(j[0])]
    # refine the time estimate with the real duration of finished runs
    real = {}
    for f in glob.glob(os.path.join(RUNS, "*", "summary.json")):
        s = json.load(open(f))
        real.setdefault(s["density"], []).append(s["wall_s"] + 12)
    est = {d: (np.mean(real[d]) if d in real else EST_S.get(d, 120)) for d in set(j[1] for j in jobs)}
    total = sum(est[j[1]] for j in todo)
    print(f"{len(jobs)} runs planned, {len(done)} already done, {len(todo)} to do: about {total / 60:.0f} min "
          f"({total / 3600:.1f} h)")
    if a.plan:
        for j in todo:
            print("  ", j[0])
        return
    if os.geteuid() != 0:
        sys.exit("Run with: sudo -E python3 run_experiments.py ...")

    t_all = time.time()
    try:
        for n, (name, d, seed, cfg, atk, bg) in enumerate(todo, 1):
            a.bg_mbps = bg
            print(f"[{n}/{len(todo)}] {name} ...", flush=True)
            s, wall = do_run(name, d, seed, cfg, a, atk)
            if s:
                print("   " + line(s, wall), flush=True)
            rebuild_raw()
    except KeyboardInterrupt:
        print("\nStopped. Run the same command again to continue (finished runs are kept).")
    finally:
        subprocess.run("pkill -x sumo; mn -c", shell=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print(f"Finished in {(time.time() - t_all) / 60:.0f} min. results/raw.csv: {rebuild_raw()} runs")
    if a.calibrate:
        print("\nCALIBRATION (60 cars, config 1): pick the highest background where the emulator keeps up\n"
              "  (background received close to offered, hazard p50 a few ms, CPU idle > 20 %)")
        for name, *_ , bg in jobs:
            f = os.path.join(RUNS, name, "summary.json")
            if os.path.exists(f):
                s = json.load(open(f))
                print(f"  bg {bg:4g} Mbit/s offered -> received {s['bg_radio_mbps']:5.2f} | PDR {100 * s['hz_pdr']:5.1f} % "
                      f"| p50 {s['hz_p50_ms']:6.2f} p95 {s['hz_p95_ms']:7.2f} ms | CPU idle median {s['cpu_idle_median']:.0f} %")


if __name__ == "__main__":
    main()
