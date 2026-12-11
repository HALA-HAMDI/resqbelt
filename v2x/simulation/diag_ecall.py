#!/usr/bin/env python3
"""Timeline of every eCall that needed more than one attempt (configs c2 and c3).
   python3 diag_ecall.py"""
import glob, json, os
import pandas as pd

R = os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "runs")
for f in sorted(glob.glob(f"{R}/*/summary.json")):
    s = json.load(open(f))
    run = os.path.dirname(f)
    if s["attack"] or s["config"] == "c1" or (s["ecall_attempts"] <= 1 and s["ecall_acked"]):
        continue
    t0 = json.load(open(f"{run}/t0.json"))["t0_ms"]
    print(f"=== {s['run']}: ACK {s['ecall_ack_ms']:.0f} ms after the eCall was issued, {s['ecall_attempts']} attempts")
    ev = [(r.wall_ms, f"ego    {r.event} #{r.attempt} via {r.via}") for _, r in pd.read_csv(f"{run}/ecall.csv").iterrows()]
    for name in ("rsu1", "rsu2"):
        if os.path.exists(f"{run}/{name}.csv"):
            ev += [(r.wall_ms, f"{name}   {r.dir} {r.vehicle_id}") for _, r in pd.read_csv(f"{run}/{name}.csv").iterrows()]
    ev += [(r.rx_ms, f"psap   received (from {r['from']})") for _, r in pd.read_csv(f"{run}/psap.csv").iterrows()]
    for p in glob.glob(f"{run}/relay_car*.csv"):
        r = pd.read_csv(p)
        r = r[r.event.astype(str).str.startswith("ecall")]
        ev += [(x.wall_ms, f"{os.path.basename(p)[6:-4]:6s} {x.event} {x['info']}") for _, x in r.iterrows()]
    for t, e in sorted(ev):
        if t >= t0 - 100:
            print(f"   t0{t - t0:+9.1f} ms  {e}")
