import socket, time
def snd(dst, bcast):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if bcast:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.setsockopt(socket.IPPROTO_IP, socket.IP_TOS, 0xc0)
    s.bind(("10.0.0.1", 0))
    for _ in range(3):
        s.sendto(b"x" * 50, (dst, 5000))
        time.sleep(0.3)
snd("10.0.0.255", True)
time.sleep(1)
snd("10.0.0.2", False)
