# ecu — Medical ECU (laptop, Python)

Decides the driver's **medical** state 10 times per second from the belt stream. FRDM #1 decides the vehicle
response (WARN 4 s → HAZARD → DECEL → signed STOP → ECALL).

```
BeltSample (100 ms) ──> ml/features.py ──> model (ml/models/medical_model.joblib) ──> rules.py ──> state_machine.py ──> MedicalStateMsg 0x080
   (fake / UDP / BLE)    filters, R-peaks,     p(normal, cardiac,               hard medical      debounce +            state, class, confidence,
   + injection.py        HRV, QRS, EMG, IMU,   seizure, artefact)               rules + reason    hysteresis            hands, sensor_ok, HR, resp
                         breathing
```

| File | What |
|---|---|
| `pipeline.py` | `MedicalEcu.feed(BeltSample or None) -> Assessment` (state, class, confidence, hr, resp, reason, probs, proc_ms); `to_msg()` |
| `rules.py` | sensor-quality rules F1-F6, cardiac rules C1-C4, seizure rules S1-S3; every decision has a readable reason (`python -m ecu.rules` lists them) |
| `state_machine.py` | NORMAL / CHECKING / ALERT / UNRESPONSIVE / UNKNOWN with evidence timers; a single window never alerts |
| `injection.py` | mixes seizure / pause / VT / VF / faults into the live (real or fake) belt stream for safe demos |

## Run

```bash
python tools/virtual_frdm.py                                     # terminal 1 (or the real boards)
python tools/ecu_live.py --port socket://localhost:5555          # terminal 2, fake belt; then type:  inject seizure
python tools/ecu_live.py --port COM5                             # real FRDM #2 (MCU-Link virtual COM)
python tools/ecu_live.py --port none --belt fake:cardiac_demo    # ECU only, no boards
python tools/fake_belt.py --scenario seizure_demo --udp 127.0.0.1:5601   +   ecu_live.py ... --belt udp:5601
```

## Decision summary (thresholds in `rules.T`)

| Situation | State / class | When |
|---|---|---|
| no packet > 500 ms, leads-off flag, flat-line, saturated ECG, IMU error | UNKNOWN / SENSOR_FAULT | ≤ 1 s; 4 s of clean signal before leaving |
| no heartbeat ≥ 3 s (ECG valid) | ALERT / CARDIAC; ≥ 6 s UNRESPONSIVE | at once (the rule already waited 3 s) |
| HR ≥ 150 with consistent wide complexes (VT-like), ECG not muscle-dominated, little motion | ALERT / CARDIAC | 1.5 s of evidence |
| fast, chaotic, no isoelectric baseline (VF-like) | ALERT / CARDIAC; ≥ 6 s UNRESPONSIVE | 1.5 s |
| model p(cardiac) ≥ 0.7, little motion | ALERT / CARDIAC | 2 s |
| model p(seizure) ≥ 0.5 + rhythmic 2-7 Hz motion or ECG muscle noise | ALERT / SEIZURE; ≥ 20 s or no breathing UNRESPONSIVE | 1.5 s |
| short burst, clean normal rhythm (laugh, cough, bump) | NORMAL / ARTEFACT | — |

A confirmed event seen by the remaining sensor still counts during a fault of the other one (e.g. a seizure that
pulls the electrodes off), but a fault alone never raises an emergency. `hands` is ON until the simulator
(step 6) provides it (`hands on|off|erratic` command in `ecu_live.py`).
