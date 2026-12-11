# firmware/v2x_esp32 — Step 7, live V2X

```
laptop (simulator, signs with keys/v2x_priv.pem)
   │ USB serial "TX <hex>"
   ▼
GATEWAY ESP32 (gateway/)  ──ESP-NOW broadcast, channel 1──►  NEARBY CAR ESP32 (car/)
   holds NO key, only relays bytes                          checks with keys/v2x_pub.pem, warns its driver
```

Messages (`common/v2x_link.py`, `shared/protocol.yaml`):
- `TIME_BEACON` 69 B, once per second: signed laptop clock. The nearby car has no clock of its own.
- `HAZARD_WARNING` 91 B: 27 B DENM-like body + 64 B ECDSA P-256 signature.
  - Sent twice per second during HAZARD/DECEL, once per second when stopped.
  - 3 × CANCEL when the emergency is over (reset).

The nearby car rejects (`common/rq_v2x_core.h`, cross-checked against Python by `tests/test_v2x_core_c.py`):
- wrong signature → `BAD_SIG`;
- no signed clock in the last 30 s → `NO_TIME`;
- older or newer than 2 s → `STALE`;
- sequence number not above the last one → `REPLAY`;
- old beacon → `BEACON_OLD` (the newest beacon time is kept in flash, so a reboot cannot be used to replay).

## Flash (two ESP32 plugged in at once: give the COM port)
```powershell
cd firmware\v2x_esp32\gateway
pio run -t upload --upload-port COM8
cd ..\car
pio run -t upload --upload-port COM9
pio device monitor -b 115200 --port COM9
```

## Nearby-car wiring (all optional; the serial monitor always shows everything)
| Part | ESP32 pin |
|---|---|
| OLED 1.3" SH1106 | VCC → 3V3, GND → GND, SDA → GPIO21, SCK → GPIO22 |
| red LED (warning, blinks) | GPIO26 → 220 Ω → LED long leg; short leg → GND |
| green LED (V2X link alive) | GPIO27 → 220 Ω → LED long leg; short leg → GND |
| active buzzer (optional) | I/O → GPIO25, VCC → 3V3, GND → GND |

The gateway needs no wiring: USB to the laptop only.
