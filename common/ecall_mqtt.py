"""eCall sender (vehicle side): JSON over MQTT with TLS and mutual authentication, retried every 2 s until acknowledged.

The emergency centre (tools/psap_screen.py) answers on resqbelt/ecall/ack with {vehicle_id, timestamp_ms, ack: true}.
The retry loop runs in its own thread, so a slow or missing network never freezes the simulator.
"""
import json, ssl, threading, time
from . import protocol as P
from .keys import tls_paths


def ecall_key(d):
    return (d.get("vehicle_id"), d.get("timestamp_ms"))


class EcallClient:
    def __init__(self, host, port=8883, tls=None, retry_ms=P.ECALL_RETRY_MS, log=print, client_id="resqbelt-vehicle", clock=time.monotonic):
        self.host, self.port, self.retry_s, self.log, self.clock = host, port, retry_ms / 1000.0, log, clock
        self.tls = tls or tls_paths("vehicle")
        self.client_id = client_id
        self.pending = {}                 # key -> dict(payload, t0, tries, next)
        self.results = []                 # finished eCalls: dict(key, tries, latency_ms)
        self.connected, self.running, self.lock = False, True, threading.Lock()
        self.client = None

    # ---------------- MQTT plumbing ----------------
    def start(self):
        import paho.mqtt.client as mqtt
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.client_id)
        ca, crt, key = self.tls
        c.tls_set(ca_certs=ca, certfile=crt, keyfile=key, cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
        c.on_connect, c.on_disconnect, c.on_message = self._on_connect, self._on_disconnect, self._on_message
        c.reconnect_delay_set(1, 5)
        self.client = c
        try:
            c.connect_async(self.host, self.port, keepalive=10); c.loop_start()
        except Exception as ex:
            self.log(f"eCall: cannot start the MQTT client ({ex!r})")
        self._t = threading.Thread(target=self._retry_loop, daemon=True); self._t.start()
        return self

    def _on_connect(self, c, ud, flags, rc, props=None):
        if rc.is_failure:
            self.log(f"eCall: broker refused the connection ({rc})"); return
        self.connected = True
        c.subscribe(P.ECALL_ACK_TOPIC, qos=1)
        self.log(f"eCall: connected to {self.host}:{self.port} (TLS, client certificate)")

    def _on_disconnect(self, c, ud, flags, rc=None, props=None):
        if self.connected and not getattr(self, "_closing", False): self.log("eCall: connection to the emergency centre lost, reconnecting")
        self.connected = False

    def _on_message(self, c, ud, msg):
        try: d = json.loads(msg.payload)
        except Exception: return
        if not d.get("ack"): return
        self.handle_ack(d)

    def handle_ack(self, d):
        k = ecall_key(d)
        with self.lock:
            p = self.pending.pop(k, None)
        if p is None: return
        lat = (self.clock() - p["t0"]) * 1000
        self.results.append({"key": k, "tries": p["tries"], "latency_ms": lat})
        self.log(f"eCall: ACKNOWLEDGED by the emergency centre after {p['tries']} attempt(s), {lat:.0f} ms")

    # ---------------- sending ----------------
    def send(self, payload: bytes):
        """Queue an eCall (bytes of the JSON). It is sent now and re-sent every retry_ms until acknowledged."""
        k = ecall_key(json.loads(payload))
        with self.lock:
            self.pending[k] = {"payload": payload, "t0": self.clock(), "tries": 0, "next": 0.0}
        self.log("eCall: emergency call queued")
        return k

    def _publish(self, p):
        try:
            self.client.publish(P.ECALL_TOPIC, p["payload"], qos=1)
            p["tries"] += 1
            self.log(f"eCall: sent (attempt {p['tries']})")
        except Exception as ex:
            self.log(f"eCall: send failed ({ex!r})")

    def tick(self):
        now = self.clock()
        with self.lock: items = list(self.pending.values())
        for p in items:
            if now >= p["next"] and self.connected:
                self._publish(p); p["next"] = now + self.retry_s

    def _retry_loop(self):
        while self.running:
            self.tick(); time.sleep(0.05)

    def close(self):
        self._closing = True
        self.running = False
        try:
            if self.client: self.client.loop_stop(); self.client.disconnect()
        except Exception:
            pass
