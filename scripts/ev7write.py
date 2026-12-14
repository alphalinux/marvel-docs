#!/usr/bin/env python3
"""Arm the EV7 OCLA from the host: read OCLA0_CTL, set the enable bit, write it back.

Read  = SM 0x0E05, write = SM 0x0E06, both addressed to an EV7 IP so the CMM routes
them to smlan_ev7_dispatch.  Write payload mirrors smlan_ev7_write's request:
    +0x10 space, +0x14 addr lo, +0x18 addr hi, +0x1c element size, +0x20 data
Space 4 = Cbox/OCLA CSRs.  OCLA0_CTL @0x26020, enable = bit 63.
"""
import socket, struct, sys, time

SM_PORT = 711
MAGIC = 0xFEEDFACE
PMUS = "10.253.0.1"
SRC = "10.253.0.254"
ENABLE = 1 << 63


def ip2i(s):
    return struct.unpack(">I", socket.inet_aton(s))[0]


def xfer(sock, dst, opcode, payload, timeout=5):
    pkt = (struct.pack(">II", ip2i(SRC), ip2i(dst)) +
           struct.pack("<IHH", MAGIC, opcode, 0) + bytes(payload))
    sock.settimeout(timeout)
    sock.sendto(pkt, (PMUS, SM_PORT))
    try:
        data, _ = sock.recvfrom(12000)
    except socket.timeout:
        return None, "timeout"
    _, res = struct.unpack("<HH", data[12:16])
    if res:
        return None, "result=0x%04x" % res
    return data[16:], None


def read64(sock, dst, space, addr):
    p = bytearray(0x14)
    p[0] = space
    struct.pack_into("<I", p, 4, addr)
    p[0xC] = 8
    struct.pack_into("<I", p, 0x10, 1)
    d, e = xfer(sock, dst, 0x0E05, p)
    return (None, e) if e else (int.from_bytes(d[:8], "little"), None)


def write64(sock, dst, space, addr, val):
    # smlan_ev7_write body (0x2c total): +0x10 space, +0x14 addr lo, +0x18 addr hi,
    # +0x1c elem size, +0x20 count, +0x24 data.  Payload offsets are 0x10 lower.
    p = bytearray(0x1C)
    p[0] = space
    struct.pack_into("<I", p, 4, addr)
    p[0xC] = 8
    struct.pack_into("<I", p, 0x10, 1)
    struct.pack_into("<Q", p, 0x14, val)
    return xfer(sock, dst, 0x0E06, p)


def main():
    dst = sys.argv[1] if len(sys.argv) > 1 else "10.0.1.1"
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", SM_PORT))

    v, e = read64(s, dst, 4, 0x26020)
    if e:
        print(f"read OCLA0_CTL failed: {e}")
        return
    print(f"OCLA0_CTL before = 0x{v:016x}  (enable bit {'SET' if v & ENABLE else 'clear'})")

    _, e = write64(s, dst, 4, 0x26020, v | ENABLE)
    print(f"write OCLA0_CTL |= enable: {'OK' if not e else e}")

    time.sleep(1)
    v2, e = read64(s, dst, 4, 0x26020)
    if e:
        print(f"read back failed: {e}")
        return
    print(f"OCLA0_CTL after  = 0x{v2:016x}  (enable bit {'SET' if v2 & ENABLE else 'clear'})")
    print("ARMED" if v2 & ENABLE else "not armed")


main()
