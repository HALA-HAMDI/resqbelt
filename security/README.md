# Security — Step 3: attacks, IDS, threat model

## Threat model
- **Attacker on the CAN bus**: a compromised node (infotainment unit, OBD dongle). In the demo the laptop plays this
  node: FRDM #2 forwards laptop frames to the bus unchanged, so FRDM #1 sees what a node on the bus would send.
  It can read, record, change, delay and re-send every frame, and send any CAN id. It does **not** have the SecOC key.
- **Attacker near the car (Bluetooth)**: a fake belt advertising "ResQBelt-01", or someone recording / changing belt
  packets. It does **not** have the belt key.
- Out of scope (paper: limitations): physical access to the boards, key extraction, a true bus-saturation DoS
  (our flood is limited to ~400 frames/s by the 115200-baud serial gateway; real mitigation = a bus guardian / transceiver).

## Defences
| Layer | Defence | Detects |
|---|---|---|
| CAN-FD | AES-128-CMAC (8 B MAC) on every frame | forged / tampered frames → `BAD_MAC` |
| CAN-FD | freshness counter = max(last+1, synced time) | re-sent frames → `REPLAY` |
| CAN-FD | timestamp, laptop = time master | frames older than 100 ms → `LATE` |
| CAN-FD | each node knows the ids only it sends | its own id from someone else → `SPOOFED_ID` (before the MAC check) |
| CAN-FD | FRDM #1 IDS: alerts on the bus (max 10/s), ≥ 20 rejections in 1 s → `FLOOD` at once; rate-limited log | flood, scans |
| BLE | AES-128-GCM, header = AAD, nonce from (boot counter, packet number) | fake / changed / replayed belt packets |
| BLE | laptop drops a device that sends ≥ 20 packets failing authentication and 0 valid; ignores it 60 s | fake belt |
| Safety | a rejected frame is ignored: the car does what the genuine messages say; stops are latched until a genuine RESET | — |

## Tools
- `tools/attack_suite.py --port COM5 --label hardware` — automatic campaign (13 attacks, ~90 s), report in `results/attacks/`.
- `tools/bench.py` / `tools/ecu_live.py` command `attack NAME` (live demo), `ids` (counters); `bench.py --ids-log file.csv`.
- `tools/fake_belt.py --udp 127.0.0.1:5601 --attack wrongkey|inject|tamper|replay` + `tools/ecu_live.py --belt udp:5601`.
- Fake belt on the real ESP32: `pio run -e attacker -t upload` (wrong key), then `pio run -t upload` to restore.

## Finding during development
Printing every rejected frame on FRDM #1's (blocking) debug console would let a flood slow down the supervisor loop:
the logging itself becomes a denial of service. Fixed: at most 3 lines per second + one summary line.
