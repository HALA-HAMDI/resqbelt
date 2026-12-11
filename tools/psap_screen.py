#!/usr/bin/env python3
"""Step 7: the EMERGENCY CENTRE screen (PSAP). Receives the car's eCall over MQTT/TLS and acknowledges it.

  python tools/psap_screen.py                      (broker on this laptop)
  python tools/psap_screen.py --host 192.168.1.20  (broker on another laptop; copy keys/tls there first)
  python tools/psap_screen.py --no-window          (terminal only)

The centre logs in with its own certificate (keys/tls/psap.crt). Every eCall is acknowledged on resqbelt/ecall/ack, also the
repeated ones (the car re-sends every 2 s until it gets the ack), but each call is displayed only once.
"""
import argparse, json, pathlib, queue, ssl, sys, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from common import protocol as P
from common.keys import tls_paths

REQUIRED = ("vehicle_id", "timestamp_ms")


def describe(c):
    t = time.strftime("%H:%M:%S", time.localtime(c["timestamp_ms"] / 1000)) if c.get("timestamp_ms", 0) > 10**12 else str(c.get("timestamp_ms"))
    return "\n".join([
        f"EMERGENCY CALL  vehicle {c.get('vehicle_id')}  at {t}",
        f"position  {c.get('lat', 0):.5f}, {c.get('lon', 0):.5f}   heading {c.get('heading_deg', 0):.0f} deg   speed {c.get('speed_kmh', 0):.0f} km/h",
        f"driver    {c.get('driver_state')}   event {c.get('event_class')}   HR {c.get('hr_bpm')} bpm   breathing {c.get('resp_rpm')} /min",
        f"vehicle   {c.get('mrm_phase')} (minimal-risk stop)   occupants {c.get('occupants')}",
    ])


class PsapCore:
    """Pure logic (tested): payload -> (ack bytes or None, new call dict or None, note)."""
    def __init__(self, clock=lambda: int(time.time() * 1000)):
        self.clock, self.calls, self.keys = clock, [], set()

    def handle(self, payload: bytes):
        try:
            d = json.loads(payload)
        except Exception:
            return None, None, "not JSON: ignored"
        if not isinstance(d, dict) or any(k not in d for k in REQUIRED) or any(k not in d for k in P.ECALL_FIELDS):
            return None, None, "incomplete eCall: ignored"
        key = (d["vehicle_id"], d["timestamp_ms"])
        ack = json.dumps({"vehicle_id": d["vehicle_id"], "timestamp_ms": d["timestamp_ms"], "ack": True, "received_ms": self.clock()}).encode()
        if key in self.keys:
            return ack, None, "repeat of a call already received: acknowledged again"
        self.keys.add(key); self.calls.append(d)
        return ack, d, "new emergency call"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="localhost", help="the broker's IP (default: this laptop)")
    ap.add_argument("--port", type=int, default=8883)
    ap.add_argument("--no-window", action="store_true")
    ap.add_argument("--geometry", default="560x400-10+30",
                    help="window size and position (Tk format; default 560x400 at the top-right corner of the screen)")
    a = ap.parse_args(argv)
    import paho.mqtt.client as mqtt
    core, q = PsapCore(), queue.Queue()
    ca, crt, key = tls_paths("psap")
    for f in (ca, crt, key):
        if not pathlib.Path(f).exists():
            print(f"missing {f}: run  python tools/make_certs.py --host <broker IP>  (or copy keys/tls from the car laptop)"); return 1

    def on_connect(c, u, f, rc, p=None):
        if rc.is_failure: q.put(("status", f"broker refused the connection ({rc})")); return
        c.subscribe(P.ECALL_TOPIC, qos=1); q.put(("status", f"connected to {a.host}:{a.port} (TLS, certificate psap) - waiting for calls"))

    def on_disconnect(c, u, f, rc=None, p=None): q.put(("status", "connection to the broker lost - reconnecting"))

    def on_message(c, u, m):
        ack, call, note = core.handle(m.payload)
        if ack: c.publish(P.ECALL_ACK_TOPIC, ack, qos=1)
        q.put(("call", call) if call else ("note", note))

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="resqbelt-psap")
    c.tls_set(ca_certs=ca, certfile=crt, keyfile=key, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
    c.on_connect, c.on_disconnect, c.on_message = on_connect, on_disconnect, on_message
    c.reconnect_delay_set(1, 5)
    c.connect_async(a.host, a.port, keepalive=10); c.loop_start()
    print(f"ResQBelt emergency centre - broker {a.host}:{a.port}")

    def show(kind, x):
        stamp = time.strftime("%H:%M:%S")
        if kind == "call": print(f"\n{stamp} !!! " + describe(x).replace("\n", "\n         ") + "\n         -> acknowledged\n")
        else: print(f"{stamp} {x}")

    if a.no_window:
        try:
            while True: show(*q.get())
        except KeyboardInterrupt:
            pass
        c.loop_stop(); return 0

    import tkinter as tk
    root = tk.Tk(); root.title("ResQBelt - emergency centre (PSAP)"); root.geometry(a.geometry); root.configure(bg="#1d1f24")
    root.attributes("-topmost", True)                  # stays visible on top of the driver HMI
    head = tk.Label(root, text="EMERGENCY CENTRE", font=("Arial", 18, "bold"), fg="white", bg="#1d1f24"); head.pack(pady=(8, 2))
    status = tk.Label(root, text="connecting ...", font=("Arial", 9), fg="#bbbbbb", bg="#1d1f24", wraplength=520); status.pack()
    box = tk.Label(root, text="no emergency call", font=("Consolas", 10), fg="#dddddd", bg="#2a2d34", justify="left", padx=10, pady=10,
                   anchor="nw", wraplength=500)
    box.pack(fill="both", expand=True, padx=10, pady=8)
    box.bind("<Configure>", lambda e: box.configure(wraplength=max(200, e.width - 24)))
    hist = tk.Label(root, text="", font=("Arial", 9), fg="#bbbbbb", bg="#1d1f24", justify="left"); hist.pack(pady=(0, 8))
    flash = {"n": 0}

    def blink():
        if flash["n"] > 0:
            flash["n"] -= 1
            box.configure(bg="#b3261e" if flash["n"] % 2 else "#7a1a15")
            root.after(300, blink)

    def poll():
        while not q.empty():
            kind, x = q.get(); show(kind, x)
            if kind == "status": status.configure(text=x)
            elif kind == "call":
                box.configure(text=describe(x) + "\n\nACKNOWLEDGED - help dispatched to this position", fg="white")
                flash["n"] = 20; blink()
                hist.configure(text=f"calls received: {len(core.calls)}   last at {time.strftime('%H:%M:%S')}")
            else: status.configure(text=x)
        root.after(100, poll)
    root.after(100, poll)
    try:
        root.mainloop()
    finally:
        c.loop_stop(); c.disconnect()
    return 0


if __name__ == "__main__":
    sys.exit(main())
