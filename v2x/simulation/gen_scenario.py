#!/usr/bin/env python3
"""Generate a SUMO scenario with a given density around the ego.
   python3 gen_scenario.py --density 30 --seed 1   ->  scenario/gen/d30_s1.sumocfg (+ .rou.xml)
Density = vehicles per km counting BOTH directions, inside the 1 km window x = 340..1340 m (the ego stops
at x ~ 840 m). Vehicles are placed so that they are spread uniformly in the window at t0 (sim t = 10 s):
half drive W->E (fwd, lanes 1-2, the ego's direction), half E->W (bwd, lanes 0-1). The ego is vehicle "0".
SUMO ids are 0..N, so vehicle k = Mininet car(k+1)."""
import argparse, os, random

p = argparse.ArgumentParser()
p.add_argument("--density", type=int, required=True)     # vehicles per km, both directions
p.add_argument("--seed", type=int, required=True)
p.add_argument("--t-event", type=float, default=10.0)
p.add_argument("--win", type=float, nargs=2, default=[340.0, 1340.0])
p.add_argument("--speed", type=float, default=13.89)
p.add_argument("--min-gap", type=float, default=25.0)
a = p.parse_args()
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "scenario", "gen")
os.makedirs(OUT, exist_ok=True)
rng = random.Random(1000 * a.density + a.seed)
n = int(round(a.density * (a.win[1] - a.win[0]) / 1000.0))
n_fwd = (n + 1) // 2
lanes = {("fwd", 1): [700.0 + 11.11 * a.t_event], ("fwd", 2): [], ("bwd", 0): [], ("bwd", 1): []}  # ego at t0
veh = []
for k in range(n):
    edge = "fwd" if k < n_fwd else "bwd"
    for _ in range(1000):
        lane = rng.choice([1, 2]) if edge == "fwd" else rng.choice([0, 1])
        x = rng.uniform(*a.win)                                  # position at t0
        dp = (x if edge == "fwd" else 2000.0 - x) - a.speed * a.t_event
        if dp < 5 or (edge == "fwd" and lane == 1 and abs(dp - 700.0) < 2 * a.min_gap):   # keep clear of the ego
            continue
        if all(abs(x - o) >= a.min_gap for o in lanes[(edge, lane)]):
            break
    else:
        raise SystemExit("could not place all vehicles: lower --min-gap")
    lanes[(edge, lane)].append(x)
    dist0 = x if edge == "fwd" else 2000.0 - x                   # distance along the edge at t0
    depart_pos = dist0 - a.speed * a.t_event
    veh.append((edge, lane, depart_pos))
name = f"d{a.density}_s{a.seed}"
with open(os.path.join(OUT, name + ".rou.xml"), "w") as f:
    f.write('<routes>\n'
            '  <vType id="ego" vClass="custom1" guiShape="passenger" width="1.8" length="4.5" maxSpeed="11.11" '
            'accel="2.0" decel="2.0" emergencyDecel="4.5" sigma="0" lcStrategic="0"/>\n'
            f'  <vType id="car" vClass="passenger" length="4.5" maxSpeed="{a.speed}" accel="2.6" decel="4.5" sigma="0.3"/>\n'
            '  <route id="r" edges="fwd"/>\n  <route id="rb" edges="bwd"/>\n'
            '  <vehicle id="0" type="ego" route="r" depart="0" departPos="700" departLane="1" departSpeed="11.11"/>\n')
    for i, (edge, lane, dp) in enumerate(veh, start=1):
        f.write(f'  <vehicle id="{i}" type="car" route="{"r" if edge == "fwd" else "rb"}" depart="0" '
                f'departPos="{dp:.1f}" departLane="{lane}" departSpeed="max"/>\n')        # "max": as fast as safe
    f.write('</routes>\n')
with open(os.path.join(OUT, name + ".sumocfg"), "w") as f:
    f.write('<configuration>\n  <input><net-file value="../road.net.xml"/>'
            f'<route-files value="{name}.rou.xml"/></input>\n'
            '  <time><begin value="0"/><end value="120"/></time>\n</configuration>\n')
print(f"{name}: {n + 1} vehicles (ego + {n_fwd} W->E + {n - n_fwd} E->W) -> scenario/gen/{name}.sumocfg")
