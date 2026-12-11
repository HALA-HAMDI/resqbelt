#!/usr/bin/env python3
"""RSU bridge: eCall radio -> wire -> PSAP, ACK back to the sender (the ego or a relay car).
Also broadcasts a small 'RSU alive' beacon every 0.5 s on port 5005 (cars use it to pick a route)."""
import argparse, json, select, socket, time

p = argparse.ArgumentParser()
p.add_argument("--name", default="rsu1")
p.add_argument("--radio-ip", required=True)
p.add_argument("--wired-ip", required=True)
p.add_argument("--psap-ip", required=True)
p.add_argument("--bcast", default="10.0.0.255")
p.add_argument("--run-dir", required=True)
p.add_argument("--prio", type=int, default=0)
a = p.parse_args()
TOS = 0xC0 if a.prio else 0

R = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
R.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, TOS)
R.bind((a.radio_ip, 5001))
W = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
W.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, TOS)
W.bind((a.wired_ip, 5001))
B = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
B.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
B.bind((a.radio_ip, 0))
beacon = json.dumps({"t": "rsu", "name": a.name}).encode()
log = open(f"{a.run_dir}/{a.name}.csv", "w", buffering=1)
log.write("wall_ms,dir,vehicle_id\n")
clients = {}
nxt = time.time()
while True:
    ready, _, _ = select.select([R, W], [], [], max(0.0, nxt - time.time()))
    if time.time() >= nxt:
        nxt += 0.5
        try:
            B.sendto(beacon, (a.bcast, 5005))
        except OSError:                 # radio switched off (RSU failure test)
            pass
    for sk in ready:
        data, addr = sk.recvfrom(4096)
        now = time.time() * 1000
        try:
            j = json.loads(data)
        except Exception:
            continue
        try:
            if sk is R:
                vid = j.get("vehicle_id")
                clients[vid] = ([addr] + [x for x in clients.get(vid, []) if x != addr])[:2]   # last 2 senders
                W.sendto(data, (a.psap_ip, 5001))
                log.write(f"{now:.3f},up,{vid}\n")
            else:
                vid = j.get("ack")
                for dst in clients.get(vid, []):                  # ACK to every recent sender (dual path)
                    R.sendto(data, dst)
                    log.write(f"{now:.3f},down,{vid}\n")
        except OSError:
            log.write(f"{now:.3f},send_error,{j.get('vehicle_id', j.get('ack'))}\n")
