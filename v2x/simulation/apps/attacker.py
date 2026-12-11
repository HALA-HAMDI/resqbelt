#!/usr/bin/env python3
"""Attacker station. Records the ego's genuine HAZARD_WARNINGs (port 5000), then after t0:
  flood  : t0+flood_start .. +flood_s, forged frames claiming the ego's id (bad signature) at --flood-pps
  mix    : from t0+mix_start, 10 frames/s, --per-kind frames of each kind, round robin:
           forged_key999 (ego id, attacker key), unknown_id999 (own id 999), nokey (random signature),
           tamper_cancel (genuine frame, event -> CANCEL), tamper_pos (genuine frame, latitude changed),
           stale_replay (genuine frame >= 3 s old), seq_replay (genuine frame < 1.2 s old, exact bytes),
           malformed_short (50 B), malformed_long (120 B)
Every sent frame is logged in atk_tx.csv (tx_ms, kind, hash) so receivers' logs can be matched."""
import argparse, hashlib, json, os, random, select, socket, struct, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cryptography.hazmat.primitives import serialization
from common.v2x_msgs import sign_hazard, HZ

p = argparse.ArgumentParser()
p.add_argument("--ip", required=True)
p.add_argument("--ego-ip", default="10.0.0.1")
p.add_argument("--bcast", default="10.0.0.255")
p.add_argument("--run-dir", required=True)
p.add_argument("--keys", required=True)
p.add_argument("--mix", type=int, default=1)
p.add_argument("--per-kind", type=int, default=15)
p.add_argument("--mix-start", type=float, default=7.0)
p.add_argument("--flood-pps", type=float, default=0)
p.add_argument("--flood-start", type=float, default=0.5)
p.add_argument("--flood-s", type=float, default=5.0)
a = p.parse_args()
KINDS = ["forged_key999", "unknown_id999", "nokey", "tamper_cancel", "tamper_pos",
         "stale_replay", "seq_replay", "malformed_short", "malformed_long"]
with open(f"{a.keys}/priv_999.pem", "rb") as f:
    K = serialization.load_pem_private_key(f.read(), None)

captured, used, lock = [], set(), threading.Lock()       # (rx_time, bytes) of genuine ego frames


def recorder():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", 5000))
    while True:
        data, src = s.recvfrom(2048)
        if src[0] == a.ego_ip and len(data) == HZ.size + 64:
            with lock:
                captured.append((time.time(), data))


def now_ts():
    return int(time.time() * 1000) & 0xFFFFFFFF


def fake(priv, sid, seq, event=1):
    return sign_hazard(priv, station_id=sid, seq=seq, timestamp_ms=now_ts(), event_type=event,
                       lat_e7=368070000, lon_e7=101910000, heading_deg_x10=900, speed_kmh_x10=0, ttl_s=10)


def pick(min_age, max_age, mark=True):     # mark=False: the frame may be reused (tampering makes new bytes)
    t = time.time()
    with lock:
        for rt, d in reversed(captured):
            if min_age <= t - rt <= max_age and (not mark or d not in used):
                if mark:
                    used.add(d)
                return d
    return None


def tamper(d, **chg):          # change fields of a genuine frame, keep its old signature (now invalid)
    f = list(HZ.unpack(d[:HZ.size]))
    names = ["msg_type", "station_id", "seq", "timestamp_ms", "event_type", "lat_e7", "lon_e7",
             "heading_deg_x10", "speed_kmh_x10", "ttl_s"]
    for k, v in chg.items():
        f[names.index(k)] = v
    return HZ.pack(*f) + d[HZ.size:]


def make(kind, n):
    if kind == "flood" or kind == "forged_key999":
        return fake(K, 1, 1000000 + n)                         # claims to be the ego, signed with key 999
    if kind == "unknown_id999":
        return fake(K, 999, n + 1)
    if kind == "nokey":
        return fake(K, 1, 2000000 + n)[:HZ.size] + os.urandom(64)
    if kind in ("tamper_cancel", "tamper_pos"):
        d = pick(0, 30.0, mark=False)
        if d is None:
            return None
        if kind == "tamper_cancel":
            return tamper(d, event_type=3)
        return tamper(d, lat_e7=HZ.unpack(d[:HZ.size])[5] + 5000)    # ~55 m away
    if kind == "stale_replay":
        return pick(3.0, 60.0)
    if kind == "seq_replay":
        return pick(0, 1.2)
    if kind == "malformed_short":
        return os.urandom(50)
    return os.urandom(120)


threading.Thread(target=recorder, daemon=True).start()
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
s.bind((a.ip, 0))
log = open(os.path.join(a.run_dir, "atk_tx.csv"), "w", buffering=1)
log.write("tx_ms,kind,hash\n")
with open(os.path.join(a.run_dir, "atk_meta.json"), "w") as f:
    json.dump({"ip": a.ip, "flood_pps": a.flood_pps, "mix": a.mix}, f)
t0_path = os.path.join(a.run_dir, "t0.json")
while not os.path.exists(t0_path):
    time.sleep(0.01)
start = time.time()


def send(kind, data):
    if data is None:
        log.write(f"{time.time() * 1000:.3f},{kind}_skipped,none\n")
        return
    try:
        s.sendto(data, (a.bcast, 5000))
        log.write(f"{time.time() * 1000:.3f},{kind},{hashlib.sha1(data).hexdigest()[:8]}\n")
    except OSError:
        pass


if a.flood_pps > 0:
    time.sleep(max(0.0, start + a.flood_start - time.time()))
    gap, nxt, n, end = 1.0 / a.flood_pps, time.time(), 0, time.time() + a.flood_s
    while time.time() < end:
        send("flood", make("flood", n)); n += 1
        nxt += gap
        time.sleep(max(0.0, nxt - time.time()))
if a.mix:
    time.sleep(max(0.0, start + a.mix_start - time.time()))
    nxt = time.time()
    for n in range(a.per_kind):
        for kind in KINDS:
            send(kind, make(kind, n))
            nxt += 0.1
            time.sleep(max(0.0, nxt - time.time()))
time.sleep(1)
