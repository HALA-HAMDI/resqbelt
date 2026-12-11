import glob, json, os, sys
import numpy as np, pandas as pd

run = sys.argv[1]
t0 = json.load(open(f"{run}/t0.json"))["t0_ms"]
tx = pd.read_csv(f"{run}/ego_tx.csv")
ctl = pd.read_csv(f"{run}/ctl_rsu.csv")
rows = []
for f in sorted(glob.glob(f"{run}/rx_car*.csv")):
    rx = pd.read_csv(f)
    rx = rx[rx.status == "ok"]
    j = rx.merge(tx, on="seq")
    j["delay"] = j.rx_ms - j.tx_ms
    j["car"] = os.path.basename(f)[3:-4]
    rows.append(j[["car", "seq", "tx_ms", "delay"]])
d = pd.concat(rows).sort_values("tx_ms")
KEY = "level" if "level" in ctl else "state"
c = ctl[["wall_ms", "avg_ms", KEY]].rename(columns={"wall_ms": "tx_ms"})
d = pd.merge_asof(d, c, on="tx_ms")
d["t_rel_s"] = (d.tx_ms - t0) / 1000
print(run)
print(d.groupby(KEY).delay.agg(n="count", mean="mean", p95=lambda x: np.percentile(x, 95), max="max").round(2))
print("8 slowest hazard messages:")
print(d.nlargest(8, "delay")[["car", "t_rel_s", "delay", "avg_ms", KEY]].round(2).to_string(index=False))
bgf = f"{run}/bg_rx_car4.csv"
if os.path.exists(bgf):
    bg = pd.read_csv(bgf)
    bg = bg[bg.bytes > 0]
    bs = bg.wall_s.iloc[0] * 1000
    hit = ctl[(ctl.wall_ms >= bs) & (ctl.state == 1)]
    if len(hit):
        print(f"background started about {(bs - t0) / 1000:.1f} s relative to t0 (+-1 s); "
              f"throttle began {(hit.wall_ms.iloc[0] - bs) / 1000:.1f} s later")

if "level" in ctl:
    print("level changes:", int((ctl.level.diff().abs() > 0).sum()))
