#!/usr/bin/env python3
"""Iterate stored EV7 machine-check logout frames via the MBM VxWorks shell.

The accessible window is a small rolling buffer (observed ~40 entries, not
the full ever-logged count reported by err_log_count's max_idx) - iterating
past it wraps back to the oldest entry in the window and repeats forever.
This script detects the wrap (first TIMESTAMP value seen again) and stops.

TIMESTAMP decode (2026-09-29, confirmed against known-recent frames): the
8-byte field, read big-endian as printed (`00 00 YY MM DD hh mm ss`), is
plain binary (NOT BCD) - byte[2] = year-1980, byte[3] = month, byte[4] = day,
byte[5] = hour, byte[6] = minute, byte[7] = second. Bytes 0-1 unused/zero.
This is the EV7 PALcode's own clock, independent of (and more trustworthy
than) the MBM's own RTC, which has drifted ~61+ days behind real time.
"""
import socket, sys, time, re
import os

# The VxWorks shell answers on both MBM addresses: 10.253.0.1 (PMUS) from
# the management LAN, 10.0.0.1 from a host on the MBM's own subnet.
MBM = os.environ.get("MBM_ADDR", "10.253.0.1")
PROMPT = b"->"


def decode_timestamp(hexstr):
    """Decode an 8-byte TIMESTAMP field: 00 00 YY MM DD hh mm ss (binary, not BCD)."""
    try:
        b = int(hexstr, 16).to_bytes(8, "big")
    except (ValueError, OverflowError):
        return None
    year, month, day, hour, minute, second = 1980 + b[2], b[3], b[4], b[5], b[6], b[7]
    if not (1 <= month <= 12 and 1 <= day <= 31 and hour < 24 and minute < 60 and second < 60):
        return None
    return f"{year:04d}-{month:02d}-{day:02d} {hour:02d}:{minute:02d}:{second:02d}"


def annotate_timestamps(text):
    """Append a decoded date comment after each TIMESTAMP line in cli_plogout output."""
    def sub(m):
        decoded = decode_timestamp(m.group(1))
        suffix = f"  [{decoded}]" if decoded else ""
        return m.group(0) + suffix
    return re.sub(r"TIMESTAMP:\s+([0-9A-Fa-f]{16})", sub, text)


class Shell:
    def __init__(self):
        self.s = socket.create_connection((MBM, 322), 10)
        self.s.settimeout(8)
        self.read(3)

    def read(self, limit=8):
        t0, buf = time.time(), b""
        while time.time() - t0 < limit:
            try:
                d = self.s.recv(65536)
            except socket.timeout:
                break
            if not d:
                break
            buf += d
            if buf.rstrip().endswith(PROMPT):
                break
        return buf.decode("latin1", "replace")

    def cmd(self, c, limit=10):
        self.s.sendall((c + "\r\n").encode())
        time.sleep(0.4)
        return self.read(limit)


def get_ptr(out):
    m = re.search(r"value = \d+ = (0x[0-9a-fA-F]+)", out)
    return m.group(1) if m else None


sh = Shell()

out = sh.cmd("malloc 0x10")
sp = get_ptr(out)
out = sh.cmd("malloc 0x1020")
buf = get_ptr(out)
out = sh.cmd("malloc 4")
sz = get_ptr(out)
print(f"sp={sp} buf={buf} sz={sz}", flush=True)

sh.cmd(f"memset {sp},0,0x10")

first_ts = None
for i in range(4000):
    out = sh.cmd(f"err_find_next_logout {sp},0,{buf},{sz}", 15)
    print(f"===== err_find_next_logout call {i}\n{out}", flush=True)
    m = re.search(r"value = (\d+) =", out)
    if not m or int(m.group(1)) != 0:
        print("no more frames (nonzero/missing return)")
        break
    buf_plus = hex(int(buf, 16) + 0x24)
    out = sh.cmd(f"cli_plogout 0,{buf_plus}", 15)
    print(f"===== cli_plogout call {i}\n{annotate_timestamps(out)}", flush=True)
    ts = re.search(r"TIMESTAMP:\s+([0-9A-Fa-f]{16})", out)
    if ts:
        if first_ts is None:
            first_ts = ts.group(1)
        elif ts.group(1) == first_ts:
            print(f"wrapped back to first entry's TIMESTAMP at call {i} - window exhausted, stopping")
            break
