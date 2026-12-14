#!/usr/bin/env python3
"""Read the EV7 OCLA trace buffers over SM 0x0E05 through the SROM mailbox.

Every read of the fixed data address returns the next entry, so we read one
address 16384 times and log CTL alongside.  The low field of CTL is not a read
pointer: it moves with time while the unit runs, not with reads, and a frozen
buffer reads back identically on a second pass.

The mailbox only answers after a pulsed reset (cli_dumpEv7), and cli_dumpEv7
resets before it stops the OCLA.  Unless the unit was frozen by a CSR write
beforehand (ocla/ocla.c stop=1), the buffer holds the reset's own SROM idle
loop, not the state before it.  See ev7-state-capture.md section 5.3.

Deliberately does not import ev7write: that module used to re-arm OCLA0 on
import, which overwrites the very trace we are here to collect.
"""
import socket, struct, sys, time

SM_PORT = 711
MAGIC = 0xFEEDFACE
PMUS = "10.253.0.1"
SRC = "10.253.0.254"

OCLA = {
    0: {"ctl": 0x26020, "misc": 0x26030, "fifo": 0x26120},
    1: {"ctl": 0x24020, "misc": 0x24030, "fifo": 0x24120},
}


def ip2i(s):
    return struct.unpack(">I", socket.inet_aton(s))[0]


def xfer(sock, dst, opcode, payload, timeout=6):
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


def read(sock, dst, space, addr, elem=8, count=1):
    p = bytearray(0x14)
    p[0] = space
    struct.pack_into("<I", p, 4, addr)
    p[0xC] = elem
    struct.pack_into("<I", p, 0x10, count)
    return xfer(sock, dst, 0x0E05, p)


def read64(sock, dst, addr):
    d, e = read(sock, dst, 4, addr)
    return (None, e) if e else (int.from_bytes(d[:8], "little"), None)


def probe_burst(sock, dst, addr):
    """Does count>1 return several elements in one reply?

    Worth knowing before reading a 16384-entry FIFO one word per UDP round
    trip.  Probe against a plain CSR, not the FIFO, so a failed experiment
    does not eat trace entries.
    """
    for n in (2, 4, 8):
        d, e = read(sock, dst, 4, addr, 8, n)
        if e:
            print(f"  burst count={n}: {e}")
            return 1
        got = len(d) // 8
        words = [int.from_bytes(d[i * 8:i * 8 + 8], "little") for i in range(min(got, n))]
        print(f"  burst count={n}: {got} words back: "
              + " ".join(f"0x{w:016x}" for w in words[:4]))
        if got < n:
            return 1
    return 8


def main():
    dst = sys.argv[1] if len(sys.argv) > 1 else "10.0.1.1"
    nwords = int(sys.argv[2]) if len(sys.argv) > 2 else 512
    out = sys.argv[3] if len(sys.argv) > 3 else "ocla.txt"
    units = [int(x) for x in sys.argv[4].split(",")] if len(sys.argv) > 4 else [0, 1]
    burst = len(sys.argv) > 5 and sys.argv[5] == "burst"

    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.bind(("0.0.0.0", SM_PORT))

    f = open(out, "w")
    for unit, r in OCLA.items():
        for name in ("ctl", "misc"):
            v, e = read64(s, dst, r[name])
            line = (f"OCLA{unit}_{name.upper()} @0x{r[name]:05x} = "
                    + (e if e else f"0x{v:016x}"))
            print(line)
            f.write(line + "\n")

    if burst:
        print("--- burst probe on OCLA%d_CTL (not the FIFO) ---" % units[0])
        probe_burst(s, dst, OCLA[units[0]]["ctl"])

    for unit in units:
        r = OCLA[unit]
        print(f"--- OCLA{unit} FIFO @0x{r['fifo']:05x}, {nwords} words ---")
        f.write(f"--- OCLA{unit} FIFO @0x{r['fifo']:05x} ---\n")
        got = fail = 0
        t0 = time.time()
        for i in range(nwords):
            v, e = read64(s, dst, r["fifo"])
            if e:
                fail += 1
                if fail <= 3:
                    print(f"  [{i}] {e}")
                if fail > 20:
                    print("  too many failures, giving up on this unit")
                    break
                continue
            got += 1
            f.write(f"{i:5d} 0x{v:016x}\n")
            if i < 4 or i % 1024 == 0:
                ctl, _ = read64(s, dst, r["ctl"])
                ctls = f"0x{ctl:016x}" if ctl is not None else "?"
                print(f"  [{i}] 0x{v:016x}   CTL {ctls}")
        print(f"  OCLA{unit}: {got} words, {fail} failures, {time.time()-t0:.1f}s")
        f.write(f"# OCLA{unit}: {got} words, {fail} failures\n")
    f.close()
    print(f"wrote {out}")


if __name__ == "__main__":
    main()
