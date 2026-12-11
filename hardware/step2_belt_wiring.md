# Step 2 — belt node wiring (ESP32 DevKit V1 + AD8232 + MPU9250)

## ⚠️ Safety first
- When electrodes are on a person, power the ESP32 from a **power bank only**.
- **Never from a laptop that is plugged into the mains** (unplug the charger, or use the power bank).
- Flash and debug **with the electrodes off the body**.
- AD8232 is a hobby ECG front-end, **not a medical device**: the signal is for the prototype only.

## AD8232 (ECG) → ESP32

| AD8232 pin | ESP32 DevKit V1 | Notes |
|---|---|---|
| 3.3V | 3V3 | **3.3 V only** |
| GND | GND | |
| OUTPUT | **GPIO34** (D34) | ADC1 (works while Bluetooth runs; ADC2 pins do not) |
| LO+ | GPIO32 (D32) | goes high when an electrode is off |
| LO- | GPIO33 (D33) | |
| SDN | not connected | (or 3V3) |

Electrodes (3 pads on the 3.5 mm cable), first test on the chest:
- **RA (red)**: under the right collarbone.
- **LA (yellow)**: under the left collarbone.
- **RL (green)**: right lower ribs.

Later, the pads move into the belt strap. Keep the same triangle as far as possible.

## MPU9250 (IMU) → ESP32 (I2C)

| MPU9250 pin | ESP32 | Notes |
|---|---|---|
| VCC | 3V3 | |
| GND | GND | |
| SCL | **GPIO22** | |
| SDA | **GPIO21** | |
| AD0 | GND (or open) | I2C address 0x68 |
| NCS | 3V3 (if the board has it) | selects I2C mode |
| others (INT, FSYNC, EDA, ECL) | not connected | |

**Mounting:** fix the module on the belt strap over the sternum, **chip facing outwards** (+z out of the chest, +y towards the shoulder anchor; protocol.yaml → `imu_mounting`). The breathing signal is the slow chest motion: keep the module firmly against the strap.

## Power
- Bench tests without electrodes on a person: USB from the laptop is fine.
- Worn: USB power bank → ESP32 micro-USB port.

## Check
- Serial monitor 115200 baud, once per second, for example:
  `pk/s 10 | BLE streaming mtu 247 | ... | leads on | IMU ok | ecg raw 2050 | |acc| 1.00 g`.
- `leads OFF` → a pad is loose.
- `IMU ERROR` → check SDA/SCL and 3V3.
- `|acc|` ≈ 1.00 g when still.
