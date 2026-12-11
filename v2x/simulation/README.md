# ResQBelt — V2X simulation (Mininet-WiFi + SUMO)

Simulation part of **ResQBelt** (IEEE TSYP14, IEEE VTS × IEEE EMBS "CABINGUARD-ADI").
A smart seat belt detects a medical emergency; the car pulls over to the hard shoulder and stops, then
sends (a) a signed **HAZARD_WARNING** to nearby vehicles and (b) an **eCall** to the emergency centre (PSAP)
through a roadside unit (RSU). This simulation measures how fast and how reliably both messages arrive with
dense traffic, background traffic, attacks and a failed RSU.

**Definitions.** *t0* = start of the minimal-risk manoeuvre (MRM, HAZARD phase): the car starts the safe stop
(lane change to the shoulder, 40 → 0 km/h in 5.5 s) and sends its first hazard warning. In the real system t0
comes after about 3–5 s of AI detection (on real belt data: seizure ≈ 3.2–3.7 s, VF-like rhythm ≈ 5 s), plus the
4 s "Are you OK?" window when the driver is still responsive (ALERT); it is skipped when the ECU reports
UNRESPONSIVE (direct HAZARD). If the belt gives no usable signal and the driver's hands are off the wheel for
10 s, the system also starts the 4 s "Are you OK?" window (no-signs-of-life path), so t0 comes about 14 s after the
last sign of life. For the medical-event paths, detection → first warning ≈ 3–9 s + the radio latency measured
here.
*Hazard-warning latency* = signing by the ego car (during the manoeuvre or once stopped) → verified reception by
another vehicle. *eCall latency* = issue of the eCall (first attempt) →
PSAP acknowledgement received by the car. The simulation issues the eCall at t0; the real system issues it once
the car is stopped (protocol.yaml: HAZARD 0.5 s + DECEL 5.5 s + 0.5 s, i.e. at most 6.5 s after t0, earlier if the
car is already stopped before the end of DECEL). `--ecall-delay 6.5` (apps/ego_app.py) reproduces that timing;
since the latency is measured from the issue, the wait is not included.

**Headline results** (`results/analysis/table_main.md`): hazard PDR within 300 m 97.4–99.9 % with the RSU
available; every approaching vehicle warned 7–12 s before it came within 100 m of the stopped car.

## Requirements
- Ubuntu 24.04, SUMO 1.28 (`SUMO_HOME=/usr/share/sumo`), Mininet-WiFi with wmediumd (see `requirements.txt`).
- Python packages for **root's** python3 (everything runs with `sudo -E python3`): `requirements.txt`.
- After a crash: `sudo pkill sumo; sudo mn -c`

## One command per experiment
| What | Command | Time |
|---|---|---|
| Emulator calibration (60 cars, radio background 0/2/5/10 Mbit/s) | `sudo -E python3 run_experiments.py --calibrate` | 9 min |
| Main sweep (3 densities × c1/c2/c3 × 5 seeds + attack at 1000 frames/s) | `sudo -E python3 run_experiments.py --bg-mbps 5 --seeds 1 2 3 4 5` | 70 min |
| Dual-path eCall (c2r/c3r × 3 densities × 5 seeds) | `sudo -E python3 run_experiments.py --bg-mbps 5 --seeds 1 2 3 4 5 --configs c2r c3r --attack-seeds 0` | 45 min |
| Attack at 200 frames/s | `sudo -E python3 run_experiments.py --bg-mbps 5 --seeds 1 2 3 --flood-pps 200` | 5 min |
| Re-compute all run summaries from the logs | `sudo -E python3 run_experiments.py --summarize-only --force` | 2 min |
| Tables, figures, paper text | `python3 analyze.py` | 30 s |
| Why an eCall needed several attempts | `python3 diag_ecall.py` | 5 s |

`run_experiments.py` is resumable: finished runs (folders with `summary.json`) are skipped, so the same command
can be run again after a stop. Add `--plan` to see the runs and the time estimate without running anything.
Long runs: `sudo -E nohup python3 run_experiments.py ... > sweep.txt 2>&1 &` then `tail -5 sweep.txt`.

Single run by hand (logs in `results/minimal/`, summary with `python3 quick_report.py results/minimal`):

    sudo -E python3 topo.py                                   # 4 cars, minimal scenario
    sudo -E python3 topo.py --scenario scenario/gen/d30_s1.sumocfg --relay 1 --rsu-fail 1 --prio 1
    sudo -E python3 topo.py --attack 1 --flood-pps 200        # attacker station
    sudo -E python3 topo.py --smoke                           # network only + Mininet CLI

## Configurations
| Name | RSU near the ego | Priority (wired HTB CS6 + congestion detection with automatic reconfiguration) | V2V relay | Dual-path eCall |
|---|---|---|---|---|
| c1 | OK | no | no | no |
| c2 | OK | yes | no | no |
| c3 | switched off 5 s before t0 | yes | yes | no |
| c2r | OK | yes | no | yes |
| c3r | switched off 5 s before t0 | yes | yes | yes |

