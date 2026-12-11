# ResQBelt — demo video (2 min): copy-paste guide

Folder: `C:\Users\halah\Downloads\resqbelt_step1\resqbelt_step1\resqbelt`
Ports: FRDM #2 = **COM7**, V2X gateway ESP32 = **COM5** (check with the command in "If something goes wrong").

## 0. Before recording (checklist)

- [ ] FRDM #1 + FRDM #2 plugged in (FRDM #2 on the laptop USB = COM7), car battery ON.
- [ ] Gateway ESP32 on the laptop USB (COM5). Nearby-car ESP32 on its power bank, OLED shows **ROAD CLEAR**.
- [ ] Belt ESP32 on the **power bank only**. Pads on: red / yellow 4–5 cm apart on the sternum.
- [ ] PS5 pad connected by Bluetooth.
- [ ] Phone ready to film the hardware (belt on the chest, car LEDs, nearby-car OLED).
- [ ] Snipping Tool → Record (camera icon) to film the laptop screen.

Every PowerShell window starts with these two lines:

```powershell
cd C:\Users\halah\Downloads\resqbelt_step1\resqbelt_step1\resqbelt
.venv\Scripts\activate
```

## 1. Clip A — the real belt signal (10 s, simulator NOT running)

```powershell
python tools\belt_monitor.py
```

Film the live ECG / motion / breathing plots + phone shot of the belt. Wait until the heart rate is stable.
**Close the window (or Ctrl+C) before step 2**: the belt accepts only one Bluetooth connection.

## 2. Start the prototype (3 PowerShell windows, in this order)

**Window 1 — emergency-call broker (leave it open):**

```powershell
& "C:\Program Files\mosquitto\mosquitto.exe" -c keys\mosquitto\mosquitto.conf
```

**Window 2 — emergency-centre screen (small window, top-right):**

```powershell
python tools\psap_screen.py
```

It must say `connected to localhost:8883 (TLS, certificate psap)`.

**Window 3 — car simulator + driver HMI (window top-left):**

```powershell
python sim\simulator.py --port COM7 --driver pad --belt ble --v2x COM5 --ecall localhost
```

Wait for `[belt] connected to ResQBelt-01`, `eCall: connected to localhost:8883`, `V2X gateway: port COM5 open`,
and the driver monitor showing **NORMAL** with a real heart rate (not `SENSOR_FAULT`, not `HR 0`).
Optional: **F3** shows the live belt plots inside the HMI (press F3 again to go back to the driver-monitor panel).

## 3. Clip B — the cases (one recording, then cut)

| # | Case | Do | Expected |
|---|---|---|---|
| 1 | Normal driving (~12 s) | Drive at 40 km/h with the pad (R2 / D-pad up = speed) | DRIVING, **NORMAL**, real HR, IDS alerts 0 |
| 2 | Seizure + OK (~18 s) | Press **1** (keyboard). When "Are you OK?" appears: **Cross** on the pad | CHECKING → ALERT (~3.5 s) → "Are you OK?" + voice → OK → driving again: no stop, no V2X, no call |
| 3 | Heart attack, no answer (~30 s) | Press **Triangle** (VF). Touch nothing | ALERT → "Are you OK?" 4 s → HAZARD (hazard lights, V2X warning) → pulls onto the shoulder → STOPPED → **ECALL** → emergency centre "ACKNOWLEDGED". Phone: car LEDs + OLED **!! DANGER** |
| — | Reset | Press **R** (keyboard) or **Options** | Driver monitor NORMAL at once, voice "System reset. Ready to drive.", nearby car back to ROAD CLEAR |
| 4 | Attack on the car (~15 s) | While driving: **R1** (attack "stop" = fake STOP). Optional: **PgDn** (keyboard) to choose another attack (e.g. "drive" 120 km/h, "medical"), **R1** | The car keeps driving normally, **IDS alerts** goes up: attack blocked |
| (opt.) | Sensor fault (~5 s) | Press **4** (electrode off), then **0** to stop it | **UNKNOWN / SENSOR FAULT**, car keeps driving: no false emergency |

Then quit the simulator: **Esc**.

## 4. Clip C — attack on the radio (simulator closed, gateway still on COM5)

```powershell
python tools\v2x_attack.py --gateway COM5
```

Film the terminal (every forged / replayed / tampered message rejected) + phone shot of the nearby-car OLED:
it stays **ROAD CLEAR** during attacks 1–7; only step 8 (genuine warning) shows DANGER, then clears.

## 5. Editing (Clipchamp)

- Order: Clip A (10 s) → case 1 → case 2 → case 3 → case 4 → Clip C → end title (5 s). Total ≈ 2 min.
- Speed up the waiting parts ×2–×4 (case 3 stop, Clip C). Phone shots as picture-in-picture.
- End title: "ResQBelt: detect → stop safely → warn nearby cars → call for help — signed and encrypted."

## Keys (operator = keyboard, driver = PS5 pad)

| Key | Action |
|---|---|
| Left stick / R2 / L2 / D-pad up-down | steer / speed +/- (driver) |
| Cross (pad) | **OK** "I'm fine" (driver) |
| 1 | inject seizure |
| Triangle / 3 | inject VF (cardiac arrest) |
| Circle / 2 | inject cardiac pause |
| Square / 0 | stop the injected event |
| L1 / 4 | sensor fault (leads off) |
| PgUp / PgDn (keyboard) | choose a car attack (the pad's D-pad = speed while it drives) |
| R1 / A | launch the chosen car attack |
| Options / R | service reset after a stop |
| F3 | belt plots on/off |
| Esc | quit |

## If something goes wrong

- **List the COM ports:** `[System.IO.Ports.SerialPort]::GetPortNames()` (unplug/replug a board to see which one it is).
- **`No module named ...`:** the `.venv\Scripts\activate` line was not run in that window.
- **Driver monitor stays `SENSOR_FAULT` / HR 0:** pads not touching well — press them, wait 5 s; no "Are you OK?" will
  come if you keep your hands on the pad.
- **Belt not found:** close `belt_monitor.py` (only one Bluetooth connection), check the belt power bank.
- **Emergency centre "connection refused":** window 1 (mosquitto) is not running.
- **Car stopped and nothing reacts:** press **R** (service reset).
- **Never** run `make_keys.py --force`, never erase the belt flash.
