#!/usr/bin/env python3
"""Probe echo: returns every probe to its sender (runs on car4)."""
import argparse, socket
p = argparse.ArgumentParser(); p.add_argument("--ip", required=True); a = p.parse_args()
s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind((a.ip, 5002))
while True:
    d, addr = s.recvfrom(256)
    s.sendto(d, addr)
