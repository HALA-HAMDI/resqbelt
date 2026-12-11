/* AUTO-GENERATED from shared/protocol.yaml by shared/gen_protocol.py. DO NOT EDIT. */
#ifndef RESQBELT_PROTOCOL_H
#define RESQBELT_PROTOCOL_H
#include <stdint.h>

#define RQ_PROTOCOL_VERSION 1

typedef enum {
    RQ_DRIVERSTATE_NORMAL = 0,
    RQ_DRIVERSTATE_CHECKING = 1,
    RQ_DRIVERSTATE_ALERT = 2,
    RQ_DRIVERSTATE_UNRESPONSIVE = 3,
    RQ_DRIVERSTATE_UNKNOWN = 4,
    RQ_DRIVERSTATE_STOPPED = 5,
} rq_driverstate_t;

typedef enum {
    RQ_EVENTCLASS_NONE = 0,
    RQ_EVENTCLASS_CARDIAC = 1,
    RQ_EVENTCLASS_SEIZURE = 2,
    RQ_EVENTCLASS_ARTEFACT = 3,
    RQ_EVENTCLASS_SENSOR_FAULT = 4,
} rq_eventclass_t;

typedef enum {
    RQ_MRMPHASE_NONE = 0,
    RQ_MRMPHASE_WARN = 1,
    RQ_MRMPHASE_HAZARD = 2,
    RQ_MRMPHASE_DECEL = 3,
    RQ_MRMPHASE_STOPPED = 4,
    RQ_MRMPHASE_ECALL = 5,
} rq_mrmphase_t;

typedef enum {
    RQ_MRMREASON_NONE = 0,
    RQ_MRMREASON_MEDICAL_ALERT = 1,
    RQ_MRMREASON_UNRESPONSIVE = 2,
    RQ_MRMREASON_NO_SIGNS_OF_LIFE = 3,
    RQ_MRMREASON_ECU_LOST = 4,
    RQ_MRMREASON_MANUAL = 5,
} rq_mrmreason_t;

typedef enum {
    RQ_DRIVERRESPONSE_OK = 1,
    RQ_DRIVERRESPONSE_RESET = 2,
} rq_driverresponse_t;

typedef enum {
    RQ_HANDSON_ON = 0,
    RQ_HANDSON_OFF = 1,
    RQ_HANDSON_ERRATIC = 2,
} rq_handson_t;

typedef enum {
    RQ_NODEID_BELT = 1,
    RQ_NODEID_ECU = 2,
    RQ_NODEID_SUP = 3,
    RQ_NODEID_VGW = 4,
    RQ_NODEID_V2X = 5,
} rq_nodeid_t;

typedef enum {
    RQ_IDSREASON_BAD_MAC = 1,
    RQ_IDSREASON_REPLAY = 2,
    RQ_IDSREASON_LATE = 3,
    RQ_IDSREASON_UNKNOWN_ID = 4,
    RQ_IDSREASON_FLOOD = 5,
    RQ_IDSREASON_BAD_LEN = 6,
    RQ_IDSREASON_SPOOFED_ID = 7,
} rq_idsreason_t;

#define RQ_BLE_PERIOD_MS 100u
#define RQ_BLE_LOST_MS 500u
#define RQ_SECOC_MAX_AGE_MS 100u
#define RQ_HEARTBEAT_PERIOD_MS 200u
#define RQ_HEARTBEAT_LOST_MS 600u
#define RQ_DRIVE_CMD_LOST_MS 500u
#define RQ_TIME_SYNC_PERIOD_MS 1000u
#define RQ_ALERT_MS 4000u
#define RQ_HAZARD_MS 500u
#define RQ_DECEL_MS 5500u
#define RQ_ECALL_DELAY_MS 500u
#define RQ_ECU_LOST_MS 1000u
#define RQ_NO_SIGNS_MS 10000u
#define RQ_OK_HOLD_MS 15000u
#define RQ_STOP_TARGET_MS 10000u
#define RQ_SEIZURE_DETECT_TARGET_MS 3000u

