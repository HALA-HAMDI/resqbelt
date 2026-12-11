"""AUTO-GENERATED from shared/protocol.yaml by shared/gen_protocol.py. DO NOT EDIT."""
import struct
from dataclasses import dataclass, astuple
from enum import IntEnum

PROTOCOL_VERSION = 1

class DriverState(IntEnum):
    NORMAL = 0
    CHECKING = 1
    ALERT = 2
    UNRESPONSIVE = 3
    UNKNOWN = 4
    STOPPED = 5

class EventClass(IntEnum):
    NONE = 0
    CARDIAC = 1
    SEIZURE = 2
    ARTEFACT = 3
    SENSOR_FAULT = 4

class MrmPhase(IntEnum):
    NONE = 0
    WARN = 1
    HAZARD = 2
    DECEL = 3
    STOPPED = 4
    ECALL = 5

class MrmReason(IntEnum):
    NONE = 0
    MEDICAL_ALERT = 1
    UNRESPONSIVE = 2
    NO_SIGNS_OF_LIFE = 3
    ECU_LOST = 4
    MANUAL = 5

class DriverResponse(IntEnum):
    OK = 1
    RESET = 2

class HandsOn(IntEnum):
    ON = 0
    OFF = 1
    ERRATIC = 2

class NodeId(IntEnum):
    BELT = 1
    ECU = 2
    SUP = 3
    VGW = 4
    V2X = 5

class IdsReason(IntEnum):
    BAD_MAC = 1
    REPLAY = 2
    LATE = 3
    UNKNOWN_ID = 4
    FLOOD = 5
    BAD_LEN = 6
    SPOOFED_ID = 7

BLE_PERIOD_MS = 100
BLE_LOST_MS = 500
SECOC_MAX_AGE_MS = 100
HEARTBEAT_PERIOD_MS = 200
HEARTBEAT_LOST_MS = 600
DRIVE_CMD_LOST_MS = 500
TIME_SYNC_PERIOD_MS = 1000
ALERT_MS = 4000
HAZARD_MS = 500
DECEL_MS = 5500
ECALL_DELAY_MS = 500
ECU_LOST_MS = 1000
NO_SIGNS_MS = 10000
OK_HOLD_MS = 15000
STOP_TARGET_MS = 10000
SEIZURE_DETECT_TARGET_MS = 3000
SECOC_TRAILER_LEN = 16
SECOC_MAC_LEN = 8
USB_BAUD = 115200

class UsbType(IntEnum):
    CAN_TX = 0
    CAN_RX = 1
    LOG = 2
    HEARTBEAT = 3

@dataclass
class TimeSyncMsg:
    master_time_ms: int = 0
    CAN_ID = 0x040
    SECURED = True
    FMT = '<I'
    SIZE = 4

    def pack(self) -> bytes:
        return struct.pack(self.FMT, *astuple(self))

    @classmethod
    def unpack(cls, data: bytes):
        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))

@dataclass
class StopCmdMsg:
    reason: int = 0
    target_decel_mm_s2: int = 0
    CAN_ID = 0x050
    SECURED = True
    FMT = '<BH'
    SIZE = 3

    def pack(self) -> bytes:
        return struct.pack(self.FMT, *astuple(self))

    @classmethod
    def unpack(cls, data: bytes):
        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))

@dataclass
class MrmPhaseMsg:
    phase: int = 0
    target_speed_kmh_x10: int = 0
    hazard_on: int = 0
    reason: int = 0
    CAN_ID = 0x060
    SECURED = True
    FMT = '<BHBB'
    SIZE = 5

    def pack(self) -> bytes:
        return struct.pack(self.FMT, *astuple(self))

    @classmethod
    def unpack(cls, data: bytes):
        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))

@dataclass
class MedicalStateMsg:
    state: int = 0
    event_class: int = 0
    confidence_pct: int = 0
    hands: int = 0
    sensor_ok: int = 0
    hr_bpm: int = 0
    resp_rpm: int = 0
    CAN_ID = 0x080
    SECURED = True
    FMT = '<BBBBBBB'
    SIZE = 7

    def pack(self) -> bytes:
        return struct.pack(self.FMT, *astuple(self))

    @classmethod
    def unpack(cls, data: bytes):
        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))

@dataclass
class DriverResponseMsg:
    ok_pressed: int = 0
    CAN_ID = 0x0A0
    SECURED = True
    FMT = '<B'
    SIZE = 1

    def pack(self) -> bytes:
        return struct.pack(self.FMT, *astuple(self))

    @classmethod
    def unpack(cls, data: bytes):
        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))

