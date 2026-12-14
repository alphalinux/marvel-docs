#!/usr/bin/env python3
"""Read CMM address space via SM opcode 0x0E05 (smlan_memread @ 0x03fa8e39).

Payload layout (offsets are from packet start; header is 16 B):
  +0x10  space   u8   1 = memory (memcpy), 2 = I/O port (in)
  +0x14  address u32
  +0x1c  elem    u8   bytes per element
  +0x20  count   u32  elem * count must be <= 0x400
"""
import socket, struct, sys, time

SM_PORT = 711
MAGIC = 0xFEEDFACE
PMUS = "10.253.0.1"
CMM = "10.0.1.0"
SRC = "10.253.0.254"
CHUNK = 0x400


def ip2i(s):
    return struct.unpack(">I", socket.inet_aton(s))[0]


def payload(addr, nbytes, space=1, elem=1):
    p = bytearray(0x14)
    p[0] = space
    struct.pack_into("<I", p, 4, addr)
    p[0xC] = elem
    struct.pack_into("<I", p, 0x10, nbytes // elem)
    return bytes(p)


class Sm:
    def __init__(self):
        self.s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.s.bind(("0.0.0.0", SM_PORT))
        self.s.settimeout(3)
        self.src, self.dst = ip2i(SRC), ip2i(CMM)

    def read(self, addr, nbytes, retries=4):
        pkt = (struct.pack(">II", self.src, self.dst) +
               struct.pack("<IHH", MAGIC, 0x0E05, 0) + payload(addr, nbytes))
        for _ in range(retries):
            self.s.sendto(pkt, (PMUS, SM_PORT))
            try:
                data, _ = self.s.recvfrom(12000)
            except socket.timeout:
                continue
            op, res = struct.unpack("<HH", data[12:16])
            if op != 0x8E05:
                continue
            if res != 0:
                raise RuntimeError(f"addr 0x{addr:x}: result=0x{res:04x}")
            return data[16:16 + nbytes]
        raise RuntimeError(f"addr 0x{addr:x}: timeout")


def main():
    base = int(sys.argv[1], 0)
    total = int(sys.argv[2], 0)
    out = sys.argv[3] if len(sys.argv) > 3 else None
    sm = Sm()
    buf = bytearray()
    t0 = time.time()
    while len(buf) < total:
        n = min(CHUNK, total - len(buf))
        got = sm.read(base + len(buf), n)
        if len(got) < n:
            raise RuntimeError(f"short read at 0x{base + len(buf):x}: {len(got)}/{n}")
        buf += got
        if out and len(buf) % (64 * 1024) == 0:
            el = time.time() - t0
            print(f"\r{len(buf)}/{total} B  {len(buf)/el/1024:.1f} KiB/s", end="", flush=True)
    if out:
        open(out, "wb").write(buf)
        print(f"\nwrote {len(buf)} B to {out}")
    else:
        for i in range(0, len(buf), 16):
            chunk = buf[i:i + 16]
            asc = "".join(chr(c) if 0x20 <= c < 0x7F else "." for c in chunk)
            print(f"{base+i:08x}  {chunk.hex(' '):<47}  {asc}")


# Guarded so that importing Sm/read() does not run the CLI as a side effect.
# Third script in this tree to have had this bug; ev7read.py and ev7write.py
# were the others, and in ev7write.py it silently re-armed the OCLA and
# destroyed captures.
if __name__ == "__main__":
    main()
