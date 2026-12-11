#!/usr/bin/env python3
"""Quick look at one run: python3 quick_report.py results/minimal"""
import glob, json, os, sys
import pandas as pd

run = sys.argv[1] if len(sys.argv) > 1 else "results/minimal"
T = json.load(open(f"{run}/t0.json")); t0 = T["t0_ms"]
pos = pd.read_csv(f"{run}/positions.csv")
egof = pos[pos.veh == 0]
ego = egof[["wall_ms", "x", "y"]]
stopped = egof[(egof.sim_t > T["sim_t"]) & (egof.speed < 0.1)]
if stopped.empty:
    print("EGO     did NOT reach 0 km/h: check the scenario")
else:
    st = stopped.iloc[0]
    sh = egof[(egof.sim_t > T["sim_t"]) & (egof.lane == 0)]
    where = (f"on the hard shoulder (lane 0, y={st.y:.1f}; crossed the lane line {sh.sim_t.iloc[0] - T['sim_t']:.1f} s after t0)"
             if st.lane == 0 and not sh.empty else f"in driving lane {int(st.lane)} (NOT on the shoulder)")
    print(f"EGO     stopped {st.sim_t - T['sim_t']:.1f} s after t0 (target 5.5 s) at x={st.x:.0f} m, {where}")
    late = pos[(pos.veh != 0) & (pos.sim_t >= T["sim_t"] + 6) & (pos.lane == 0)]
    print(f"        other vehicles on the shoulder after the stop: {late.veh.nunique()} (must be 0)")

tx = pd.read_csv(f"{run}/ego_tx.csv")
print(f"HAZARD  {len(tx)} sent; t0 -> first transmission {tx.tx_ms.iloc[0] - t0:.1f} ms (sender side)")
for f in sorted(glob.glob(f"{run}/rx_car*.csv")):
    name = os.path.basename(f)[3:-4]
    veh = int(name[3:]) - 1
    rx = pd.read_csv(f)
    ok = rx[rx.status == "ok"]
    if ok.empty:
        print(f"  {name}: nothing accepted ({len(rx)} frames received)")
        continue
    j = ok.merge(tx, on="seq")
    net = j.rx_ms - j.tx_ms
    p = pos[pos.veh == veh].merge(ego, on="wall_ms", suffixes=("", "_ego"))
    p["dist"] = ((p.x - p.x_ego) ** 2 + (p.y - p.y_ego) ** 2) ** 0.5
    d0 = p.dist.iloc[(p.wall_ms - t0).abs().to_numpy().argmin()]
    first = ok.rx_ms.iloc[0]
    if d0 <= 100:
        warned = f"excluded (already {d0:.0f} m away at t0)"
    else:
        t100 = p[(p.wall_ms >= t0) & (p.dist <= 100)].wall_ms.min()
        warned = "n/a (never within 100 m)" if pd.isna(t100) else ("yes" if first <= t100 else "NO")
    print(f"  {name}: {d0:4.0f} m at t0 | t0->first rx {first - t0:6.1f} ms | network {net.mean():.2f} ms "
          f"(max {net.max():.2f}) | PDR {100 * len(ok) / len(tx):.0f} % | warned before 100 m: {warned}")
ec = pd.read_csv(f"{run}/ecall.csv")
txe, acks = ec[ec.event == "tx"], ec[ec.event == "ack"]
if acks.empty:
    print("ECALL   no ACK received")
else:
    print(f"ECALL   sent {txe.wall_ms.iloc[0] - t0:.1f} ms after t0 | ACK {acks.wall_ms.iloc[0] - t0:.1f} ms after t0 "
          f"| round trip {acks.wall_ms.iloc[0] - txe.wall_ms.iloc[0]:.1f} ms | {int(acks.attempt.iloc[0])} attempt(s)")

