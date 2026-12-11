#!/usr/bin/env python3
"""Car app: verify every HAZARD_WARNING (signature + freshness + anti-replay) and log it.
With --relay 1 the car is also a V2V relay:
 - hazard: each ORIGINAL frame (heard on port 5000) that is accepted is re-broadcast ONCE, bytes unchanged
   (receivers still verify the ego's signature), on port 5004. Frames heard on 5004 are never relayed again
   -> hop limit 2. Counter-based suppression: wait a random 0..max-wait ms, cancel if dup-limit other
   relayed copies of the same frame were heard meanwhile (limits the broadcast storm at high density).
 - eCall: while an RSU beacon was heard in the last 1.2 s, send a RELAY beacon (2 Hz) on port 5005;
   forward eCalls received on port 5006 to that RSU and send the ACK back to the car that asked.
rx status: ok | dup (same bytes already accepted) | bad_len | unknown_station | bad_sig | stale | old_seq
"""
import argparse, collections, glob, hashlib, json, math, os, random, select, socket, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cryptography.hazmat.primitives import serialization
from common.v2x_msgs import verify_hazard, HZ

p = argparse.ArgumentParser()
p.add_argument("--name", required=True)
p.add_argument("--run-dir", required=True)
p.add_argument("--keys", required=True)
p.add_argument("--ip", default="")
p.add_argument("--bcast", default="10.0.0.255")
p.add_argument("--relay", type=int, default=0)
p.add_argument("--prio", type=int, default=0)
p.add_argument("--max-wait-ms", type=float, default=30.0)
p.add_argument("--dup-limit", type=int, default=1)       # cancel our relay after hearing this many copies
p.add_argument("--vid", default="")                     # our SUMO vehicle id (to read our position)
p.add_argument("--cbf", type=int, default=1)             # 1 = contention-based forwarding (distance timer)
p.add_argument("--range", type=float, default=470.0)     # nominal radio range (m)
p.add_argument("--min-dist", type=float, default=100.0)  # closer than this to the source: never relay
a = p.parse_args()
TOS = 0xC0 if a.prio else 0x00
FRESH_S, BEACON_S = 1.2, 0.5

UNTRUSTED = {999}          # the attacker's self-made key: it exists in keys_sim/ but no authority signed it
pubs = {}
for f in glob.glob(f"{a.keys}/pub_*.pem"):
    sid = int(os.path.basename(f)[4:-4])
    if sid not in UNTRUSTED:
        with open(f, "rb") as fh:
            pubs[sid] = serialization.load_pem_public_key(fh.read())


def udp(port, bcast=False):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if bcast:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, TOS)
    s.bind(("", port))
    return s


def send(sock, data, dst):
    try:
        sock.sendto(data, dst)
        return True
    except OSError:
        return False


H1, H2 = udp(5000), udp(5004, bcast=True)      # originals / relayed copies (H2 also sends the relays)
socks = [H1, H2]
if a.relay:
    B, E, U = udp(5005, bcast=True), udp(5006), udp(5007)   # beacons / eCall from cars / eCall to the RSU
    socks += [B, E, U]

log = open(os.path.join(a.run_dir, f"rx_{a.name}.csv"), "w", buffering=1)
log.write("rx_ms,status,station,seq,hash,src,hop\n")
rlog = None
if a.relay:
    rlog = open(os.path.join(a.run_dir, f"relay_{a.name}.csv"), "w", buffering=1)
    rlog.write("wall_ms,event,info\n")
seen_seq, accepted = {}, set()
pending, relayed = {}, set()                     # hash -> [deadline, data, copies heard]
rsu_heard = collections.defaultdict(collections.deque)
back = {}                                        # vehicle_id -> address of the car that asked
next_beacon = time.time()


def classify(data, now_ms):
    """Same acceptance rules as verify_hazard (signature, |now - ts| <= 2000 ms, seq > last seq of that
    station), but only ONE signature check per frame and the reason of a rejection is kept."""
    if len(data) != HZ.size + 64:
        return "bad_len", -1, -1
    t = HZ.unpack(data[:HZ.size])
    sid, seq = t[1], t[2]
    pub = pubs.get(sid)
    if pub is None:
        return "unknown_station", sid, seq
    if verify_hazard(pub, data, now_ms, max_age_ms=2 ** 32) is None:      # signature only
        return "bad_sig", sid, seq
    if abs(now_ms - t[3]) > 2000:
        return "stale", sid, seq
    if seq <= seen_seq.get(sid, -1):
        return "old_seq", sid, seq
    seen_seq[sid] = seq
    return "ok", sid, seq


