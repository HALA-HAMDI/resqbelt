#!/usr/bin/env python3
"""Background traffic (infotainment-like, best effort). tx: paced UDP; rx: sink logging bytes per second."""
import argparse, os, socket, time

p = argparse.ArgumentParser()
p.add_argument("--mode", choices=["tx", "rx"], required=True)
p.add_argument("--ip", required=True)
p.add_argument("--peer", default="")
p.add_argument("--mbps", type=float, default=4.0)
p.add_argument("--size", type=int, default=1200)
p.add_argument("--start-delay", type=float, default=0.0)
p.add_argument("--duration", type=float, default=30.0)
p.add_argument("--ctl", type=int, default=0)   # 1 = obey THROTTLE/RELEASE on port 5003
p.add_argument("--name", required=True)
p.add_argument("--run-dir", required=True)
a = p.parse_args()
PORT = 6000

if a.mode == "rx":
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind((a.ip, PORT))
    log = open(os.path.join(a.run_dir, f"bg_rx_{a.name}.csv"), "w", buffering=1)
    log.write("wall_s,bytes\n")
    cur, count = None, 0
    while True:
        data, _ = s.recvfrom(4096)
        sec = int(time.time())
        if sec != cur:
            if cur is not None:
                log.write(f"{cur},{count}\n")
            cur, count = sec, 0
        count += len(data)
else:
    time.sleep(a.start_delay)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 0x00)      # best effort (AC_BE)
    s.bind((a.ip, 0))
    payload = bytes(a.size)
    gap0 = a.size * 8 / (a.mbps * 1e6)
    gap = gap0
    ctl = None
    if a.ctl:
        ctl = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        ctl.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        ctl.bind(("", 5003)); ctl.setblocking(False)
    end = time.time() + a.duration
    nxt = time.time()
    while time.time() < end:
        s.sendto(payload, (a.peer, PORT))
        if ctl is not None:
            try:
                while True:
                    m, _ = ctl.recvfrom(64)
                    gap = gap0 / (1.0, 0.5, 0.25)[int(m[6:7])] if m.startswith(b"LEVEL:") else (gap0 * 4 if m == b"THROTTLE" else gap0)    # 25 % rate while throttled
            except BlockingIOError:
                pass
        nxt += gap
        delay = nxt - time.time()
        if delay > 0:
            time.sleep(delay)
        elif delay < -0.1:
            nxt = time.time()