Background in every config: 5 Mbit/s on the radio (fixed stations bgA → bgB near the ego) and 15 Mbit/s on
each 10 Mbit/s RSU–PSAP link. Densities 10 / 30 / 60 vehicles per km (both directions) in the 1 km window
around the ego = 11 / 31 / 61 radio vehicles.

## Files
| File | Role |
|---|---|
| `topo.py` | Builds one run: cars, rsu1 (900,108, can fail), rsu2 (300,108), PSAP host, probe1/mon1/bgA/bgB, optional attacker atk1; 802.11p OCB on 5745 MHz, wmediumd, static ARP, HTB on the wired links; starts the apps |
| `sumo_runner.py` | SUMO runner paced to wall clock; at t0 (sim 10 s, start of the minimal-risk manoeuvre) the ego moves to the hard shoulder and stops in 5.5 s; writes positions.csv, t0.json, state.json, pos.json |
| `gen_scenario.py` | Generates `scenario/gen/d<density>_s<seed>.sumocfg` (vehicles spread uniformly in the window at t0) |
| `run_experiments.py` | Runs all experiments, resumable; per run `summary.json`, `lat.csv`, `cpu.json`; `results/raw.csv` |
| `analyze.py` | Mean ± 95 % CI tables (CSV + markdown), IEEE figures (PDF + PNG), `paper_text.md` in `results/analysis/` |
| `quick_report.py` | Readable summary of one run folder |
| `diag_ecall.py` | Timeline (ego / RSU / PSAP / relays) of every eCall that needed more than one attempt |
| `gen_keys.py` | Generates the simulation keys in `keys_sim/` (id 999 = attacker, never trusted) |
| `apps/ego_app.py` | Ego: signed hazard 10 Hz for 6 s then 1 Hz; eCall (driver_state "UNRESPONSIVE", event_class "CARDIAC" or "SEIZURE", mrm_phase "ECALL") to the best RSU or relay car, retry 2 s, optional dual path, `--ecall-delay` |
| `apps/hazard_rx.py` | Every other car: verifies (signature, ±2 s freshness, sequence), logs the reason of each rejection; with `--relay 1` re-broadcasts each accepted original once (contention-based forwarding) and relays the eCall |
| `apps/rsu.py` | RSU: radio ↔ wired bridge for the eCall, "RSU alive" beacon every 0.5 s |
| `apps/psap.py` | PSAP: logs and acknowledges eCalls on both wired links |
| `apps/attacker.py` | Forged, tampered, replayed, malformed frames and flood |
| `apps/bg_traffic.py`, `apps/congestion.py`, `apps/echo.py` | Background traffic; congestion detection with automatic reconfiguration (moving average of the probe delay over 10 probes at 10 Hz, threshold 15 ms, binary or gradual rate reduction of the background; it reacts, it does not predict); probe echo |
| `common/v2x_msgs.py`, `common/protocol.py` | Message formats (identical to the hardware demo) |
| `scenario/` | 2 km road, `fwd` has 3 lanes (lane 0 = hard shoulder, only the ego may use it), `bwd` 2 lanes |
| `tests/test_msgs.py` | Unit test of the message formats |
| `tools_debug/` | One-off test scripts and older sweeps from development (not needed to reproduce the results) |

## Messages (unchanged from the hardware demo)
- HAZARD_WARNING: `<BIIIBiiHHB` (27 bytes) + ECDSA P-256 signature r‖s (64 bytes) = 91 bytes, broadcast UDP 5000.
  Accepted only if the signature is valid, |now − timestamp| ≤ 2000 ms and seq > last seq of that station.
- ECALL: JSON (vehicle_id, timestamp_ms, lat, lon, heading_deg, speed_kmh, driver_state, event_class, hr_bpm,
  resp_rpm, mrm_phase, occupants), UDP 5001, retried every 2000 ms until acknowledged. Same 12 fields and the
  same value vocabulary as the live demo; in the demo driver_state / event_class come from the ECU at that moment
  (for example "UNKNOWN" when there is no belt signal), in the simulation they are fixed (driver_state
  "UNRESPONSIVE", event_class "CARDIAC" or "SEIZURE", mrm_phase "ECALL"). The simulation has no ECU, so hr_bpm /
  resp_rpm are placeholders (0, or `--hr-bpm` / `--resp-rpm`). In the sweep the eCall is issued at t0 with
  speed_kmh ≈ 40; in the demo it is issued once stopped (0 km/h).
- The sweep was run with the earlier numeric codes (3 / 1 / 5). The string values make the eCall about 27 bytes
  longer (≈ 221 → 248 bytes, still one packet): about 0.04 ms more airtime at 6 Mbit/s and 0.02 ms on the
  10 Mbit/s backhaul, while eCall latencies are 7–6 000 ms, and no code depends on these values, so the runs were
  not repeated (one check run confirmed the new eCall is acknowledged on the first attempt). The eCall latency of
  all runs was re-computed from the logs with the definition above (`run_experiments.py --summarize-only --force`).