# ---- pooled results for receivers within 300 m at t0, plus background throughput
import numpy as np
near = []
for f in sorted(glob.glob(f"{run}/rx_car*.csv")):
    name = os.path.basename(f)[3:-4]; veh = int(name[3:]) - 1
    p = pos[pos.veh == veh].merge(ego, on="wall_ms", suffixes=("", "_ego"))
    p["dist"] = ((p.x - p.x_ego) ** 2 + (p.y - p.y_ego) ** 2) ** 0.5
    ok = pd.read_csv(f).query("status == 'ok'")
    if ok.empty:
        continue
    i = (p.wall_ms - ok.rx_ms.iloc[0]).abs().to_numpy().argmin()
    d0 = p.dist.iloc[(p.wall_ms - t0).abs().to_numpy().argmin()]
    print(f"  {name}: first message heard at {p.dist.iloc[i]:.0f} m from the ego")
    if d0 <= 300:
        j = ok.merge(tx, on="seq")
        near.append(((j.rx_ms - j.tx_ms).to_numpy(), len(j)))
if near:
    d = np.concatenate([x[0] for x in near]); n_ok = sum(x[1] for x in near)
    print(f"POOLED  {len(near)} receivers within 300 m at t0 | PDR {100 * n_ok / (len(tx) * len(near)):.1f} % | "
          f"network delay ms: p50 {np.percentile(d, 50):.2f}  p95 {np.percentile(d, 95):.2f}  "
          f"p99 {np.percentile(d, 99):.2f}  max {d.max():.2f}")
bgf = next((f for f in (f"{run}/bg_rx_bgB.csv", f"{run}/bg_rx_car4.csv") if os.path.exists(f)), "none")
if os.path.exists(bgf):
    bg = pd.read_csv(bgf)
    if len(bg) > 2:
        mb = bg.bytes.iloc[1:-1] * 8 / 1e6
        print(f"BG      background throughput received: {mb.mean():.2f} Mbit/s (mean of {len(mb)} full seconds)")

for bgw in sorted(glob.glob(f"{run}/bg_rx_psap*.csv")):
    w = pd.read_csv(bgw)
    if len(w) > 2:
        mb = w.bytes.iloc[1:-1] * 8 / 1e6
        print(f"BGW     wired background received ({os.path.basename(bgw)[6:-4]}): {mb.mean():.2f} Mbit/s")

cf = next((f for f in (f"{run}/ctl_mon.csv", f"{run}/ctl_rsu.csv") if os.path.exists(f)), "none")
if os.path.exists(cf):
    c = pd.read_csv(cf)
    if len(c) > 5:
        print(f"CTL     throttled {100 * c.state.mean():.0f} % of the time | state switches {int((c.state.diff().abs() == 1).sum())} "
              f"| avg probe RTT {c.avg_ms.mean():.1f} ms (max {c.avg_ms.max():.1f})")

# ---- step 2: V2V relay and RSU failure
rf = f"{run}/rsu_fail.json"
if os.path.exists(rf):
    F = json.load(open(rf))
    print(f"RSU     {F['rsu']} radio switched OFF {(t0 - F['wall_ms']) / 1000:.1f} s before t0")
for f in sorted(glob.glob(f"{run}/rx_car*.csv")):
    rx = pd.read_csv(f)
    if "hop" not in rx.columns:
        continue
    ok = rx[rx.status == "ok"]
    bad = rx[~rx.status.isin(["ok", "dup"])]
    print(f"  {os.path.basename(f)[3:-4]}: accepted {len(ok)} ({int((ok.hop == 2).sum())} only via a relay) | "
          f"duplicates dropped {int((rx.status == 'dup').sum())} | rejected {len(bad)}")
rel = [d for d in (pd.read_csv(f) for f in glob.glob(f"{run}/relay_car*.csv")) if len(d)]
if rel:
    r = pd.concat(rel)
    print(f"RELAY   hazard re-broadcasts {int((r.event == 'hz_relay').sum())}, suppressed {int((r.event == 'hz_suppressed').sum())} "
          f"| eCalls forwarded {int((r.event == 'ecall_fwd').sum())}, ACKs returned {int((r.event == 'ecall_ack_fwd').sum())}")
