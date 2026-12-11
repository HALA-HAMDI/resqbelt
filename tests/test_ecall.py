import json, pathlib, shutil, socket, ssl, subprocess, sys, time
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P
from common.ecall_mqtt import EcallClient
from common.v2x_msgs import make_ecall
from tools import make_certs
from tools.psap_screen import PsapCore, describe


def sample(ts=1000):
    return make_ecall(vehicle_id="RQ-DEMO-01", timestamp_ms=ts, lat=36.8, lon=10.18, heading_deg=90.0, speed_kmh=0.0, driver_state="UNRESPONSIVE",
                      event_class="CARDIAC", hr_bpm=0, resp_rpm=16, mrm_phase="ECALL", occupants=1)


def test_psap_core_acknowledges_and_shows_once():
    c = PsapCore(clock=lambda: 42)
    ack, call, note = c.handle(sample())
    assert call and json.loads(ack) == {"vehicle_id": "RQ-DEMO-01", "timestamp_ms": 1000, "ack": True, "received_ms": 42}
    ack2, call2, note2 = c.handle(sample())                       # the car retries: acknowledged again, not displayed again
    assert ack2 and call2 is None and len(c.calls) == 1
    assert c.handle(b"not json")[0] is None and c.handle(json.dumps({"vehicle_id": "x"}).encode())[0] is None
    assert "RQ-DEMO-01" in describe(call) and "CARDIAC" in describe(call)


class FakeMqtt:
    def __init__(self): self.pub = []
    def publish(self, topic, payload, qos=0): self.pub.append((topic, payload))


def test_ecall_retries_every_2s_until_acknowledged():
    t = [0.0]; logs = []
    c = EcallClient("x", tls=("a", "b", "c"), log=logs.append, clock=lambda: t[0])
    c.client = FakeMqtt(); c.connected = True
    c.send(sample())
    sent = []
    for step in range(0, 100):                                      # 10 s, ticking every 0.1 s, no answer
        t[0] = step * 0.1; c.tick(); sent.append(len(c.client.pub))
    assert sent[-1] == 5 and c.client.pub[0][0] == P.ECALL_TOPIC    # attempts at 0, 2, 4, 6, 8 s
    t[0] = 10.3; c.handle_ack({"vehicle_id": "RQ-DEMO-01", "timestamp_ms": 1000, "ack": True})
    assert c.results and c.results[0]["tries"] == 5 and abs(c.results[0]["latency_ms"] - 10300) < 1
    n = len(c.client.pub); t[0] = 14; c.tick(); assert len(c.client.pub) == n          # acknowledged: no more attempts


def test_ecall_waits_while_disconnected():
    t = [0.0]; c = EcallClient("x", tls=("a", "b", "c"), log=lambda *_: None, clock=lambda: t[0])
    c.client = FakeMqtt(); c.send(sample()); c.tick(); assert not c.client.pub
    c.connected = True; c.tick(); assert len(c.client.pub) == 1


@pytest.fixture()
def certs(tmp_path, monkeypatch):
    monkeypatch.setattr(make_certs, "TLS", tmp_path / "tls"); monkeypatch.setattr(make_certs, "MOSQ", tmp_path / "mosq")
    make_certs.main(["--host", "192.168.9.9"])
    return tmp_path


def test_make_certs_files_and_conf(certs):
    names = {p.name for p in (certs / "tls").iterdir()}
    assert {"ca.crt", "ca.key", "server.crt", "server.key", "vehicle.crt", "vehicle.key", "psap.crt", "psap.key"} <= names
    conf = (certs / "mosq" / "mosquitto.conf").read_text()
    assert "require_certificate true" in conf and "use_identity_as_username true" in conf and "allow_anonymous false" in conf
    from cryptography import x509
    san = x509.load_pem_x509_certificate((certs / "tls" / "server.crt").read_bytes()).extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "192.168.9.9" in [str(i) for i in san.get_values_for_type(x509.IPAddress)] and "localhost" in san.get_values_for_type(x509.DNSName)


@pytest.mark.skipif(shutil.which("mosquitto") is None, reason="needs the mosquitto broker")
def test_end_to_end_with_a_real_broker(certs):
    import paho.mqtt.client as mqtt
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    conf = certs / "mosq" / "mosquitto.conf"
    conf.write_text(conf.read_text().replace("listener 8883", f"listener {port}") + "user root\n")
    broker = subprocess.Popen(["mosquitto", "-c", str(conf)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    clients = []
    try:
        time.sleep(1.0); assert broker.poll() is None, broker.stdout.read().decode()
        tls = lambda role: (str(certs / "tls" / "ca.crt"), str(certs / "tls" / f"{role}.crt"), str(certs / "tls" / f"{role}.key"))
        core = PsapCore()
        psap = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="psap"); clients.append(psap)
        psap.tls_set(*tls("psap"), cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
        psap.on_connect = lambda c, u, f, rc, p=None: c.subscribe(P.ECALL_TOPIC, qos=1)
        def on_msg(c, u, m):
            ack, call, note = core.handle(m.payload)
            if ack: c.publish(P.ECALL_ACK_TOPIC, ack, qos=1)
        psap.on_message = on_msg
        psap.connect("localhost", port); psap.loop_start()
        time.sleep(0.5)
        car = EcallClient("localhost", port, tls=tls("vehicle"), log=lambda *_: None).start(); clients.append(car)
        for _ in range(50):
            if car.connected: break
            time.sleep(0.1)
        assert car.connected, "the car did not connect with its client certificate"
        car.send(sample(7777))
        for _ in range(60):
            if car.results: break
            time.sleep(0.1)
        assert car.results and car.results[0]["tries"] == 1 and car.results[0]["latency_ms"] < 1500, car.results
        assert core.calls and core.calls[0]["timestamp_ms"] == 7777
        # mutual authentication: a client with NO certificate is refused by the broker
        rogue = EcallClient("localhost", port, tls=(str(certs / "tls" / "ca.crt"), None, None), log=lambda *_: None).start(); clients.append(rogue)
        time.sleep(1.5); assert not rogue.connected
        # least privilege (ACL): the car must not be able to READ eCalls, so a second car cannot spy on the first
        spy_got = []
        spy = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="spy"); clients.append(spy)
        spy.tls_set(*tls("vehicle"), cert_reqs=ssl.CERT_REQUIRED, tls_version=ssl.PROTOCOL_TLS_CLIENT)
        spy.on_connect = lambda c, u, f, rc, p=None: c.subscribe(P.ECALL_TOPIC, qos=1)
        spy.on_message = lambda c, u, m: spy_got.append(m.payload)
        spy.connect("localhost", port); spy.loop_start(); time.sleep(0.5)
        car.send(sample(8888)); time.sleep(1.5)
        assert not spy_got
    finally:
        for c in clients:
            try:
                (c.close() if isinstance(c, EcallClient) else (c.loop_stop(), c.disconnect()))
            except Exception: pass
        broker.terminate(); broker.wait(5)
