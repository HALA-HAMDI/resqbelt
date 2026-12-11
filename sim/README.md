# sim — Step 6: driving simulator + driver HMI

`python sim/simulator.py --port COM7` (real boards) · `--port socket://localhost:5555` (virtual boards) · `--port none`.
Add `--belt ble` for the real belt (default: fake belt, normal driving). It replaces bench.py / ecu_live.py: close them first.

- **Driver** (steering wheel): steer, OK button ("Are you OK?"), speed + / − (cruise control, no pedals; the hat works too).
  First start with a wheel → mapping screen (F2 to redo); saved in `sim/controls.json`.
- **Hands on the wheel** from the steering itself (`sim/controls.py`, HandsDetector): no movement for 5 s → OFF,
  ≥ 4 large left-right reversals within 2 s → ERRATIC. Sent in MEDICAL_STATE.hands → FRDM #1's "no signs of life" rule.
- **Operator** (PS5 gamepad or keyboard, F1): inject seizure / cardiac pause / VF / sensor fault, choose + launch attacks, service reset.
- Screen: road with bends (the driver must keep correcting), speed + set speed, MRM phase and reason, "ARE YOU OK?" with the
  4-s countdown and a beep, lane keeping during the safe stop, ECALL banner, driver monitor (state, HR, breathing, sensors),
  IDS alerts. The speed shown is the real car's (VEHICLE_STATUS); after an emergency stop the set speed goes back to 0.
- Keyboard only: arrows steer / speed, SPACE = OK, H = hands off, 1/2/3/0/4 events, PgUp/PgDn + A attacks, R reset.
