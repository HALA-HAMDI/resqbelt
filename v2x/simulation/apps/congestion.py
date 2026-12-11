#!/usr/bin/env python3
"""RSU congestion monitor: probe RTT moving average -> rate control of background senders (only if --adapt 1).
   --mode binary : THROTTLE (25 %) / RELEASE (100 %)
   --mode gradual: levels 0/1/2 = 100/50/25 %; fast decrease, slow stepwise increase with back-off
"""
import argparse, collections, select, socket, struct, time
p = argparse.ArgumentParser()
p.add_argument("--ip", required=True)
p.add_argument("--target", required=True)
p.add_argument("--bcast", default="10.0.0.255")
p.add_argument("--run-dir", required=True)
p.add_argument("--adapt", type=int, default=0)
p.add_argument("--thr-ms", type=float, default=15.0)
p.add_argument("--win", type=int, default=10)
p.add_argument("--mode", choices=["binary", "gradual"], default="binary")
p.add_argument("--hold-s", type=float, default=3.0)
a = p.parse_args()

s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
s.bind((a.ip, 5002))
log = open(f"{a.run_dir}/ctl_rsu.csv", "w", buffering=1)
log.write("wall_ms,avg_ms,state,level\n")
F = struct.Struct("<Id")
samples, pending = collections.deque(maxlen=a.win), {}
seq, state, calm, last_ctl, release_left = 0, 0, 0, 0.0, 0
lvl, calm_s, hold, last_relax = 0, 0.0, a.hold_s, -100.0
nxt = time.time()
while True:
    r, _, _ = select.select([s], [], [], max(0.0, nxt - time.time()))
    if r:
        d, _ = s.recvfrom(256)
        if len(d) == F.size:
            q, t = F.unpack(d)
            if q in pending:
                del pending[q]
                samples.append((time.time() - t) * 1000)
    now = time.time()
    if now < nxt:
        continue
    nxt += 0.1
    seq += 1
    s.sendto(F.pack(seq, now), (a.target, 5002)); pending[seq] = now
    for k in [k for k, t in pending.items() if now - t > 0.3]:
        del pending[k]; samples.append(300.0)
    avg = sum(samples) / len(samples) if samples else 0.0

    if a.mode == "binary":
        if not state and avg > a.thr_ms:
            state, calm = 1, 0
        elif state:
            calm = calm + 1 if avg < a.thr_ms / 2 else 0
            if calm >= 20:
                state, release_left = 0, 3
        if a.adapt:
            if state and now - last_ctl >= 0.5:
                s.sendto(b"THROTTLE", (a.bcast, 5003)); last_ctl = now
            if release_left > 0:
                s.sendto(b"RELEASE", (a.bcast, 5003)); release_left -= 1
        level = 2 if state else 0
    else:
        if avg > a.thr_ms:
            if lvl < 2:
                if now - last_relax < 5.0:
                    hold = min(hold * 2, 24.0)      # the last step up failed: wait longer next time
                lvl = 2
            calm_s = 0.0
        elif avg < a.thr_ms / 2:
            calm_s += 0.1
            if lvl > 0 and calm_s >= hold:
                lvl -= 1; calm_s = 0.0; last_relax = now
        else:
            calm_s = 0.0
        state = 1 if lvl > 0 else 0
        if a.adapt and now - last_ctl >= 0.5:
            s.sendto(f"LEVEL:{lvl}".encode(), (a.bcast, 5003)); last_ctl = now
        level = lvl
    log.write(f"{now * 1000:.1f},{avg:.2f},{state},{level}\n")
