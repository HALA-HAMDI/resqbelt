#!/usr/bin/env python3
"""Step 7: TLS certificates + broker configuration for the eCall (MQTT over TLS, mutual authentication).

  python tools/make_certs.py --host 192.168.1.20      (the IP of the laptop that runs the broker; add several --host if needed)

Writes (never touches the other keys in keys/):
  keys/tls/ca.crt, ca.key              demo certificate authority (signs everything below)
  keys/tls/server.crt, server.key      the broker (Mosquitto); valid for localhost, 127.0.0.1 and every --host
  keys/tls/vehicle.crt, vehicle.key    the car  (CN=vehicle): may only PUBLISH resqbelt/ecall, READ resqbelt/ecall/ack
  keys/tls/psap.crt, psap.key          the emergency centre (CN=psap): READ resqbelt/ecall, PUBLISH the ack
  keys/mosquitto/mosquitto.conf, acl   the broker configuration (TLS 1.2+, client certificate required, ACL per role)

Start the broker:  mosquitto -c keys/mosquitto/mosquitto.conf -v
Already there? Then only mosquitto.conf is rewritten; --force makes everything again (copy keys/tls to the other laptop again).
"""
import argparse, datetime, ipaddress, pathlib, sys
from cryptography import x509
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

ROOT = pathlib.Path(__file__).resolve().parent.parent
TLS = ROOT / "keys" / "tls"
MOSQ = ROOT / "keys" / "mosquitto"
DAYS = 400

ACL = """# ResQBelt eCall: least privilege per certificate (user name = certificate CN)
user vehicle
topic write resqbelt/ecall
topic read resqbelt/ecall/ack

user psap
topic read resqbelt/ecall
topic write resqbelt/ecall/ack
"""


def _name(cn):
    return x509.Name([x509.NameAttribute(NameOID.ORGANIZATION_NAME, "ResQBelt demo"), x509.NameAttribute(NameOID.COMMON_NAME, cn)])


def _write_key(path, key):
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))


def _cert(subject_cn, key, ca_cert, ca_key, server=False, hosts=(), is_ca=False):
    now = datetime.datetime.now(datetime.timezone.utc)
    b = (x509.CertificateBuilder().subject_name(_name(subject_cn))
         .issuer_name(ca_cert.subject if ca_cert is not None else _name(subject_cn))
         .public_key(key.public_key()).serial_number(x509.random_serial_number())
         .not_valid_before(now - datetime.timedelta(minutes=5)).not_valid_after(now + datetime.timedelta(days=DAYS)))
    if is_ca:
        b = b.add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        b = b.add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                          key_encipherment=False, data_encipherment=False, key_agreement=False,
                                          encipher_only=False, decipher_only=False), critical=True)
    else:
        b = b.add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        b = b.add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH if server else ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
    if server:
        alt = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
        for h in hosts:
            try: alt.append(x509.IPAddress(ipaddress.ip_address(h)))
            except ValueError: alt.append(x509.DNSName(h))
        b = b.add_extension(x509.SubjectAlternativeName(alt), critical=False)
    return b.sign(ca_key if ca_key is not None else key, hashes.SHA256())


def write_conf(port=8883):
    MOSQ.mkdir(parents=True, exist_ok=True)
    (MOSQ / "acl").write_text(ACL)
    p = lambda f: (TLS / f).resolve().as_posix()
    (MOSQ / "mosquitto.conf").write_text("\n".join([
        "# ResQBelt eCall broker - written by tools/make_certs.py", "per_listener_settings false",
        f"listener {port}", f"cafile {p('ca.crt')}", f"certfile {p('server.crt')}", f"keyfile {p('server.key')}",
        "tls_version tlsv1.2", "require_certificate true", "use_identity_as_username true", "allow_anonymous false",
        f"acl_file {(MOSQ / 'acl').resolve().as_posix()}", ""]))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", action="append", default=[], help="IP address (or name) of the laptop that runs the broker")
    ap.add_argument("--port", type=int, default=8883)
    ap.add_argument("--force", action="store_true", help="make new certificates even if they exist")
    a = ap.parse_args(argv)
    TLS.mkdir(parents=True, exist_ok=True)
    if (TLS / "ca.crt").exists() and not a.force:
        write_conf(a.port)
        print("keys/tls already exists: kept it, rewrote keys/mosquitto/mosquitto.conf (use --force to make new certificates)")
        return 0
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca = _cert("ResQBelt demo CA", ca_key, None, None, is_ca=True)
    _write_key(TLS / "ca.key", ca_key); (TLS / "ca.crt").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    for role, server in (("server", True), ("vehicle", False), ("psap", False)):
        k = ec.generate_private_key(ec.SECP256R1())
        c = _cert(role, k, ca, ca_key, server=server, hosts=a.host)
        _write_key(TLS / f"{role}.key", k); (TLS / f"{role}.crt").write_bytes(c.public_bytes(serialization.Encoding.PEM))
    write_conf(a.port)
    print("wrote keys/tls (ca, server, vehicle, psap) and keys/mosquitto/mosquitto.conf")
    print("broker valid for: localhost, 127.0.0.1" + "".join(", " + h for h in a.host))
    return 0


if __name__ == "__main__":
    sys.exit(main())
