import sys, time
sys.path.insert(0, ".")
from cryptography.hazmat.primitives.asymmetric import ec
from common.v2x_msgs import sign_hazard, verify_hazard, HZ

priv = ec.generate_private_key(ec.SECP256R1()); pub = priv.public_key()
now = int(time.time() * 1000) & 0xFFFFFFFF   # timestamp field is 32 bits: low bits of unix ms

def msg(seq, ts):
    return sign_hazard(priv, station_id=7, seq=seq, timestamp_ms=ts, event_type=1,
                       lat_e7=360000000, lon_e7=100000000, heading_deg_x10=900,
                       speed_kmh_x10=400, ttl_s=10)

seen = {}
m = msg(1, now)
print("size:", len(m), "bytes (expected", HZ.size + 64, ")")
print("valid accepted   :", verify_hazard(pub, m, now, last_seq=seen) is not None)
print("replay rejected  :", verify_hazard(pub, m, now, last_seq=seen) is None)
bad = bytearray(msg(2, now)); bad[5] ^= 1
print("forged rejected  :", verify_hazard(pub, bytes(bad), now, last_seq=seen) is None)
print("old rejected     :", verify_hazard(pub, msg(3, now - 5000), now, last_seq=seen) is None)
