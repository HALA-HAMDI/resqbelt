#!/usr/bin/env python3
"""PSAP server: log each eCall and acknowledge it. Listens on all its wired interfaces (one per RSU)."""
import argparse, json, socket, time

p = argparse.ArgumentParser()
p.add_argument("--ip", default="0.0.0.0")      # kept for compatibility; we listen on every interface
p.add_argument("--run-dir", required=True)
p.add_argument("--prio", type=int, default=0)
a = p.parse_args()

s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 0xC0 if a.prio else 0)
s.bind(("0.0.0.0", 5001))
log = open(f"{a.run_dir}/psap.csv", "w", buffering=1)
log.write("rx_ms,vehicle_id,ecall_ts_ms,from\n")
while True:
    data, addr = s.recvfrom(4096)
    rx = time.time() * 1000
    try:
        j = json.loads(data)
        vid, ts = j["vehicle_id"], j["timestamp_ms"]
    except Exception:
        continue
    log.write(f"{rx:.3f},{vid},{ts},{addr[0]}\n")
    s.sendto(json.dumps({"ack": vid, "psap_rx_ms": rx}).encode(), addr)
