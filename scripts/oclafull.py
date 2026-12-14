#!/usr/bin/env python3
"""Read a whole EV7 OCLA trace FIFO using burst reads.

The CMM performs `count` separate reads per request and returns up to 63
elements, and on a FIFO port each of those is a distinct word.  That turns a
16384-entry dump from ~17 minutes of one-word round trips into a few seconds.
"""
import socket, struct, sys, time

SM_PORT, MAGIC = 711, 0xFEEDFACE
PMUS, SRC = "10.253.0.1", "10.253.0.254"
FIFO = {0: 0x26120, 1: 0x24120}
CTL = {0: 0x26020, 1: 0x24020}
BURST = 63


def ip2i(s):
    return struct.unpack(">I", socket.inet_aton(s))[0]


def read(sock, dst, space, addr, elem, count, timeout=8):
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
    _, res = struct.unpack("<HH", data[12:16])
    if res:
        return None, "result=0x%04x" % res
    return data[16:], None


def main():
    dst, unit = sys.argv[1], int(sys.argv[2])
    total = int(sys.argv[3])
    out = sys.argv[4]

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", SM_PORT))

    d, e = read(s, dst, 4, CTL[unit], 8, 1)
    ctl0 = None if e else int.from_bytes(d[:8], "little")
    print(f"OCLA{unit}_CTL before = " + (e if e else f"0x{ctl0:016x}"))

    f = open(out, "w")
    f.write(f"# OCLA{unit} FIFO 0x{FIFO[unit]:05x}, CTL before "
            + (e if e else f"0x{ctl0:016x}") + "\n")
    got = fail = 0
    t0 = time.time()
    while got < total:
        n = min(BURST, total - got)
        d, e = read(s, dst, 4, FIFO[unit], 8, n)
        if e:
            fail += 1
            if fail <= 5:
                print(f"  at {got}: {e}")
            if fail > 40:
                print("  too many failures, stopping")
                break
            continue
        avail = len(d) // 8
        k = min(n, avail)
        for i in range(k):
            w = int.from_bytes(d[i * 8:i * 8 + 8], "little")
            f.write(f"{got + i:6d} 0x{w:016x}\n")
        got += k
        if got % 2016 < BURST:
            print(f"  {got}/{total} ({time.time()-t0:.0f}s)")
    d, e = read(s, dst, 4, CTL[unit], 8, 1)
    print(f"OCLA{unit}_CTL after  = " + (e if e else f"0x{int.from_bytes(d[:8],'little'):016x}"))
    f.write(f"# {got} words, {fail} failures\n")
    f.close()
    print(f"{got} words, {fail} failures, {time.time()-t0:.0f}s -> {out}")


if __name__ == "__main__":
    main()
