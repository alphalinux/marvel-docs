#!/usr/bin/env python3
"""Run commands in the MBM's VxWorks C-shell (telnet port 322)."""
import socket, sys, time
import os

# The VxWorks shell answers on both MBM addresses: 10.253.0.1 (PMUS) from
# the management LAN, 10.0.0.1 from a host on the MBM's own subnet.
MBM = os.environ.get("MBM_ADDR", "10.253.0.1")
PROMPT = b"->"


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


if __name__ == "__main__":
    sh = Shell()
    for c in sys.argv[1:]:
        out = sh.cmd(c, 20)
        print(f"===== {c}\n{out}", flush=True)
