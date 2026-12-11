# Firmware — FRDM #1 (safety supervisor) and FRDM #2 (vehicle controller + gateway)

```
firmware/
  common/   portable C, unit-tested on the PC: AES-128-CMAC, SecOC, serial framing (COBS + CRC16), CAN-FD DLC helpers
  mcx/      MCXA156-specific: 1 ms clock + synced time, GPIO, software PWM, UART RX ring, FlexCAN CAN-FD, node logic
  frdm1_supervisor/source/main_sup.c
  frdm2_vehicle_gw/source/main_vgw.c
  test_stubs/  SDK stand-in headers, ONLY for `make check` on a PC
```

## 0. Checks on the PC (no board needed)

```bash
make -C firmware test     # RFC 4493 CMAC vectors, SecOC attacks, serial framing
make -C firmware check    # both firmwares compile (against stand-in SDK headers)
python -m pytest -q       # includes: C output == Python output, byte for byte
```

## 1. Keys

`python tools/make_keys.py` once. It writes `keys/rq_keys.h`. **Both boards and the laptop must use the same keys**:
rebuild both firmwares after regenerating keys.

## 2. Create the two projects (MCUXpresso IDE; VS Code + MCUXpresso extension works the same way)

1. Install the **MCUXpresso SDK for FRDM-MCXA156** (IDE: *Download and Install SDKs* → search `FRDM-MCXA156`).
2. *Import SDK example(s)* → `frdmmcxa156` → `driver_examples/flexcan/canfd_interrupt_transfer`.
   Do it **twice**, naming the projects `frdm1_supervisor` and `frdm2_vehicle_gw`.
3. In each project:
   - delete the example's main C file (`canfd_interrupt_transfer.c` / `flexcan_interrupt_transfer.c`). **Keep** `app.h`,
     `hardware_init.c`, `pin_mux.*`, `clock_config.*`, `board.*`: they set up the clocks, the CAN pins (P1_12/P1_13)
     and the debug UART;
   - add the main file: `frdm1_supervisor/source/main_sup.c` or `frdm2_vehicle_gw/source/main_vgw.c`;
   - add the source files `firmware/common/rq_aes_cmac.c rq_secoc.c rq_link.c rq_supervisor.c` and `firmware/mcx/rq_mcx.c rq_node.c`
     (*right-click → Import → File System*, or *New → Folder → Advanced → Link to alternate location*: linked folders
     keep one copy of the code for both boards);
   - include paths (*Properties → C/C++ Build → Settings → MCU C Compiler → Includes*):
     `firmware/common`, `firmware/mcx`, `shared/generated`, `keys`.
4. Build. If the compiler says `fsl_reset.h` or `fsl_lpuart.h` is missing: *right-click project → SDK Management →
   Manage SDK Components* → tick **reset** / **lpuart** drivers.
   **Older SDKs (no `app.h`)**: copy the `#define EXAMPLE_CAN_CLK_FREQ ...` line and the init calls
   (`BOARD_InitPins(); BOARD_InitBootClocks(); BOARD_InitDebugConsole();` + the CAN clock lines) from the deleted example
   into a new `app.h` with `void BOARD_InitHardware(void);` and put those calls in a `BOARD_InitHardware()` function.
5. Flash each board (blue *Debug* button, or GUI Flash Tool).

## 3. Which serial port is which

Each board shows up as an **MCU-Link VCom Port** (Windows: Device Manager → Ports; Linux: `/dev/ttyACM*`).
Unplug one board to see which port disappears.
- **FRDM #1** port: open a terminal (115200 8N1, e.g. PuTTY / `python -m serial.tools.miniterm`) → human-readable log.
- **FRDM #2** port: used by `tools/bench.py` (binary frames). Do not open a terminal on it at the same time.

## 4. On-board RGB LED

| Colour | FRDM #1 (supervisor) | FRDM #2 (gateway) |
|---|---|---|
| blue blinking | waiting for the laptop's time sync | waiting for the laptop's time sync |
| green | OK, no MRM | OK |
| red | MRM running; blinking = attack just rejected | hazards (MRM, fail-safe, supervisor lost) |

## 5. Bring-up test (Step 1)

See `hardware/step1_wiring.md` for the wiring, then:

```bash
python tools/bench.py --port COM5        # FRDM #2 port
```

| Do | Expected |
|---|---|
| start bench.py | both LEDs go from blue blinking to green; status line `SUP:OK VGW:OK` |
| `speed 40` | wheels turn; `car 40.0 km/h` |
| `alert` | FRDM #1 log `MRM NONE -> WARN`; after 4 s hazards blink, wheels slow down to 0 in ~5.5 s, red parking LED on, `signed STOP_CMD`, `ECALL` |
| `normal`, then press **SW2** on FRDM #1 twice | back to NONE / same sequence started by hand |
| `alert` then `ok` within 4 s | sequence cancelled (`driver pressed OK`) |
| `unknown` (sensor fault) for 30 s | **nothing**: UNKNOWN alone never stops the car |
| `unknown` + `nohands` | after 10 s: `WARN [NO_SIGNS_OF_LIFE]`; `ok` cancels and restarts the 10 s |
| `unresp` | `NONE -> HAZARD [UNRESPONSIVE]` (no question) |
| after a full stop (`ECALL`) | stays stopped even if `normal` / `ok`; `reset` (or SW2) releases it |
| `speed 40`, then pull out the CAN-H wire | FRDM #2: `FAILSAFE: supervisor lost` → hazards + car stops by itself |
| `speed 40`, then close bench.py (Ctrl+C) | car stops within 0.5 s (no drive command) |

No hardware yet? `python tools/virtual_frdm.py` in one terminal and
`python tools/bench.py --port socket://localhost:5555` in another: same protocol, same timings, simulated boards.

## 6. Cybersecurity attacks (Step 3)

Reflash **both** FRDM boards with this version (new IDS: `SPOOFED_ID`, `FLOOD`, rate-limited log). Then:

```bash
python tools/attack_suite.py --port COM5 --label hardware      # automatic: 13 attacks, ~90 s, report in results/attacks/
```

Live demo: in `bench.py` type `speed 40`, then `attack stop`, `attack drive`, `attack flood`, ... (`attack` alone lists them,
`ids` shows the counters). Expected every time: the car does not react, FRDM #1 prints `IDS: rejected ...` and sends an
IDS_ALERT, FRDM #2's stats line counts the rejected frames. Replays need a real frame first (e.g. `alert`, wait for the stop,
`reset`, then `attack replay-stop`). See `security/README.md` for the threat model.
