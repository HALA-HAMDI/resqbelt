import json, sys, pandas as pd
for tag in sys.argv[1:]:
    c = pd.read_csv(f"results/{tag}/ctl_rsu.csv")
    t0 = json.load(open(f"results/{tag}/t0.json"))["t0_ms"]
    base = c.wall_ms.iloc[0]
    c["bin"] = ((c.wall_ms - base) // 3000 * 3).astype(int)
    print(f"{tag}   (t0 = hazard start is at bin {int((t0 - base) // 3000 * 3)} s)")
    print(c.groupby("bin").agg(rtt_ms=("avg_ms", "mean"), throttled=("state", "mean")).round(1).to_string())
