#!/usr/bin/env python3
"""Verify that a .sd scan dump is structurally complete and actually carries data.

The capture path silently returns partial or empty dumps: measured 2026-08-12,
repeat captures of one unchanging state came back with per-block fill anywhere
from 2% to 19% one-bits, and one pair was 0.32% (essentially nothing) while a
good capture of the same chip carries 15-28%. Two empty dumps compare equal, which
is how an empty capture masquerades as "the chip is frozen".

Exit 0 if the dump looks complete, 1 otherwise. -v prints the per-block profile.
"""
import re, sys

BLOCKS = 4
OCTETS_PER_BLOCK = 4096
MIN_TOTAL_ONES = 10.0   # good captures observed at 15-28%
MIN_BLOCK_ONES = 2.0    # any block far below this means that block came back empty


def load(path):
    blocks = {}
    for line in open(path):
        m = re.match(r"R:\s+([0-9A-Fa-f]+)\s+(.*)", line.strip())
        if not m:
            continue
        try:
            blocks[int(m.group(1), 16)] = bytes(int(x, 16) for x in m.group(2).split())
        except ValueError:
            return None, f"block {m.group(1)}: malformed hex octet"
    return blocks, None


def verify(path, verbose=False):
    blocks, err = load(path)
    if err:
        return False, err
    if not blocks:
        return False, "no R: block lines (empty or non-.sd file)"
    if len(blocks) != BLOCKS:
        return False, f"{len(blocks)} block(s), expected {BLOCKS}"

    profile, total_ones, total_bits = [], 0, 0
    for idx in sorted(blocks):
        b = blocks[idx]
        if len(b) != OCTETS_PER_BLOCK:
            return False, f"block 0x{idx:02x}: {len(b)} octets, expected {OCTETS_PER_BLOCK}"
        ones = sum(bin(x).count("1") for x in b)
        pct = 100.0 * ones / (len(b) * 8)
        profile.append(pct)
        total_ones += ones
        total_bits += len(b) * 8

    total_pct = 100.0 * total_ones / total_bits
    if verbose:
        print("  per-block ones%%: %s   total %.2f%%"
              % (" ".join("%5.1f" % p for p in profile), total_pct))

    if total_pct < MIN_TOTAL_ONES:
        return False, (f"only {total_pct:.2f}% one-bits (need >= {MIN_TOTAL_ONES}%) "
                       "- scan returned little or no data")
    weak = [i for i, p in enumerate(profile) if p < MIN_BLOCK_ONES]
    if weak:
        return False, (f"block(s) {weak} below {MIN_BLOCK_ONES}% one-bits "
                       f"(profile {['%.1f' % p for p in profile]}) - partial capture")
    return True, f"complete: {total_pct:.2f}% one-bits, profile {['%.1f' % p for p in profile]}"


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "-v"]
    verbose = "-v" in sys.argv[1:]
    rc = 0
    for path in args:
        ok, msg = verify(path, verbose)
        print(f"{path}: {'OK' if ok else 'BAD'} - {msg}")
        if not ok:
            rc = 1
    sys.exit(rc)
