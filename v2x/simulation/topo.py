#!/usr/bin/env python3
"""ResQBelt V2X scenario: ego + cars + 2 RSUs + PSAP. The ego pulls over to the hard shoulder.
   sudo -E python3 topo.py --smoke                -> build the network, open the CLI (no apps), results/smoke/
   sudo -E python3 topo.py                        -> full run, logs in results/minimal/ (old logs deleted first)
   sudo -E python3 topo.py --scenario scenario/gen/d30_s1.sumocfg   -> generated density scenario
   --relay 1 --rsu-fail 1 : rsu1 (near the ego) is switched off 5 s before t0, cars relay hazard + eCall (rsu2)
   --bg-mbps X            : radio background bgA -> bgB (fixed stations near the ego), best effort
   --adapt 1              : congestion monitor mon1 (separate roadside unit) throttles that background
   --bg-wired-mbps X      : background on EACH RSU <-> PSAP wired link
   --attack 1 / --flood-pps X : attacker station atk1
"""
import argparse, glob, json, os, re, subprocess, sys, time
os.environ.setdefault("SUMO_HOME", "/usr/share/sumo")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from mininet.link import TCLink
from mininet.log import info, setLogLevel
from mn_wifi.cli import CLI
from mn_wifi.link import ITSLink, wmediumd
from mn_wifi.net import Mininet_wifi
from mn_wifi.wmediumdConnector import interference
import sumo_runner as sr

PSAP_IP = "10.1.0.2"
# name, radio IP, wired IP, PSAP IP on that link, position. rsu1 is the one near the ego (it can fail).
RSUS = [("rsu1", "10.0.0.101", "10.1.0.1", "10.1.0.2", (900, 108)),
        ("rsu2", "10.0.0.103", "10.2.0.1", "10.2.0.2", (300, 108))]
# fixed stations: name, IP, position
PROBE = ("probe1", "10.0.0.102", (750, 108))      # echoes the congestion probes
MON = ("mon1", "10.0.0.105", (900, 115))          # congestion monitor / controller (not the RSU)
BGA = ("bgA", "10.0.0.106", (800, 115))           # radio background sender
BGB = ("bgB", "10.0.0.107", (870, 115))           # radio background receiver
ATK = ("atk1", "10.0.0.104", (700, 108))          # attacker (step 3)
DEFAULT_SCENARIO = os.path.join(HERE, "scenario", "minimal.sumocfg")