#define RQ_SECOC_TRAILER_LEN 16u
#define RQ_SECOC_MAC_LEN 8u
#define RQ_USB_BAUD 115200u
#define RQ_USB_CAN_TX 0u
#define RQ_USB_CAN_RX 1u
#define RQ_USB_LOG 2u
#define RQ_USB_HEARTBEAT 3u

#define RQ_CAN_ID_TIME_SYNC 0x040u
#define RQ_CAN_LEN_TIME_SYNC 4u  /* payload bytes, without SecOC trailer */
#define RQ_CAN_SECURED_TIME_SYNC 1u
typedef struct __attribute__((packed)) {
    uint32_t master_time_ms;
} rq_time_sync_t;

#define RQ_CAN_ID_STOP_CMD 0x050u
#define RQ_CAN_LEN_STOP_CMD 3u  /* payload bytes, without SecOC trailer */
#define RQ_CAN_SECURED_STOP_CMD 1u
typedef struct __attribute__((packed)) {
    uint8_t reason;
    uint16_t target_decel_mm_s2;
} rq_stop_cmd_t;

#define RQ_CAN_ID_MRM_PHASE 0x060u
#define RQ_CAN_LEN_MRM_PHASE 5u  /* payload bytes, without SecOC trailer */
#define RQ_CAN_SECURED_MRM_PHASE 1u
typedef struct __attribute__((packed)) {
    uint8_t phase;
    uint16_t target_speed_kmh_x10;
    uint8_t hazard_on;
    uint8_t reason;
} rq_mrm_phase_t;

#define RQ_CAN_ID_MEDICAL_STATE 0x080u
#define RQ_CAN_LEN_MEDICAL_STATE 7u  /* payload bytes, without SecOC trailer */
#define RQ_CAN_SECURED_MEDICAL_STATE 1u
typedef struct __attribute__((packed)) {
    uint8_t state;
    uint8_t event_class;
    uint8_t confidence_pct;
    uint8_t hands;
    uint8_t sensor_ok;
    uint8_t hr_bpm;
    uint8_t resp_rpm;
} rq_medical_state_t;

#define RQ_CAN_ID_DRIVER_RESPONSE 0x0A0u
#define RQ_CAN_LEN_DRIVER_RESPONSE 1u  /* payload bytes, without SecOC trailer */
#define RQ_CAN_SECURED_DRIVER_RESPONSE 1u
typedef struct __attribute__((packed)) {
    uint8_t ok_pressed;
} rq_driver_response_t;

#define RQ_CAN_ID_DRIVE_CMD 0x0C0u
#define RQ_CAN_LEN_DRIVE_CMD 3u  /* payload bytes, without SecOC trailer */
#define RQ_CAN_SECURED_DRIVE_CMD 1u
typedef struct __attribute__((packed)) {
    uint16_t speed_kmh_x10;
    int8_t steer_pct;
} rq_drive_cmd_t;

#define RQ_CAN_ID_VEHICLE_STATUS 0x100u
#define RQ_CAN_LEN_VEHICLE_STATUS 6u  /* payload bytes, without SecOC trailer */
#define RQ_CAN_SECURED_VEHICLE_STATUS 1u
typedef struct __attribute__((packed)) {
    uint16_t speed_kmh_x10;
    uint16_t wheel_rpm;
    uint8_t lane_ok;
    uint8_t hands;
} rq_vehicle_status_t;

#define RQ_CAN_ID_HEARTBEAT 0x200u
#define RQ_CAN_LEN_HEARTBEAT 6u  /* payload bytes, without SecOC trailer */
#define RQ_CAN_SECURED_HEARTBEAT 1u
typedef struct __attribute__((packed)) {
    uint8_t node;
    uint32_t uptime_ms;
    uint8_t status;
} rq_heartbeat_t;

#define RQ_CAN_ID_IDS_ALERT 0x300u
#define RQ_CAN_LEN_IDS_ALERT 4u  /* payload bytes, without SecOC trailer */
#define RQ_CAN_SECURED_IDS_ALERT 1u
typedef struct __attribute__((packed)) {
    uint8_t reason;
    uint16_t bad_can_id;
    uint8_t src_node;
} rq_ids_alert_t;

