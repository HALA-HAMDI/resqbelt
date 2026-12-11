# V2X subset of protocol.yaml (version 1)
HAZARD_FMT = '<BIIIBiiHHB'
HAZARD_FIELDS = ["msg_type", "station_id", "seq", "timestamp_ms", "event_type",
                 "lat_e7", "lon_e7", "heading_deg_x10", "speed_kmh_x10", "ttl_s"]
HAZARD_SIG_LEN = 64
ECALL_FIELDS = ["vehicle_id", "timestamp_ms", "lat", "lon", "heading_deg",
                "speed_kmh", "driver_state", "event_class", "hr_bpm",
                "resp_rpm", "mrm_phase", "occupants"]
