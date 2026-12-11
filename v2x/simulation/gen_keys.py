"""Simulation ECDSA P-256 keys -> keys_sim/ (never touches the real keys/ folder). Id 999 = attacker."""
import os, sys
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

OUT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "keys_sim")
N = int(sys.argv[1]) if len(sys.argv) > 1 else 300
os.makedirs(OUT, exist_ok=True)
for sid in list(range(1, N + 1)) + [999]:
    priv = ec.generate_private_key(ec.SECP256R1())
    with open(f"{OUT}/priv_{sid}.pem", "wb") as f:
        f.write(priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    with open(f"{OUT}/pub_{sid}.pem", "wb") as f:
        f.write(priv.public_key().public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
print("keys written to", OUT)
