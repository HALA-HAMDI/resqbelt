# Belt node firmware (ESP32 DevKit V1)

AD8232 ECG at 250 Hz + MPU9250 IMU at 100 Hz → one packet per 100 ms → AES-128-GCM → BLE notification
(packet layout and units: `shared/protocol.yaml`, section `ble`). Wiring and safety: `hardware/step2_belt_wiring.md`.

## Build and flash (VS Code + PlatformIO)
1. Run `python tools/make_keys.py` once in the repo, if not already done. The firmware takes `RQ_BELT_KEY` from `keys/rq_keys.h`.
2. VS Code → PlatformIO → **Open Project** → `firmware/belt_node_esp32`. The first build downloads the ESP32 platform and NimBLE.
3. Plug in the ESP32 (micro-USB data cable).
   - If no COM port appears, install the USB driver: **CP210x** (Silicon Labs) or **CH340**, depending on the chip next to the USB port.
4. PlatformIO toolbar: ✓ **Build**, then → **Upload**.
   - If upload hangs on `Connecting....`, hold the **BOOT** button until it starts writing.
5. 🔌 **Serial Monitor** (115200): one status line per second.
   - Type `p` + Enter to plot the raw ECG (PlatformIO / Arduino Serial Plotter).
   - Type `s` to go back to status lines.

## What it sends
- Name `ResQBelt-01`, service `6e400001-…`, notify characteristic `6e400003-…`.
- Packet 197 bytes = header 10 (clear, authenticated) + 171 encrypted + 16 tag. The receiver needs a BLE MTU ≥ 200; Windows negotiates 247+.
- `seq` = (boot counter << 20) | packet number. The boot counter is kept in flash, so a nonce is never reused with the same key.