#define RQ_CAN_ID_DIAG 0x7F0u
#define RQ_CAN_LEN_DIAG 5u  /* payload bytes, without SecOC trailer */
#define RQ_CAN_SECURED_DIAG 0u
typedef struct __attribute__((packed)) {
    uint8_t code;
    uint32_t value;
} rq_diag_t;

/* On-bus length of a message (payload + SecOC trailer if secured); 0 = unknown id. */
static inline uint8_t rq_msg_len(uint16_t id) {
    switch (id) {
    case RQ_CAN_ID_TIME_SYNC: return (uint8_t)(RQ_CAN_LEN_TIME_SYNC + RQ_SECOC_TRAILER_LEN);
    case RQ_CAN_ID_STOP_CMD: return (uint8_t)(RQ_CAN_LEN_STOP_CMD + RQ_SECOC_TRAILER_LEN);
    case RQ_CAN_ID_MRM_PHASE: return (uint8_t)(RQ_CAN_LEN_MRM_PHASE + RQ_SECOC_TRAILER_LEN);
    case RQ_CAN_ID_MEDICAL_STATE: return (uint8_t)(RQ_CAN_LEN_MEDICAL_STATE + RQ_SECOC_TRAILER_LEN);
    case RQ_CAN_ID_DRIVER_RESPONSE: return (uint8_t)(RQ_CAN_LEN_DRIVER_RESPONSE + RQ_SECOC_TRAILER_LEN);
    case RQ_CAN_ID_DRIVE_CMD: return (uint8_t)(RQ_CAN_LEN_DRIVE_CMD + RQ_SECOC_TRAILER_LEN);
    case RQ_CAN_ID_VEHICLE_STATUS: return (uint8_t)(RQ_CAN_LEN_VEHICLE_STATUS + RQ_SECOC_TRAILER_LEN);
    case RQ_CAN_ID_IDS_ALERT: return (uint8_t)(RQ_CAN_LEN_IDS_ALERT + RQ_SECOC_TRAILER_LEN);
    case RQ_CAN_ID_DIAG: return (uint8_t)(RQ_CAN_LEN_DIAG);
    default:
        if (id >= RQ_CAN_ID_HEARTBEAT && id < RQ_CAN_ID_HEARTBEAT + 16u) return (uint8_t)(RQ_CAN_LEN_HEARTBEAT + RQ_SECOC_TRAILER_LEN);
        return 0;
    }
}

#define RQ_IMU_ACCEL_LSB_PER_G 8192
#define RQ_IMU_GYRO_LSB_PER_DPS 65.5f
#define RQ_BLE_ECG_PER_PACKET 25u
#define RQ_BLE_IMU_PER_PACKET 10u
#define RQ_BLE_SERVICE_UUID "6e400001-b5a3-f393-e0a9-e50e24dcca9e"
#define RQ_BLE_NOTIFY_UUID "6e400003-b5a3-f393-e0a9-e50e24dcca9e"
#define RQ_BLE_FLAG_LEADS_OFF (1u << 0)
#define RQ_BLE_FLAG_LOW_BATTERY (1u << 1)
#define RQ_BLE_FLAG_IMU_ERROR (1u << 2)
typedef struct __attribute__((packed)) { uint8_t ver; uint8_t node_id; uint32_t seq; uint32_t t_ms; } rq_ble_header_t;
typedef struct __attribute__((packed)) {
    int16_t ecg[25];
    int16_t imu[10][6];
    uint8_t flags;
} rq_ble_body_t;

typedef struct __attribute__((packed)) {
    uint8_t msg_type;
    uint32_t station_id;
    uint32_t seq;
    uint32_t timestamp_ms;
    uint8_t event_type;
    int32_t lat_e7;
    int32_t lon_e7;
    uint16_t heading_deg_x10;
    uint16_t speed_kmh_x10;
    uint8_t ttl_s;
    uint8_t sig[64];
} rq_hazard_warning_t;
#define RQ_HAZARD_MEDICAL_STOP 1u
#define RQ_HAZARD_STOPPED_VEHICLE 2u
#define RQ_HAZARD_CANCEL 3u

#endif /* RESQBELT_PROTOCOL_H */