_pos = {"t": 0.0, "xy": None}


def my_xy():                                     # our position, written by the SUMO runner (pos.json)
    now = time.time()
    if now - _pos["t"] > 0.1:
        _pos["t"] = now
        try:
            with open(os.path.join(a.run_dir, "pos.json")) as f:
                _pos["xy"] = json.load(f).get(a.vid)
        except Exception:
            pass
    return _pos["xy"]


def relay_wait(data):
    """Contention-based forwarding (like ETSI GeoNetworking CBF): the farther we are from the source, the
    shorter we wait, so the farthest car relays first and the others cancel when they hear its copy.
    Returns None if we are too close to the source to be a useful relay."""
    if not a.cbf or not a.vid:
        return random.uniform(0, a.max_wait_ms / 1000)
    me = my_xy()
    if me is None:
        return random.uniform(0, a.max_wait_ms / 1000)
    t = HZ.unpack(data[:HZ.size])
    sy = (t[5] / 1e7 - 36.8065) * 111320.0                       # inverse of latlon() in ego_app.py
    sx = (t[6] / 1e7 - 10.1815) * 111320.0 * math.cos(math.radians(36.8065))
    d = math.hypot(me[0] - sx, me[1] - sy)
    if d < a.min_dist:
        return None
    return a.max_wait_ms / 1000 * max(0.0, 1 - d / a.range) + random.uniform(0, 0.002)


def best_rsu(now):
    c = []
    for ip, q in rsu_heard.items():
        while q and now - q[0] > 2.0:
            q.popleft()
        if q and now - q[-1] <= FRESH_S:
            c.append((len(q), q[-1], ip))
    return max(c)[2] if c else None


while True:
    now = time.time()
    timeout = 0.5
    if pending:
        timeout = min(timeout, min(v[0] for v in pending.values()) - now)
    if a.relay:
        timeout = min(timeout, next_beacon - now)
    ready, _, _ = select.select(socks, [], [], max(0.0, timeout))
    for sk in ready:
        data, src = sk.recvfrom(4096)
        now = time.time()
        if src[0] == a.ip:                        # our own broadcast looped back
            continue
        if sk is H1 or sk is H2:
            h = hashlib.sha1(data).hexdigest()[:8]
            hop = 1 if sk is H1 else 2
            if hop == 2 and h in pending:
                pending[h][2] += 1
            if h in accepted:
                status, sid, seq = "dup", -1, -1
            else:
                status, sid, seq = classify(data, int(now * 1000) & 0xFFFFFFFF)
                if status == "ok":
                    accepted.add(h)
                    if a.relay and hop == 1 and h not in relayed:
                        w = relay_wait(data)
                        if w is None:
                            relayed.add(h)               # too close to the source: never relay it
                        else:
                            pending[h] = [now + w, data, 0]
            log.write(f"{now * 1000:.3f},{status},{sid},{seq},{h},{src[0]},{hop}\n")
        elif sk is B:
            try:
                j = json.loads(data)
            except Exception:
                continue
            if j.get("t") == "rsu":
                rsu_heard[src[0]].append(now)
        elif sk is E:                             # eCall from a car that has no RSU
            try:
                vid = json.loads(data)["vehicle_id"]
            except Exception:
                continue
            rsu = best_rsu(now)
            if rsu and send(U, data, (rsu, 5001)):
                back[vid] = src
                rlog.write(f"{now * 1000:.3f},ecall_fwd,{vid}>{rsu}\n")
            else:
                rlog.write(f"{now * 1000:.3f},ecall_noroute,{vid}\n")
        elif sk is U:                             # ACK from the RSU
            try:
                vid = json.loads(data).get("ack")
            except Exception:
                continue
            if vid in back and send(E, data, back[vid]):
                rlog.write(f"{now * 1000:.3f},ecall_ack_fwd,{vid}\n")
    now = time.time()
    for h in [h for h, v in pending.items() if v[0] <= now]:
        _, data, copies = pending.pop(h)
        relayed.add(h)
        if copies < a.dup_limit:
            ok = send(H2, data, (a.bcast, 5004))
            rlog.write(f"{now * 1000:.3f},{'hz_relay' if ok else 'hz_relay_err'},{h}\n")
        else:
            rlog.write(f"{now * 1000:.3f},hz_suppressed,{h}\n")
    if a.relay and now >= next_beacon:
        next_beacon = now + BEACON_S
        rsu = best_rsu(now)
        if rsu:
            send(B, json.dumps({"t": "relay", "rsu": rsu}).encode(), (a.bcast, 5005))