## Consistency with the hardware demo
- **Messages:** HAZARD_WARNING bytes (91) identical; eCall JSON with the same 12 fields and the same value
  vocabulary (values fixed in the simulation, taken from the ECU in the demo; speed_kmh ≈ 40 at issue in the sweep,
  0 km/h in the demo).
- **Security rules:** valid ECDSA P-256 signature, |now − timestamp| ≤ 2 s, sequence number higher than the last
  one from that station, in the simulation, the live demo and the ESP32 receiver.
- **Three radios:** target = IEEE 802.11p / ITS-G5 at 5.9 GHz; simulation = 802.11p OCB on 5745 MHz (5.9 GHz is
  disabled in the VM's regulatory database); live demo = ESP-NOW on 2.4 GHz (Wi-Fi channel 1) between two ESP32.
  Same message bytes and security rules on all three.
- **Repetition rate:** simulation 10 Hz for 6 s then 1 Hz (ETSI DENM-like); live demo 2 Hz during HAZARD/DECEL
  then 1 Hz once stopped, because the ESP32 verifies every ECDSA signature in software (in a 150-frame flood test
  it verified 20 and its input queue dropped 133).
- **Clock:** the live demo sends a signed TIME_BEACON (1 Hz, ECDSA) because the ESP32 has no clock; the simulation
  uses the shared VM clock. The ±2 s freshness rule is the same.
- **Timing:** both start the hazard warning at the HAZARD phase (t0). The real system issues the eCall once the car
  is stopped (at most ≈ 6.5 s later), the simulation at t0; the eCall latency is measured from its issue in both
  cases.
- **End of the emergency:** after a reset the demo sends 3 signed CANCEL messages 0.5 s apart; the simulation does
  not model the end of the emergency.
- **Security of the eCall:** TLS 1.3 + client certificates in the demo; not modelled in the simulation (plain UDP).
- **Numbers:** hazard warning median 4.0–4.8 ms in the simulation (including an emulator baseline of about 4 ms
  with 61 vehicles, less at low density; median 1.6 ms at 10 veh/km) vs
  4 ms on hardware (laptop signs → USB → ESP-NOW → ESP32 verifies): same order of magnitude, not a validation of
  each other. eCall: simulation 7–24 ms median with priority (UDP) vs hardware 16–63 ms (MQTT over TLS 1.3, client
  certificates, local broker, persistent connection): consistent.
- **No-priority eCall (2.1–6.1 s):** the RSU–PSAP backhaul is deliberately overloaded (15 Mbit/s of best-effort
  traffic on a 10 Mbit/s link) to show the effect of priority; in an unloaded network the eCall is fast without
  priority too.
- **Same-sequence replays accepted (~100 per flood level):** genuine, fresh frames re-delivered to cars that had
  missed the original; the rules allow them and they carry correct information, so "0 harmful receptions
  accepted" stays true.

## Limitations and future work
- 802.11p OCB on 5745 MHz in a VM; OCB data frames are non-QoS, so 802.11e/EDCA radio priority cannot be shown
  (priority is applied on the wired backhaul and by the congestion detection with automatic reconfiguration).
- wmediumd's per-node cost limits the radio background to about 5 Mbit/s with 61 vehicles and adds a baseline
  delay of about 4 ms with 61 vehicles (less at low density; median 1.6 ms at 10 veh/km); radio saturation is studied in a 6-node topology at 40 Mbit/s (`results/ctl_*`,
  `results/adapt0_*`). Relay suppression is limited by the emulator timing (about 11 relayed copies per warning at
  60 veh/km). With the RSU failed and the dual-path eCall at 60 veh/km, the hazard PDR is 89.2 ± 15.4 % (one run at
  68.5 %) with 12.0 relayed copies per warning: sending each eCall twice adds relay load at high density.
- Trust model: the simulation pre-loads the stations' public keys; real V2X uses certificates (IEEE 1609.2 /
  ETSI TS 103 097) with changing pseudonym certificates for privacy.
- Relay coverage gap at 10 veh/km: in 2 of 5 seeds no relay vehicle could reach a working RSU for 6–8 s; more RSUs,
  or the eCall also going over the cellular network as in a real car, would close it.
- In the simulation the eCall is plain UDP JSON with application-level retries: it is neither encrypted nor
  authenticated (relay vehicles can read it, and forged eCalls or ACKs were not tested), so the simulation measures
  transport timing and reliability only. Confidentiality and authentication of the eCall are shown in the hardware
  demo (MQTT over TLS 1.3 with client certificates and a per-role ACL, ACK in 16–63 ms). eCall over MQTT/TLS inside
  Mininet, including through relay vehicles, is future work.
- The network simulation is not connected live to the laptop driving simulator; both use the same message code
  (common/v2x_msgs.py), protocol timings (protocol.yaml) and security rules, and the live radio link of the
  prototype is the ESP-NOW demo.
- All nodes share the VM clock; Python applications on a 2-core VM (each run records the idle CPU).
- Future work: an ML-based congestion predictor (the current reconfiguration only reacts), a monitoring dashboard
  for the RSU / PSAP side, a shorter first eCall retry, and a longer contention timer to reduce the relayed copies
  at high density.
