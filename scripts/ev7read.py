#!/usr/bin/env python3
"""Read EV7 state with SM 0x0E05 addressed to an EV7 IP.

The CMM's smlan_rx routes 0x0E05 by the packet's destination field: CMM-local
addresses go to smlan_memread, but a destination matching an EV7 IP
(DAT_00030028 / 0x3002c, i.e. 10.0.1.1 / 10.0.1.2) goes to smlan_ev7_dispatch.
Payload layout is the same as the CMM read:
    +0x10 space, +0x14 address, +0x1c element size, +0x20 count

Space numbering per srom_ocladump's smlan_ev7_read calls: 3 = IPR (I_CTL @0x11),
4 = Cbox/OCLA CSRs (OCLA0_CTL @0x26020).
"""
import socket, struct, sys

SM_PORT = 711
MAGIC = 0xFEEDFACE
PMUS = "10.253.0.1"
SRC = "10.253.0.254"


def ip2i(s):
    return struct.unpack(">I", socket.inet_aton(s))[0]


def read(sock, dst, space, addr, elem, count, timeout=6):
    p = bytearray(0x14)
    p[0] = space
    struct.pack_into("<I", p, 4, addr)
    p[0xC] = elem
    struct.pack_into("<I", p, 0x10, count)
    pkt = (struct.pack(">II", ip2i(SRC), ip2i(dst)) +
           struct.pack("<IHH", MAGIC, 0x0E05, 0) + bytes(p))
    sock.settimeout(timeout)
    sock.sendto(pkt, (PMUS, SM_PORT))
    try:
        data, _ = sock.recvfrom(12000)
    except socket.timeout:
        return None, "timeout"
    op, res = struct.unpack("<HH", data[12:16])
    if res != 0:
        return None, f"result=0x{res:04x}"
    return data[16:16 + elem * count], None


def main():
    dst = sys.argv[1] if len(sys.argv) > 1 else "10.0.1.1"
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", SM_PORT))
    probes = [
        (3, 0x11,    "I_CTL (IPR)"),
        (4, 0x26020, "OCLA0_CTL (CSR)"),
        (4, 0xe000,  "CBOX_CTL (CSR)"),
        (5, 0x0,     "physical memory 0"),
        (1, 0x11,    "space 1 (CMM-style) control"),
    ]
    print(f"dst = {dst}")
    for space, addr, label in probes:
        data, err = read(s, dst, space, addr, 8, 1)
        if err:
            print(f"  space={space} addr=0x{addr:<7x} {label:26} {err}")
        else:
            v = int.from_bytes(data[:8], "little")
            print(f"  space={space} addr=0x{addr:<7x} {label:26} = 0x{v:016x}  {data[:8].hex(' ')}")


# Guard main(), so that importing read()/read64() to build a capture script does
# not also fire off the whole default probe list as a side effect.
if __name__ == "__main__":
    main()
