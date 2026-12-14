#!/usr/bin/env python3
"""Say whether the EV7 an OCLA capture came from was generating bus traffic.

The trace format is undecoded (no field carries a PC or a physical address),
so this cannot say *where* a CPU is executing.  It can say *whether* it is,
which is the question a silent hang on this machine actually turns on: is the
wedged CPU spinning with interrupts disabled, or parked in wtint waiting for a
wakeup that never arrived?

The measure is how repetitive the captured window is.  A CPU streaming through
memory emits the same handful of event types over and over, so the 16384-word
window collapses to a few hundred distinct values.  An idle CPU leaves the
window full of sporadic unrelated activity, which stays varied.  Measured on
megalith, three captures each way:

    CPU0 idle              14295, 14558, 14322 distinct / 16384
    CPU0 streaming 64 MB     434,   569,   554 distinct / 16384

This only works with a low-footprint freeze (/proc/ocla_stop).  Freezing with
"insmod ocla.ko stop=1" puts module loading into the window and destroys the
signal: captures then cluster by when they were taken rather than by CPU state.
"""
import collections, gzip, re, sys

IDLE_MIN = 5000          # midpoint is ~7400; the two clusters are 25x apart
BUSY_MAX = 2000
DEGENERATE = 8           # below this the buffer is erased, not a trace


def load(path):
    op = gzip.open if path.endswith(".gz") else open
    words = []
    with op(path, "rt") as f:
        for line in f:
            m = re.match(r"\s*(\d+)\s+0x([0-9a-f]{16})", line)
            if m:
                words.append(int(m.group(2), 16))
    return words


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    for path in sys.argv[1:]:
        w = load(path)
        if not w:
            print(f"{path}: no trace words found")
            continue
        n = len(set(w))
        # An erased buffer reads back as all ones with a word or two of debris.
        # Seen for real after a hang: EV7 0's buffer came back 16383x
        # 0xffffffffffffffff once its ENABLE bit had been cleared by the reset
        # that accompanied the failure.  Without this check that scores as 2
        # distinct words and gets reported as "executing", which is the exact
        # opposite of the truth.
        if n < DEGENERATE:
            common = collections.Counter(w).most_common(1)[0]
            print(f"{path}: {len(w)} words, {n} distinct -> EMPTY/ERASED buffer "
                  f"(0x{common[0]:016x} x{common[1]}); no capture, do not interpret")
            continue
        if n >= IDLE_MIN:
            verdict = "NOT generating bus traffic (idle / halted / wtint)"
        elif n <= BUSY_MAX:
            verdict = "generating bus traffic (executing, e.g. spinning)"
        else:
            verdict = "INDETERMINATE, between the reference clusters"
        print(f"{path}: {len(w)} words, {n} distinct -> {verdict}")


if __name__ == "__main__":
    main()
