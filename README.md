# ResQBelt — Smart seat belt for driver medical emergencies (ResQTeam)

A smart seat belt that detects a medical emergency at the wheel (cardiac event, seizure), checks on the driver,
and brings the car to a safe stop with hazard lights, a signed V2X warning and an encrypted emergency call.
TSYP14 Technical Challenge CABINGUARD-ADI (IEEE VTS × IEEE EMBS).

## Architecture

```
 Belt (ESP32 + AD8232 ECG + MPU9250 IMU) --BLE, AES-GCM--> Laptop: medical ECU + simulator/HMI + V2X
                                                              | USB-CDC (COBS frames)
                                                    FRDM #2 vehicle ctrl + gateway --- 2WD car (motors, hazard LEDs)
                                                              | CAN-FD, SecOC (CMAC + counter + time-stamp)
                                                    FRDM #1 safety supervisor (decides MRM, signs STOP)
 Laptop --ESP-NOW (via ESP32), ECDSA-signed hazard warning--> ESP32 "nearby car"
 Laptop --MQTT over TLS, eCall--> emergency-centre laptop
```

## Quick start (laptop)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python tools/make_keys.py          # demo keys -> keys/ (git-ignored), also keys/rq_keys.h for firmware
python shared/gen_protocol.py      # protocol.yaml -> common/protocol.py + shared/generated/protocol.h
python -m pytest -q                # all tests must pass (C firmware code is cross-checked if gcc is installed)
```

## Status

| Step | What | State |
|---|---|---|
| 0 | Repo, shared protocol, SecOC / serial / BLE / V2X code | done |
| 1 | FRDM bring-up: CAN-FD bus, time sync, heartbeats, gateway, motors + lights, basic escalation | validated on hardware (4 Dec 2026) |
| 2 | Belt node: ESP32 + AD8232 ECG + MPU9250 IMU, AES-GCM over BLE; laptop monitor + recorder | working on hardware (5 Dec 2026) |
| 2b | Real belt → AI → boards: `ecu_live.py --belt ble`, replay of own recordings, `belt_report.py` (calibration + false alarms on real data) | ready, to test with the real belt |
| 4 | Medical ECU: DSP + features, model + medical rules, driver-state machine, event injection, evaluation | done on simulated + fake-belt data; real-data scripts ready (`ml/`, `ecu/`) |
| 3 | Cybersecurity: 13 attacks (`tools/attack_suite.py`), anti-spoofing + flood IDS, fake-belt rejection (`security/README.md`) | validated on hardware (5 Dec 2026): 13/13 blocked and detected |
| 5 | FRDM #1 supervisor: full escalation logic in C (+ Python twin), reasons, latched stop | validated on hardware (5 Dec 2026) |
| 6 | Simulator + driver HMI: wheel + PS5 operator pad, hands-on detection, "Are you OK?", lane keeping (`sim/`) | 6a ready, to test on the laptop |

## Try it without hardware

```bash
python tools/virtual_frdm.py                          # terminal 1: simulated FRDM #1 + #2
python tools/bench.py --port socket://localhost:5555  # terminal 2: type  speed 40  then  alert
```

## The shared protocol

`shared/protocol.yaml` is the single source of truth: CAN-FD IDs, payloads, enums, timing, BLE packet, V2X messages.
Never edit `common/protocol.py` or `shared/generated/protocol.h` by hand — edit the YAML and regenerate.
`tests/test_common.py` fails if the generated files are out of date.

| Module | Purpose |
|---|---|
| `common/secoc.py` | Authenticated CAN-FD frames: rejects forged (BAD_MAC), copied (REPLAY), delayed (LATE) frames |
| `common/usb_link.py` | Laptop ↔ FRDM #2 serial link (COBS + CRC16) |
| `common/belt_crypto.py` | Encrypted belt packets (AES-128-GCM, replay-protected) |
| `common/v2x_msgs.py` | Signed hazard warning (ECDSA P-256) and eCall message |

## Repository layout

```
shared/       protocol.yaml + generator      common/     laptop shared code (generated protocol, crypto, links)
firmware/     belt_node_esp32, frdm1_supervisor, frdm2_vehicle_gw, v2x_esp32
ecu/  ml/  sim/  security/  v2x/  integration/  hardware/  tests/  tools/  docs/
```

## Medical ECU (step 4)

```bash
python tools/virtual_frdm.py                                   # terminal 1: simulated FRDM #1 + #2
python tools/ecu_live.py --port socket://localhost:5555        # terminal 2: fake belt -> ECU -> MEDICAL_STATE
                                                               #   type: inject seizure | inject pause | inject vt | ok
python tools/fake_belt.py --scenario seizure_demo              # look at a fake belt stream
python ml/train.py && python ml/evaluate.py                    # retrain + all result tables/figures (ml/results/)
```
See `ecu/README.md` and `ml/README.md`.

## Real belt → AI → boards (step 2b)

```bash
python tools/ecu_live.py --port none --belt ble          # real belt over Bluetooth -> AI, no boards (watch the decisions)
python tools/ecu_live.py --port COM5 --belt ble          # real belt -> AI -> FRDM #2 -> CAN-FD -> FRDM #1 -> car
                                                         #   type: inject seizure | inject pause | ok | why
python tools/belt_monitor.py --record data/rec/quiet_1.npz --label quiet --duration 120     # own recordings
python tools/belt_report.py "data/rec/*.npz"            # calibration + false alarms on real data -> data/rec/report.md
python tools/ecu_live.py --port none --belt replay:data/rec/laughing_1.npz                  # replay one recording live
```
Only one program can be connected to the belt at a time (close belt_monitor before ecu_live --belt ble).
