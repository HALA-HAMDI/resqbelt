"""Belt link logic: decrypt, reject forged/modified/replayed packets, count lost packets, keep boot epochs apart."""
import sys, pathlib
ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from common import protocol as P
from common.belt_crypto import BeltSample, seal
from common.belt_link import BeltStats, PACKET_LEN

KEY = bytes(range(16))


def pkt(seq, flags=0, key=KEY):
    return seal(key, BeltSample(P.NodeId.BELT, seq, 1000 + seq, list(range(25)), [[1, 2, 8192, 0, 0, 0]] * 10, flags))


def test_packet_length_matches_firmware():
    assert len(pkt(1)) == PACKET_LEN == 197              # firmware: HDR 10 + BODY 171 + tag 16


def test_stats_decrypt_lost_and_rejected():
    st = BeltStats(KEY)
    base = 3 << 20
    assert st.feed(pkt(base + 0), now=1.0).seq == base
    assert st.feed(pkt(base + 1), now=1.1) is not None
    assert st.feed(pkt(base + 4), now=1.2) is not None   # 2 lost
    assert st.lost == 2
    assert st.feed(pkt(base + 4), now=1.3) is None       # replay
    bad = bytearray(pkt(base + 5)); bad[20] ^= 1
    assert st.feed(bytes(bad), now=1.4) is None          # tampered
    assert st.feed(pkt(base + 6, key=bytes(16)), now=1.5) is None   # wrong key (fake belt)
    assert st.feed(pkt(base + 7)[:150], now=1.6) is None # truncated (MTU too small)
    assert st.rejected == 4 and st.received == 3
    assert st.feed(pkt(base + 8, flags=P.BleFlag.LEADS_OFF), now=1.7) and st.leads_off == 1


def test_new_boot_epoch_is_not_counted_as_loss():
    st = BeltStats(KEY)
    st.feed(pkt((3 << 20) + 500), now=1.0)
    st.feed(pkt((4 << 20) + 0), now=1.1)                 # belt rebooted: new epoch, seq jumps up
    assert st.lost == 0 and st.received == 2


def test_link_lost_after_500_ms():
    st = BeltStats(KEY)
    st.feed(pkt(1 << 20), now=10.0)
    assert not st.link_lost(now=10.3) and st.link_lost(now=10.6)
