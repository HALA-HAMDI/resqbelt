# Step 1 wiring — CAN-FD bus, motors, lights

All grounds are common: 4×AA (−), TB6612FNG GND, FRDM #2 GND, FRDM #1 GND (through the CAN cable).

## CAN-FD bus (header J22 on each FRDM-MCXA156)

| J22 pin | Signal | Connect |
|---|---|---|
| 1 | 5 V | **not connected** |
| 2 | CAN_H | CAN_H of the other board |
| 3 | GND | GND of the other board |
| 4 | CAN_L | CAN_L of the other board |

- Twist CAN_H and CAN_L together (about 1 twist per 2–3 cm).
- Put the **ECG / BELT / CAN-H fault switches** in series later: the CAN-H switch goes in the CAN_H wire.
- **Termination**: with both boards unplugged, measure the resistance between CAN_H and CAN_L at one end.
  - ≈ 60 Ω → OK (both boards already terminate);
  - ≈ 120 Ω → add **one** 120 Ω resistor between CAN_H and CAN_L at the other end;
  - very high / open → add a 120 Ω resistor at **each** end.

## TB6612FNG + 2WD car (FRDM #2, Arduino header)

| TB6612FNG | FRDM #2 | Notes |
|---|---|---|
| VM | 4×AA (+) through the power switch | 6 V for the motors only |
| VCC | 3V3 (J3 pin 4) | logic supply |
| GND (all) | GND + 4×AA (−) | common ground |
| STBY | D9 (P3_17) | high = driver on |
| AIN1 / AIN2 | D2 (P3_1) / D4 (P3_31) | left motor direction |
| PWMA | D5 (P3_14) | left motor speed |
| BIN1 / BIN2 | D7 (P1_14) / D8 (P1_15) | right motor direction |
| PWMB | D6 (P3_16) | right motor speed |
| AO1 / AO2 | left motor | if it turns backwards, swap its 2 wires |
| BO1 / BO2 | right motor | same |

D3 (P3_12) and D10 (P3_13) are **not used**: they drive the on-board RGB LED.

## Lights (FRDM #2)

- **Hazard LEDs (4 amber/yellow)**: D11 (P3_15) → 1 kΩ → base of 2N2222. Emitter → GND.
  Each LED: 5 V (J3 pin 10) → 220 Ω → LED (+ long leg) → LED (−) → collector of the 2N2222.
- **Parking LED (red)**: D12 (P2_16) → 220 Ω → LED → GND.

## Power

- Both FRDM boards: USB from the laptop (MCU-Link port, J21).
- Motors: 4×AA + switch, never from the FRDM 5 V.
- Belt node (later): power bank only, never connected to the laptop while worn.
