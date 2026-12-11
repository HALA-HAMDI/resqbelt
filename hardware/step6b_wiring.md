# Step 6b — in-car HMI on FRDM #2 (OLED, buzzer, voice, wheel speed)

All four parts are optional and independent: the firmware detects what is there, and the car keeps working without them.
**Unplug FRDM #2's USB cable while you wire.** Power for all parts comes from J3 on FRDM #2:
J3 pin 8 = **3.3 V**, J3 pin 10 = **5 V**, J3 pins 12/14 = **GND**.

| Part | Part pin | FRDM #2 pin | Note |
|---|---|---|---|
| OLED 1.3" (4 pins) | VCC | J3 pin 8 (3.3 V) | |
| | GND | GND | |
| | SDA | **J2 pin 18** (P0_16) | |
| | SCL | **J2 pin 20** (P0_17) | |
| Buzzer module | VCC | J3 pin 8 (**3.3 V**, not 5 V) | 5 V would make a low-trigger module beep all the time |
| | GND | GND | |
| | I/O | **J2 pin 12** (D13, P2_12) | |
| MP3 module (TD5580A / DFPlayer) | VCC | J3 pin 10 (5 V) | |
| | GND | GND | both GND pins of the module if it has two |
| | RX | **1 kΩ** → **J1 pin 4** (D1, P2_10) | the resistor is in series |
| | TX | **1 kΩ** → **J1 pin 2** (D0, P2_11) | the module's answers (diagnostics in the log) |
| | SPK1 / SPK2 | speaker (3 W 8 Ω) | **not** to GND |
| LM393 speed sensor | VCC | J3 pin 8 (3.3 V) | |
| | GND | GND | |
| | D0 | **J4 pin 4** (A1, P2_5) | A0 not used |

## microSD card
1. Format it as **FAT32**.
2. Create a folder named **MP3** at the root.
3. Copy `hardware/sd_card/MP3/0001.mp3 … 0007.mp3` into it, keeping the names.
4. Backup for clone modules that cannot play from a folder: **first** copy the same 7 files to the **root** of the card,
   one by one in order 0001 → 0007, **then** create the MP3 folder. The firmware switches to "play by number" by itself
   if the module answers "file not found".

| File | Message | When |
|---|---|---|
| 0001 | "Are you OK? Please press the OK button." | "Are you OK?" question |
| 0002 | "Medical emergency. Hazard lights on. The car is stopping safely." | safe stop starts |
| 0003 | "The car has stopped. Emergency call sent. Help is on the way." | emergency call |
| 0004 | "Thank you. Monitoring continues." | driver answered OK |
| 0005 | "Connection lost. The car is stopping." | FRDM #2 fail-safe |
| 0006 | "System reset. Ready to drive." | service reset |
| 0007 | "ResQBelt ready." | first time sync with the laptop |

## Encoder disc (wheel speed)
The LM393 counts the holes of a slotted disc turning in its U-shaped slot. Use the black discs of the car kit if it
has them (20 holes), or print `hardware/encoder_disc_template.pdf` at 100 %, glue it on black cardboard, cut it out,
and push it onto the rear shaft of a TT motor. The disc must turn freely in the slot without touching it.
Different number of holes → change `HMI_WHEEL_SLOTS` in `rq_hmi.h`.

## Settings (top of `rq_hmi.h`)
- `HMI_BUZZER_ACTIVE_LOW 0` (the team's buzzer beeps when I/O is HIGH): if the buzzer beeps **all the time**, set it to 1.
- `HMI_OLED_COL_OFFSET 2`: if the picture has a 2-pixel stripe of noise on one side, set it to 0.
- `HMI_OLED_FLIP 0`: set it to 1 if the picture is upside down.
- `HMI_MP3_VOLUME 20` (0…30): louder needs more current from USB. Stay ≤ 20 when the board is powered by the laptop.

The screens: `results/oled/all_screens.png` (drawn on the PC with the same C code: `python tools/oled_preview.py`).
