#!/usr/bin/env python3
"""Generate the C header (firmware) and the Python module (laptop) from shared/protocol.yaml.

Usage:  python shared/gen_protocol.py          # writes both files
        python shared/gen_protocol.py --check  # fails if generated files are out of date (for CI/tests)
"""
import pathlib, struct, sys
import yaml

ROOT = pathlib.Path(__file__).resolve().parent.parent
SRC = ROOT / "shared" / "protocol.yaml"
OUT_H = ROOT / "shared" / "generated" / "protocol.h"
OUT_PY = ROOT / "common" / "protocol.py"

CTYPE = {"B": "uint8_t", "b": "int8_t", "H": "uint16_t", "h": "int16_t", "I": "uint32_t", "i": "int32_t", "f": "float"}


def snake_to_camel(s):
    return "".join(p.capitalize() for p in s.lower().split("_"))


def gen_c(p):
    L = ["/* AUTO-GENERATED from shared/protocol.yaml by shared/gen_protocol.py. DO NOT EDIT. */",
         "#ifndef RESQBELT_PROTOCOL_H", "#define RESQBELT_PROTOCOL_H", "#include <stdint.h>", "",
         f"#define RQ_PROTOCOL_VERSION {p['version']}", ""]
    for en, vals in p["enums"].items():
        L.append(f"typedef enum {{")
        for k, v in vals.items():
            L.append(f"    RQ_{en.upper()}_{k} = {v},")
        L.append(f"}} rq_{en.lower()}_t;"); L.append("")
    for k, v in p["timing"].items():
        L.append(f"#define RQ_{k} {v}u")
    L.append("")
    L.append(f"#define RQ_SECOC_TRAILER_LEN {p['secoc']['trailer_len']}u")
    L.append(f"#define RQ_SECOC_MAC_LEN {p['secoc']['mac_len']}u")
    L.append(f"#define RQ_USB_BAUD {p['usb']['baud']}u")
    for k, v in p["usb"]["types"].items():
        L.append(f"#define RQ_USB_{k} {v}u")
    L.append("")
    for name, m in p["can"].items():
        size = struct.calcsize("<" + "".join(t for _, t in m["fields"]))
        L.append(f"#define RQ_CAN_ID_{name} 0x{m['id']:03X}u")
        L.append(f"#define RQ_CAN_LEN_{name} {size}u  /* payload bytes, without SecOC trailer */")
        L.append(f"#define RQ_CAN_SECURED_{name} {1 if m['secured'] else 0}u")
        L.append("typedef struct __attribute__((packed)) {")
        for f, t in m["fields"]:
            L.append(f"    {CTYPE[t]} {f};")
        L.append(f"}} rq_{name.lower()}_t;"); L.append("")
    L.append("/* On-bus length of a message (payload + SecOC trailer if secured); 0 = unknown id. */")
    L.append("static inline uint8_t rq_msg_len(uint16_t id) {")
    L.append("    switch (id) {")
    for name, m in p["can"].items():
        if name == "HEARTBEAT":
            continue
        L.append(f"    case RQ_CAN_ID_{name}: return (uint8_t)(RQ_CAN_LEN_{name}{' + RQ_SECOC_TRAILER_LEN' if m['secured'] else ''});")
    L.append("    default:")
    L.append("        if (id >= RQ_CAN_ID_HEARTBEAT && id < RQ_CAN_ID_HEARTBEAT + 16u) return (uint8_t)(RQ_CAN_LEN_HEARTBEAT + RQ_SECOC_TRAILER_LEN);")
    L.append("        return 0;")
    L += ["    }", "}", ""]
    b = p["ble"]
    L += [f"#define RQ_IMU_ACCEL_LSB_PER_G {b['imu_accel_lsb_per_g']}", f"#define RQ_IMU_GYRO_LSB_PER_DPS {b['imu_gyro_lsb_per_dps']}f",
          f"#define RQ_BLE_ECG_PER_PACKET {b['ecg_per_packet']}u", f"#define RQ_BLE_IMU_PER_PACKET {b['imu_per_packet']}u",
          f"#define RQ_BLE_SERVICE_UUID \"{b['service_uuid']}\"", f"#define RQ_BLE_NOTIFY_UUID \"{b['notify_uuid']}\""]
    for k, v in b["flags"].items():
        L.append(f"#define RQ_BLE_FLAG_{k} (1u << {v})")
    L += ["typedef struct __attribute__((packed)) { uint8_t ver; uint8_t node_id; uint32_t seq; uint32_t t_ms; } rq_ble_header_t;",
          "typedef struct __attribute__((packed)) {",
          f"    int16_t ecg[{b['ecg_per_packet']}];", f"    int16_t imu[{b['imu_per_packet']}][6];", "    uint8_t flags;",
          "} rq_ble_body_t;", ""]
    hw = p["v2x"]["HAZARD_WARNING"]
    L.append("typedef struct __attribute__((packed)) {")
    for f, t in hw["fields"]:
        L.append(f"    {CTYPE[t]} {f};")
    L.append(f"    uint8_t sig[{hw['sig_len']}];")
    L.append("} rq_hazard_warning_t;")
    for k, v in hw["event_types"].items():
        L.append(f"#define RQ_HAZARD_{k} {v}u")
    L += ["", "#endif /* RESQBELT_PROTOCOL_H */", ""]
    return "\n".join(L)


