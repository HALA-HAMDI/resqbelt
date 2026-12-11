"""Load the demo keys written by tools/make_keys.py."""
import pathlib
from cryptography.hazmat.primitives import serialization

KEYS = pathlib.Path(__file__).resolve().parent.parent / "keys"


def secoc_key() -> bytes: return (KEYS / "secoc.key").read_bytes()
def belt_key() -> bytes: return (KEYS / "belt.key").read_bytes()
def v2x_private(): return serialization.load_pem_private_key((KEYS / "v2x_priv.pem").read_bytes(), None)
def v2x_public(): return serialization.load_pem_public_key((KEYS / "v2x_pub.pem").read_bytes())


TLS = KEYS / "tls"


def tls_paths(role: str):
    """(CA certificate, client certificate, client key) for 'vehicle' or 'psap' - written by tools/make_certs.py."""
    return str(TLS / "ca.crt"), str(TLS / f"{role}.crt"), str(TLS / f"{role}.key")