def count_vehicles(cfg):
    txt = open(cfg).read()
    rou = re.search(r'route-files value="([^"]+)"', txt).group(1)
    return len(re.findall(r"<vehicle ", open(os.path.join(os.path.dirname(cfg), rou)).read()))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenario", default=DEFAULT_SCENARIO)
    ap.add_argument("--cars", type=int, default=0)          # 0 = number of vehicles in the scenario
    ap.add_argument("--prio", type=int, default=0)          # 1 = CS6 marking + wired priority
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--txpower", type=int, default=14)      # dBm
    ap.add_argument("--t-end", type=float, default=30.0)    # SUMO seconds (t0 = 10 s)
    ap.add_argument("--bg-mbps", type=float, default=0)    # radio background bgA -> bgB, best effort
    ap.add_argument("--wired-mbps", type=float, default=100)   # each RSU<->PSAP link
    ap.add_argument("--bg-wired-mbps", type=float, default=0)  # background on each wired link
    ap.add_argument("--adapt", type=int, default=0)          # 1 = mon1 controls the radio background
    ap.add_argument("--thr-ms", type=float, default=15.0)
    ap.add_argument("--ctl-mode", choices=["binary", "gradual"], default="gradual")
    ap.add_argument("--relay", type=int, default=0)          # 1 = cars relay hazards and eCalls (V2V)
    ap.add_argument("--rsu-fail", type=int, default=0)       # 1 = switch rsu1's radio off before t0
    ap.add_argument("--fail-before", type=float, default=5.0)  # seconds before t0
    ap.add_argument("--ecall-dup", type=int, default=0)      # 1 = dual-path eCall
    ap.add_argument("--attack", type=int, default=0)         # 1 = attacker sends the attack mix
    ap.add_argument("--flood-pps", type=float, default=0)    # attacker flood rate (frames/s), 0 = none
    ap.add_argument("--gui", action="store_true")
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--run-dir", default=None)    # default: results/minimal (results/smoke with --smoke)
    a = ap.parse_args()
    if os.geteuid() != 0:
        sys.exit("Run with: sudo -E python3 topo.py")
    a.scenario = os.path.abspath(a.scenario)
    n_cars = a.cars or count_vehicles(a.scenario)

    if a.run_dir is None:
        a.run_dir = os.path.join(HERE, "results", "smoke" if a.smoke else "minimal")
    run = os.path.abspath(a.run_dir)
    os.makedirs(run, exist_ok=True)
    for pat in ("*.csv", "*.out", "*.json", "*.tmp"):   # never mix logs of two different runs
        for f in glob.glob(os.path.join(run, pat)):
            os.remove(f)
    sr.CFG.update(gui=a.gui, seed=a.seed, t_end=a.t_end, run_dir=run)
    t_start = time.time()

    setLogLevel("info")
    subprocess.run(["iw", "reg", "set", "US"])
    net = Mininet_wifi(link=wmediumd, wmediumd_mode=interference)
    info(f"*** Creating nodes: {n_cars} vehicles from {os.path.basename(a.scenario)}\n")
    for i in range(n_cars):
        net.addCar(f"car{i + 1}", wlans=1, txpower=a.txpower)
    rsus = [net.addStation(n, position=f"{p[0]},{p[1]},0", txpower=a.txpower) for n, _, _, _, p in RSUS]
    fixed = {}
    for name, ip, pos in [PROBE] + ([MON] if a.bg_mbps > 0 else []) + ([BGA, BGB] if a.bg_mbps > 0 else []) \
            + ([ATK] if (a.attack or a.flood_pps > 0) else []):
        fixed[name] = (net.addStation(name, position=f"{pos[0]},{pos[1]},0", txpower=a.txpower), ip)
    psap = net.addHost("psap", ip=PSAP_IP + "/24")
    net.setPropagationModel(model="logDistance", exp=2.8)
    net.configureNodes()

    for rsu in rsus:                                                  # wired RSU <-> PSAP (one link each)
        net.addLink(rsu, psap, cls=TCLink, bw=100, delay="2ms")
    radio = net.cars + rsus + [n for n, _ in fixed.values()]
    for node in radio:                                                # 802.11p radio
        net.addLink(node, intf=node.wintfs[0].name, cls=ITSLink, band=20, channel=181)
    net.useExternalProgram(program=sr.resq_sumo, port=8813, config_file=a.scenario,
                           extra_params=[], clients=1, exec_order=0)

    info("*** Starting network\n")
    net.build()
    ips = {}
    for i, car in enumerate(net.cars):
        ips[car] = f"10.0.0.{i + 1}"
    for rsu, (_, rip, _, _, _) in zip(rsus, RSUS):
        ips[rsu] = rip
    for node, ip in fixed.values():
        ips[node] = ip
    for node in radio:
        node.setIP(ips[node] + "/24", intf=node.wintfs[0].name)
    psap_if = psap.intfNames()                      # psap-eth0 -> rsu1, psap-eth1 -> rsu2 (creation order)
    wired = {}
    for k, (rsu, (name, _, wip, pip, _)) in enumerate(zip(rsus, RSUS)):
        w = [n for n in rsu.intfNames() if n != rsu.wintfs[0].name]
        if not w:
            raise SystemExit(f"{name} has no wired interface: {rsu.intfNames()}")
        wired[rsu] = w[0]
        rsu.setIP(wip + "/24", intf=w[0])
        psap.setIP(pip + "/24", intf=psap_if[k])

    def shape(node, intf):
        for c in (f"tc qdisc del dev {intf} root",
                  f"tc qdisc add dev {intf} root handle 1: htb default 20",
                  f"tc class add dev {intf} parent 1: classid 1:1 htb rate {a.wired_mbps}mbit ceil {a.wired_mbps}mbit",
                  f"tc class add dev {intf} parent 1:1 classid 1:10 htb rate {a.wired_mbps * 0.2}mbit ceil {a.wired_mbps}mbit prio 0",
                  f"tc class add dev {intf} parent 1:1 classid 1:20 htb rate {a.wired_mbps * 0.8}mbit ceil {a.wired_mbps}mbit prio 1",
                  f"tc qdisc add dev {intf} parent 1:10 handle 10: netem delay 2ms limit 100",
                  f"tc qdisc add dev {intf} parent 1:20 handle 20: netem delay 2ms limit 100"):
            node.cmd(c)
        if a.prio:                                    # CS6 (TOS 0xc0) -> high class
            node.cmd(f"tc filter add dev {intf} parent 1: protocol ip prio 1 u32 match ip tos 0xc0 0xfc flowid 1:10")
    for k, rsu in enumerate(rsus):
        shape(rsu, wired[rsu])
        shape(psap, psap_if[k])
        ok = ", 0% packet loss" in rsu.cmd(f"ping -c 1 -W 1 {RSUS[k][3]}")
        info(f"*** {RSUS[k][0]} wired {wired[rsu]} <-> psap {psap_if[k]}: {a.wired_mbps} Mbit/s, priority "
             f"{'ON' if a.prio else 'off'}, ping {'OK' if ok else 'FAILED'}\n")

    for node in radio:                                # join OCB on 5745 MHz (channel 149)
        i = node.wintfs[0].name
        for c in (f"ip link set {i} down", f"iw dev {i} set type ocb",
                  f"ip link set {i} up", f"iw dev {i} ocb join 5745 20MHz"):
            out = node.cmd(c)
            if "fail" in out or "rror" in out:
                info(f"*** OCB problem on {node.name}: {c} -> {out}\n")
    info("*** OCB joined on 5745 MHz\n")

    # static ARP between all radio nodes: no run depends on ARP timing (first ARP cost ~1 s)
    arp_dir = os.path.join(HERE, ".arp")
    os.makedirs(arp_dir, exist_ok=True)
    macs = {n: n.cmd(f"cat /sys/class/net/{n.wintfs[0].name}/address").strip() for n in radio}
    for n in radio:
        path = os.path.join(arp_dir, f"{n.name}.txt")
        with open(path, "w") as f:
            for m in radio:
                if m is not n:
                    f.write(f"neigh replace {ips[m]} lladdr {macs[m]} dev {n.wintfs[0].name} nud permanent\n")
        n.cmd(f"ip -batch {path}")
    info(f"*** static ARP: car1 knows {net.cars[0].cmd('ip neigh show nud permanent | wc -l').strip()} "
         f"neighbours (expected {len(radio) - 1})\n")

    procs = []

    def launch(node, script, name, *args):
        out = open(os.path.join(run, f"{name}.out"), "w")
        cmd = ["python3", os.path.join(HERE, "apps", script)] + [str(x) for x in args]
        procs.append((name, node.popen(cmd, stdout=out, stderr=subprocess.STDOUT)))

    try:
        if a.smoke:
            sr.GO.set()
            CLI(net)
            return
        keys = os.path.join(HERE, "keys_sim")
        launch(psap, "psap.py", "psap", "--run-dir", run, "--prio", a.prio)
        for rsu, (name, rip, wip, pip, _) in zip(rsus, RSUS):
            launch(rsu, "rsu.py", name, "--name", name, "--radio-ip", rip, "--wired-ip", wip,
                   "--psap-ip", pip, "--run-dir", run, "--prio", a.prio)
        for i, car in enumerate(net.cars[1:], start=2):
            launch(car, "hazard_rx.py", f"rx_car{i}", "--name", f"car{i}", "--run-dir", run, "--keys", keys,
                   "--ip", ips[car], "--relay", a.relay, "--prio", a.prio, "--vid", i - 1)
        launch(net.cars[0], "ego_app.py", "ego", "--id", 1, "--ip", ips[net.cars[0]], "--run-dir", run,
               "--keys", keys, "--prio", a.prio, "--duration", a.t_end - sr.CFG["t_event"] - 2, "--dup", a.ecall_dup)
        if "atk1" in fixed:
            launch(fixed["atk1"][0], "attacker.py", "attacker", "--ip", ATK[1], "--run-dir", run, "--keys", keys,
                   "--mix", a.attack, "--flood-pps", a.flood_pps)
        if a.bg_mbps > 0:                     # radio background receiver + congestion monitor (logs even if adapt 0)
            launch(fixed["bgB"][0], "bg_traffic.py", "bg_rx_bgB", "--mode", "rx", "--ip", BGB[1],
                   "--name", "bgB", "--run-dir", run)
            launch(fixed["probe1"][0], "echo.py", "echo_probe", "--ip", PROBE[1])
            launch(fixed["mon1"][0], "congestion.py", "ctl_mon", "--ip", MON[1], "--target", PROBE[1],
                   "--run-dir", run, "--adapt", a.adapt, "--thr-ms", a.thr_ms, "--mode", a.ctl_mode)
        if a.bg_wired_mbps > 0:
            for k in range(2):
                launch(psap, "bg_traffic.py", f"bg_rx_psap{k + 1}", "--mode", "rx", "--ip", RSUS[k][3],
                       "--name", f"psap{k + 1}", "--run-dir", run)

        # wait until every app has opened its log (60 cars need time to start on 2 cores)
        need = [f"rx_car{i}.csv" for i in range(2, n_cars + 1)] + ["ego_tx.csv", "ecall.csv", "psap.csv",
                                                                     "rsu1.csv", "rsu2.csv"]
        t_wait = time.time()
        while time.time() - t_wait < 180:
            dead = [n for n, p in procs if p.poll() is not None]
            missing = [f for f in need if not os.path.exists(os.path.join(run, f))]
            if dead or not missing:
                break
            time.sleep(0.5)
        if dead or missing:
            for n in dead:
                info(f"*** app {n} died:\n" + open(os.path.join(run, f"{n}.out")).read() + "\n")
            info(f"*** apps not ready: {missing[:5]}\n")
            return
        time.sleep(1)
        info(f"*** {len(procs)} apps ready after {time.time() - t_wait:.1f} s, starting the scenario\n")
        sr.GO.set()
        # background senders start 3 s after GO (t0 is at GO + 9.9 s) and run until the end
        if a.bg_mbps > 0:
            launch(fixed["bgA"][0], "bg_traffic.py", "bg_tx_bgA", "--mode", "tx", "--ip", BGA[1],
                   "--peer", BGB[1], "--mbps", a.bg_mbps, "--start-delay", 3, "--duration", a.t_end, "--ctl", 1,
                   "--name", "bgA", "--run-dir", run)
        if a.bg_wired_mbps > 0:
            for k, rsu in enumerate(rsus):
                launch(rsu, "bg_traffic.py", f"bg_tx_rsu{k + 1}", "--mode", "tx", "--ip", RSUS[k][2],
                       "--peer", RSUS[k][3], "--mbps", a.bg_wired_mbps, "--start-delay", 3,
                       "--duration", a.t_end, "--name", f"rsu{k + 1}", "--run-dir", run)
        t_fail = sr.CFG["t_event"] - a.fail_before
        fail_done, deadline = not a.rsu_fail, time.time() + a.t_end * 3 + 30
        while not sr.DONE.wait(0.02) and time.time() < deadline:
            if fail_done:
                continue
            try:
                with open(os.path.join(run, "state.json")) as f:
                    sim_t = json.load(f)["sim_t"]
            except Exception:
                continue
            if sim_t >= t_fail:                         # RSU failure: radio of rsu1 switched off
                rsus[0].cmd(f"ip link set {rsus[0].wintfs[0].name} down")
                with open(os.path.join(run, "rsu_fail.json"), "w") as f:
                    json.dump({"rsu": "rsu1", "wall_ms": time.time() * 1000.0, "sim_t": sim_t}, f)
                info(f"*** rsu1 radio switched OFF at sim t={sim_t:.1f} s\n")
                fail_done = True
        time.sleep(2)
        with open(os.path.join(run, "run_info.json"), "w") as f:
            json.dump({**vars(a), "n_cars": n_cars, "wall_s": time.time() - t_start}, f)
    finally:
        for _, p in procs:
            p.terminate()
        net.stop()
        info(f"*** Done in {time.time() - t_start:.0f} s. Logs in {run}\n")


if __name__ == "__main__":
    main()