@dataclass
class DriveCmdMsg:
    speed_kmh_x10: int = 0
    steer_pct: int = 0
    CAN_ID = 0x0C0
    SECURED = True
    FMT = '<Hb'
    SIZE = 3

    def pack(self) -> bytes:
        return struct.pack(self.FMT, *astuple(self))

    @classmethod
    def unpack(cls, data: bytes):
        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))

@dataclass
class VehicleStatusMsg:
    speed_kmh_x10: int = 0
    wheel_rpm: int = 0
    lane_ok: int = 0
    hands: int = 0
    CAN_ID = 0x100
    SECURED = True
    FMT = '<HHBB'
    SIZE = 6

    def pack(self) -> bytes:
        return struct.pack(self.FMT, *astuple(self))

    @classmethod
    def unpack(cls, data: bytes):
        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))

@dataclass
class HeartbeatMsg:
    node: int = 0
    uptime_ms: int = 0
    status: int = 0
    CAN_ID = 0x200
    SECURED = True
    FMT = '<BIB'
    SIZE = 6

    def pack(self) -> bytes:
        return struct.pack(self.FMT, *astuple(self))

    @classmethod
    def unpack(cls, data: bytes):
        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))

@dataclass
class IdsAlertMsg:
    reason: int = 0
    bad_can_id: int = 0
    src_node: int = 0
    CAN_ID = 0x300
    SECURED = True
    FMT = '<BHB'
    SIZE = 4

    def pack(self) -> bytes:
        return struct.pack(self.FMT, *astuple(self))

    @classmethod
    def unpack(cls, data: bytes):
        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))

@dataclass
class DiagMsg:
    code: int = 0
    value: int = 0
    CAN_ID = 0x7F0
    SECURED = False
    FMT = '<BI'
    SIZE = 5

    def pack(self) -> bytes:
        return struct.pack(self.FMT, *astuple(self))

    @classmethod
    def unpack(cls, data: bytes):
        return cls(*struct.unpack(cls.FMT, data[:cls.SIZE]))

CAN_MESSAGES = {
    0x040: TimeSyncMsg,
    0x050: StopCmdMsg,
    0x060: MrmPhaseMsg,
    0x080: MedicalStateMsg,
    0x0A0: DriverResponseMsg,
    0x0C0: DriveCmdMsg,
    0x100: VehicleStatusMsg,
    0x200: HeartbeatMsg,
    0x300: IdsAlertMsg,
    0x7F0: DiagMsg,
}


def message_class(can_id: int):
    """Return the dataclass for a CAN id (heartbeats use 0x200 + node)."""
    if 0x200 <= can_id < 0x210:
        return HeartbeatMsg
    return CAN_MESSAGES.get(can_id)

BLE_SERVICE_UUID = '6e400001-b5a3-f393-e0a9-e50e24dcca9e'
BLE_NOTIFY_UUID = '6e400003-b5a3-f393-e0a9-e50e24dcca9e'
BLE_HEADER_FMT = '<BBII'
BLE_ECG_PER_PACKET = 25
BLE_IMU_PER_PACKET = 10
BLE_ECG_RATE_HZ = 250
BLE_IMU_RATE_HZ = 100
BLE_BODY_FMT = '<25h60hB'
IMU_ACCEL_LSB_PER_G = 8192
IMU_GYRO_LSB_PER_DPS = 65.5

class BleFlag(IntEnum):
    LEADS_OFF = 1
    LOW_BATTERY = 2
    IMU_ERROR = 4

HAZARD_FMT = '<BIIIBiiHHB'
HAZARD_FIELDS = ['msg_type', 'station_id', 'seq', 'timestamp_ms', 'event_type', 'lat_e7', 'lon_e7', 'heading_deg_x10', 'speed_kmh_x10', 'ttl_s']
HAZARD_SIG_LEN = 64

class HazardEvent(IntEnum):
    MEDICAL_STOP = 1
    STOPPED_VEHICLE = 2
    CANCEL = 3

ECALL_TOPIC = 'resqbelt/ecall'
ECALL_ACK_TOPIC = 'resqbelt/ecall/ack'
ECALL_FIELDS = ['vehicle_id', 'timestamp_ms', 'lat', 'lon', 'heading_deg', 'speed_kmh', 'driver_state', 'event_class', 'hr_bpm', 'resp_rpm', 'mrm_phase', 'occupants']
ECALL_RETRY_MS = 2000