def gen_py(p):
    L = ['"""AUTO-GENERATED from shared/protocol.yaml by shared/gen_protocol.py. DO NOT EDIT."""',
         "import struct", "from dataclasses import dataclass, astuple", "from enum import IntEnum", "",
         f"PROTOCOL_VERSION = {p['version']}", ""]
    for en, vals in p["enums"].items():
        L.append(f"class {en}(IntEnum):")
        for k, v in vals.items():
            L.append(f"    {k} = {v}")
        L.append("")
    for k, v in p["timing"].items():
        L.append(f"{k} = {v}")
    L += [f"SECOC_TRAILER_LEN = {p['secoc']['trailer_len']}", f"SECOC_MAC_LEN = {p['secoc']['mac_len']}",
          f"USB_BAUD = {p['usb']['baud']}", ""]
    L.append("class UsbType(IntEnum):")
    for k, v in p["usb"]["types"].items():
        L.append(f"    {k} = {v}")
    L.append("")
    for name, m in p["can"].items():
        cls = snake_to_camel(name) + "Msg"; fmt = "<" + "".join(t for _, t in m["fields"])
        L += ["@dataclass", f"class {cls}:"]
        for f, t in m["fields"]:
            L.append(f"    {f}: {'float' if t == 'f' else 'int'} = 0")
        L += [f"    CAN_ID = 0x{m['id']:03X}", f"    SECURED = {m['secured']}", f"    FMT = '{fmt}'", f"    SIZE = {struct.calcsize(fmt)}", "",
              "    def pack(self) -> bytes:", "        return struct.pack(self.FMT, *astuple(self))", "",
              "    @classmethod", "    def unpack(cls, data: bytes):", "        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))", ""]
    L.append("CAN_MESSAGES = {")
    for name, m in p["can"].items():
        L.append(f"    0x{m['id']:03X}: {snake_to_camel(name)}Msg,")
    L += ["}", "", "", "def message_class(can_id: int):",
          '    """Return the dataclass for a CAN id (heartbeats use 0x200 + node)."""',
          "    if 0x200 <= can_id < 0x210:", "        return HeartbeatMsg", "    return CAN_MESSAGES.get(can_id)", ""]
    b = p["ble"]
    L += [f"BLE_SERVICE_UUID = '{b['service_uuid']}'", f"BLE_NOTIFY_UUID = '{b['notify_uuid']}'",
          f"BLE_HEADER_FMT = '{b['header_fmt']}'", f"BLE_ECG_PER_PACKET = {b['ecg_per_packet']}",
          f"BLE_IMU_PER_PACKET = {b['imu_per_packet']}", f"BLE_ECG_RATE_HZ = {b['ecg_rate_hz']}", f"BLE_IMU_RATE_HZ = {b['imu_rate_hz']}",
          f"BLE_BODY_FMT = '<{b['ecg_per_packet']}h{b['imu_per_packet'] * 6}hB'",
          f"IMU_ACCEL_LSB_PER_G = {b['imu_accel_lsb_per_g']}", f"IMU_GYRO_LSB_PER_DPS = {b['imu_gyro_lsb_per_dps']}", ""]
    L.append("class BleFlag(IntEnum):")
    for k, v in b["flags"].items():
        L.append(f"    {k} = {1 << v}")
    L.append("")
    hw = p["v2x"]["HAZARD_WARNING"]
    L += [f"HAZARD_FMT = '<{''.join(t for _, t in hw['fields'])}'", f"HAZARD_FIELDS = {[f for f, _ in hw['fields']]}",
          f"HAZARD_SIG_LEN = {hw['sig_len']}", "", "class HazardEvent(IntEnum):"]
    for k, v in hw["event_types"].items():
        L.append(f"    {k} = {v}")
    ec = p["v2x"]["ECALL"]
    L += ["", f"ECALL_TOPIC = '{ec['topic']}'", f"ECALL_ACK_TOPIC = '{ec['ack_topic']}'",
          f"ECALL_FIELDS = {ec['json_fields']}", f"ECALL_RETRY_MS = {ec['retry_ms']}", ""]
    return "\n".join(L)


def main():
    p = yaml.safe_load(SRC.read_text())
    outs = {OUT_H: gen_c(p), OUT_PY: gen_py(p)}
    if "--check" in sys.argv:
        stale = [str(k) for k, v in outs.items() if not k.exists() or k.read_text() != v]
        if stale:
            sys.exit("Out of date, run python shared/gen_protocol.py: " + ", ".join(stale))
        print("generated files up to date"); return
    for path, txt in outs.items():
        path.parent.mkdir(parents=True, exist_ok=True); path.write_text(txt)
        print("wrote", path.relative_to(ROOT))


if __name__ == "__main__":
    main()
