"""Build the firmware C code for the host and check it produces exactly the same bytes as the Python side."""
import ctypes, os, shutil, subprocess, sys, pathlib
import pytest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common.secoc import SecocSender, SecocReceiver
from common.usb_link import encode_frame, FrameDecoder

FW = ROOT / "firmware" / "common"
pytestmark = pytest.mark.skipif(shutil.which("gcc") is None or shutil.which("make") is None, reason="needs gcc + make")


@pytest.fixture(scope="module")
def lib():
    subprocess.run(["make", "-s", "build/librq.so"], cwd=FW, check=True)
    L = ctypes.CDLL(str(FW / "build" / "librq.so"))
    L.rq_secoc_protect.restype = ctypes.c_size_t
    L.rq_link_encode.restype = ctypes.c_size_t
    return L


def test_c_host_unit_tests():
    subprocess.run(["make", "-s", "test"], cwd=FW, check=True)


def test_secoc_c_matches_python(lib):
    key = os.urandom(16)
    st = ctypes.create_string_buffer(4096)      # rq_secoc_t is < 4 KB
    lib.rq_secoc_init(st, key, 100)
    py_rx, py_tx = SecocReceiver(key), SecocSender(key)
    for i, (cid, payload) in enumerate([(0x050, b"\x01\xd0\x07"), (0x080, bytes(range(7))), (0x203, b"\x03" + bytes(5))]):
        now = 5000 + i * 7
        out = ctypes.create_string_buffer(64)
        n = lib.rq_secoc_protect(st, cid, payload, len(payload), now, out)
        c_frame = out.raw[:n]
        assert py_rx.verify(cid, c_frame, now + 1) == payload             # C -> Python
        assert c_frame == py_tx.protect(cid, payload, now)                # identical bytes
        st_rx = ctypes.create_string_buffer(4096); lib.rq_secoc_init(st_rx, key, 100)
        pl = ctypes.c_size_t()
        assert lib.rq_secoc_verify(st_rx, cid, c_frame, n, now + 2, ctypes.byref(pl)) == 0 and pl.value == len(payload)


def test_link_c_matches_python(lib):
    data = b"\x00\x11\x00\x22" + bytes(30)
    w = ctypes.create_string_buffer(128)
    n = lib.rq_link_encode(1, 0x080, data, len(data), w)
    assert w.raw[:n] == encode_frame(1, 0x080, data)
    assert list(FrameDecoder().feed(w.raw[:n]))[0][2] == data
