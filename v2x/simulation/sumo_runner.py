"""SUMO <-> Mininet-WiFi runner: headless, paced to wall clock, scripted ego emergency.
At t0 the ego moves to the hard shoulder (fwd lane 0, only vClass custom1 = the ego may use it)
while braking to 0 in decel_s seconds, then stays stopped there. Followers keep driving."""
import json, os, threading, time, traceback
from mn_wifi.mobility import Mobility
from mn_wifi.sumo.runner import sumo

CFG = dict(gui=False, seed=1, step=0.1, t_event=10.0, decel_s=5.5, lc_s=3.0, shoulder_lane=0,
           t_end=40.0, ego="0", run_dir="/tmp/resq_run")
GO = threading.Event()     # topo.py sets it when all apps are ready
DONE = threading.Event()   # set by the runner at the end


def _write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def _far(i):
    return (-5000.0 - 100.0 * i, -5000.0, 0)


class resq_sumo(sumo):
    def start(self, cars, config_file, clients, port, exec_order, extra_params):
        try:
            self._run(cars, config_file, port)
        except Exception:
            traceback.print_exc()
        finally:
            DONE.set()

    def _run(self, cars, config_file, port):
        import traci   # pip version, not the old copy bundled in mn_wifi
        c = CFG
        cmd = ["sumo-gui" if c["gui"] else "sumo", "-c", config_file,
               "--step-length", str(c["step"]), "--seed", str(c["seed"]),
               "--lanechange.duration", str(c["lc_s"]),          # lane change takes lc_s seconds (smooth)
               "--time-to-teleport", "-1", "--no-step-log", "true", "--no-warnings", "true"]
        if c["gui"]:
            cmd += ["--start", "--delay", "0"]
        traci.start(cmd, port=port)

        for i, car in enumerate(cars):            # park every station far away until its vehicle exists
            car.position = _far(i)
            car.set_pos_wmediumd(car.position)
        traci.simulationStep()
        if c["ego"] not in traci.vehicle.getIDList():
            raise RuntimeError("ego vehicle '0' was not inserted: check scenario/minimal.rou.xml")
        traci.vehicle.setLaneChangeMode(c["ego"], 0)   # ego never changes lane by itself

        self.setWifiParameters()
        self.set_mob_started()
        GO.wait()

        pos_f = open(os.path.join(c["run_dir"], "positions.csv"), "w", buffering=1)
        pos_f.write("wall_ms,sim_t,veh,x,y,speed,lane\n")
        seen, t0_done, hold_done = set(), False, False
        nxt = time.time()
        while Mobility.thread_._keep_alive:
            traci.simulationStep()
            sim_t = traci.simulation.getTime()
            wall_ms = int(time.time() * 1000)

            if not t0_done and sim_t >= c["t_event"]:          # t0 = start of the minimal-risk manoeuvre (HAZARD)
                t0_done = True
                _write_json(os.path.join(c["run_dir"], "t0.json"),
                            {"t0_ms": time.time() * 1000.0, "sim_t": sim_t})
                traci.vehicle.changeLane(c["ego"], c["shoulder_lane"], 1e6)   # pull over to the shoulder
                traci.vehicle.slowDown(c["ego"], 0.0, c["decel_s"])           # 40 -> 0 km/h in decel_s
            if t0_done and not hold_done and sim_t >= c["t_event"] + c["decel_s"] - c["step"]:
                traci.vehicle.setSpeed(c["ego"], 0.0)          # keep it stopped
                hold_done = True

            ids = set(traci.vehicle.getIDList())
            allpos = {}
            for vid in ids:
                x, y = traci.vehicle.getPosition(vid)
                allpos[vid] = (round(x, 1), round(y, 1))
                spd = traci.vehicle.getSpeed(vid)
                idx = int(vid)
                if idx < len(cars):
                    cars[idx].position = (x, y, 0)
                    cars[idx].set_pos_wmediumd(cars[idx].position)
                pos_f.write(f"{wall_ms},{sim_t:.1f},{vid},{x:.2f},{y:.2f},{spd:.2f},{traci.vehicle.getLaneIndex(vid)}\n")
                if vid == c["ego"]:
                    _write_json(os.path.join(c["run_dir"], "state.json"),
                                {"x": x, "y": y, "speed": spd, "sim_t": sim_t,
                                 "lane": traci.vehicle.getLaneIndex(vid)})
            _write_json(os.path.join(c["run_dir"], "pos.json"), allpos)   # read by the relay apps
            for vid in seen - ids:                              # vehicle left the road
                if int(vid) < len(cars):
                    cars[int(vid)].position = _far(int(vid))
                    cars[int(vid)].set_pos_wmediumd(cars[int(vid)].position)
            seen = ids

            if sim_t >= c["t_end"]:
                break
            nxt += c["step"]
            time.sleep(max(0.0, nxt - time.time()))
        traci.close()
        pos_f.close()
