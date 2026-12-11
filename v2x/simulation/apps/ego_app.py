#!/usr/bin/env python3
"""Ego: at t0 send signed HAZARD_WARNING (10 Hz, then 1 Hz) + eCall (retry every 2 s until ACK).
eCall route, chosen again at every attempt from the beacons heard on port 5005:
  1. an RSU heard in the last 1.2 s  -> unicast to that RSU (port 5001)
  2. else a relay car heard in the last 1.2 s (it hears an RSU) -> unicast to that car (port 5006)
  3. else nothing to send to: log 'noroute' and try again 2 s later."""
import argparse, collections, hashlib, json, math, os, select, socket, sys, threading, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cryptography.hazmat.primitives import serialization
from common.v2x_msgs import sign_hazard, make_ecall

p = argparse.ArgumentParser()
p.add_argument("--id", type=int, required=True)
p.add_argument("--ip", required=True)
p.add_argument("--bcast", default="10.0.0.255")
p.add_argument("--run-dir", required=True)
p.add_argument("--keys", required=True)
p.add_argument("--prio", type=int, default=0)
p.add_argument("--duration", type=float, default=25.0)
p.add_argument("--fast-s", type=float, default=6.0)       # 10 Hz for this long, then 1 Hz
p.add_argument("--ecall-delay", type=float, default=0.0)  # 6.5 = real timing (HAZARD 0.5 s + DECEL 5.5 s + 0.5 s)
p.add_argument("--event-class", default="CARDIAC", choices=["CARDIAC", "SEIZURE"])
p.add_argument("--hr-bpm", type=int, default=0)          # no ECU in the simulation: placeholder vital signs
p.add_argument("--resp-rpm", type=int, default=0)
p.add_argument("--dup", type=int, default=0)             # 1 = dual-path eCall: each attempt sent twice
p.add_argument("--dup-gap", type=float, default=0.02)    # seconds between the two copies
a = p.parse_args()
TOS = 0xC0 if a.prio else 0x00                            # CS6
RETRY_S = 2.0                                             # retry_ms = 2000 (protocol.yaml)
FRESH_S = 1.2
heard = {"rsu": collections.defaultdict(collections.deque), "relay": collections.defaultdict(collections.deque)}
lock = threading.Lock()


def read_state(last=None):
    try:
        with open(os.path.join(a.run_dir, "state.json")) as f:
            return json.load(f)
    except Exception:
        return last


def latlon(x, y):
    lat = 36.8065 + y / 111320.0
    return lat, 10.1815 + x / (111320.0 * math.cos(math.radians(36.8065)))


t0_path = os.path.join(a.run_dir, "t0.json")
def wait_t0():
    while not os.path.exists(t0_path):
        time.sleep(0.001)
    with open(t0_path) as f:
        return json.load(f)["t0_ms"]


def beacons():                     # runs from the start, so the routes are known BEFORE t0
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", 5005))
    while True:
        data, src = s.recvfrom(512)
        try:
            kind = json.loads(data).get("t")
        except Exception:
            continue
        if kind in heard:
            with lock:
                heard[kind][src[0]].append(time.time())


def ranked(kind, now):
    c = []
    with lock:
        for ip, q in heard[kind].items():
            while q and now - q[0] > 2.0:
                q.popleft()
            if q and now - q[-1] <= FRESH_S:
                c.append((len(q), q[-1], ip))       # most beacons in the last 2 s, then most recent
    return [ip for _, _, ip in sorted(c, reverse=True)]


def routes():
    """Destinations for one attempt: the best RSU, else the best relay car. With --dup 1 a second copy goes
    to the second best one (or again to the same one if there is only one)."""
    now = time.time()
    for kind, port in (("rsu", 5001), ("relay", 5006)):
        r = ranked(kind, now)
        if r:
            ips = [r[0]] + ([r[1] if len(r) > 1 else r[0]] if a.dup else [])
            return [((ip, port), f"{kind}:{ip}") for ip in ips]
    return []


def hazard():
    with open(f"{a.keys}/priv_{a.id}.pem", "rb") as f:
        priv = serialization.load_pem_private_key(f.read(), None)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, TOS)
    s.bind((a.ip, 0))
    log = open(os.path.join(a.run_dir, "ego_tx.csv"), "w", buffering=1)
    log.write("tx_ms,seq,hash\n")
    wait_t0()                      # key, socket and log are ready BEFORE t0
    st, seq, start = None, 1, time.time()
    nxt = start
    while time.time() - start < a.duration:
        st = read_state(st)
        lat, lon = latlon(st["x"], st["y"])
        frame = sign_hazard(priv, station_id=a.id, seq=seq,
                            timestamp_ms=int(time.time() * 1000) & 0xFFFFFFFF,
                            event_type=1, lat_e7=int(lat * 1e7), lon_e7=int(lon * 1e7),
                            heading_deg_x10=900, speed_kmh_x10=max(0, int(st["speed"] * 36)), ttl_s=10)
        s.sendto(frame, (a.bcast, 5000))
        log.write(f"{time.time() * 1000:.3f},{seq},{hashlib.sha1(frame).hexdigest()[:8]}\n")
        seq += 1
        nxt += 0.1 if time.time() - start < a.fast_s else 1.0
        time.sleep(max(0.0, nxt - time.time()))


def ecall():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, TOS)
    s.bind((a.ip, 5001))
    log = open(os.path.join(a.run_dir, "ecall.csv"), "w", buffering=1)
    log.write("event,wall_ms,attempt,via\n")
    T0 = wait_t0()
    time.sleep(a.ecall_delay)
    st = read_state()
    lat, lon = latlon(st["x"], st["y"])
    vid = f"car{a.id}"
    payload = make_ecall(vehicle_id=vid, timestamp_ms=int(T0), lat=lat, lon=lon, heading_deg=90.0,
                         speed_kmh=round(st["speed"] * 3.6, 1), driver_state="UNRESPONSIVE",
                         event_class=a.event_class, hr_bpm=a.hr_bpm, resp_rpm=a.resp_rpm,
                         mrm_phase="ECALL", occupants=1)          # same string values as the live demo
    attempt, nxt, end = 0, time.time(), time.time() + a.duration
    extra = []                                   # second copies still to send: [time, dst, via, attempt]

    def send(dst, via, att):
        try:
            s.sendto(payload, dst)
        except OSError:
            via += "(err)"
        log.write(f"tx,{time.time() * 1000:.3f},{att},{via}\n")

    while time.time() < end:
        now = time.time()
        if now >= nxt:
            attempt += 1
            dsts = routes()
            if not dsts:
                log.write(f"noroute,{now * 1000:.3f},{attempt},noroute\n")
            for k, (dst, via) in enumerate(dsts):
                if k:
                    extra.append([now + k * a.dup_gap, dst, via, attempt])   # sent later, without blocking
                else:
                    send(dst, via, attempt)
            nxt += RETRY_S
        for e in [e for e in extra if e[0] <= time.time()]:
            extra.remove(e)
            send(e[1], e[2], e[3])
        wake = min([nxt] + [e[0] for e in extra])
        r, _, _ = select.select([s], [], [], max(0.0, wake - time.time()))
        if r:
            data, src = s.recvfrom(2048)
            try:
                ok = json.loads(data).get("ack") == vid
            except Exception:
                ok = False
            if ok:
                log.write(f"ack,{time.time() * 1000:.3f},{attempt},{src[0]}\n")
                break


threading.Thread(target=beacons, daemon=True).start()
for fn in (hazard, ecall):
    threading.Thread(target=fn).start()