if "via" in ec.columns:
    for _, e in ec.iterrows():
        print(f"        eCall {e.event:7s} attempt {int(e.attempt)} at t0+{e.wall_ms - t0:7.1f} ms via {e.via}")

# ---- step 3: attacker (forged / tampered / replayed / malformed frames, flood)
af = f"{run}/atk_tx.csv"
if os.path.exists(af):
    meta = json.load(open(f"{run}/atk_meta.json"))
    atk = pd.read_csv(af)
    kind_of = dict(zip(atk.hash, atk.kind))
    A = pd.concat([pd.read_csv(f) for f in glob.glob(f"{run}/rx_car*.csv")])
    A = A[A.src == meta["ip"]].copy()
    A["kind"] = A.hash.map(kind_of)
    sent = atk.kind.value_counts()
    print(f"ATTACK  attacker {meta['ip']}, flood {meta['flood_pps']:.0f} frames/s; receptions by all receivers:")
    for kind, g in A.groupby("kind"):
        acc = int((g.status == "ok").sum())
        why = ", ".join(f"{k} {v}" for k, v in g.status.value_counts().items())
        print(f"  {kind:16s} sent {sent.get(kind, 0):5d} | received {len(g):5d} | accepted {acc:3d} | "
              f"rejected {100 * (1 - acc / len(g)):5.1f} % | {why}")
    harm = A[(A.status == "ok") & (A.kind != "seq_replay")]
    rej = A[A.kind != "seq_replay"]
    print(f"        harmful frames accepted: {len(harm)} (must be 0) | rejected {100 * (rej.status != 'ok').mean():.1f} % "
          f"of {len(rej)} harmful receptions | seq_replay accepted {int(((A.kind == 'seq_replay') & (A.status == 'ok')).sum())} "
          f"(genuine bytes, same effect as a relay)")
    sk = atk[atk.kind.str.endswith("_skipped")]
    if len(sk):
        print(f"        not sent (no suitable recorded frame): {sk.kind.value_counts().to_dict()}")
    fl = atk[atk.kind == "flood"]
    if len(fl) > 1:
        w0, w1 = fl.tx_ms.min(), fl.tx_ms.max()
        print(f"FLOOD   {len(fl)} frames in {(w1 - w0) / 1000:.1f} s ({len(fl) / ((w1 - w0) / 1000):.0f} frames/s achieved), "
              f"t0+{(w0 - t0) / 1000:.1f} s .. t0+{(w1 - t0) / 1000:.1f} s")
        for f in sorted(glob.glob(f"{run}/rx_car*.csv")):
            name = os.path.basename(f)[3:-4]; veh = int(name[3:]) - 1
            p = pos[pos.veh == veh].merge(ego, on="wall_ms", suffixes=("", "_ego"))
            p["dist"] = ((p.x - p.x_ego) ** 2 + (p.y - p.y_ego) ** 2) ** 0.5
            d0 = p.dist.iloc[(p.wall_ms - t0).abs().to_numpy().argmin()]
            if d0 > 300:
                continue
            r = pd.read_csv(f)
            r = r[(r.src != meta["ip"]) & (r.status == "ok")].merge(tx, on="seq")
            r["d"] = r.rx_ms - r.tx_ms
            fast = tx[(tx.tx_ms >= t0) & (tx.tx_ms <= t0 + 6000)]          # the 10 Hz phase
            inw = fast[(fast.tx_ms >= w0) & (fast.tx_ms <= w1)]
            outw = fast[(fast.tx_ms < w0) | (fast.tx_ms > w1)]
            for lab, ref in (("during flood", inw), ("10 Hz phase, no flood", outw)):
                rr = r[r.seq.isin(ref.seq)]
                if len(ref) == 0 or rr.empty:
                    print(f"  {name} {lab}: nothing received ({len(ref)} sent)")
                    continue
                print(f"  {name} {lab:22s}: PDR {100 * len(rr) / len(ref):5.1f} % | delay p50 {rr.d.median():.2f} "
                      f"p95 {np.percentile(rr.d, 95):.2f} max {rr.d.max():.2f} ms")
