#!/usr/bin/env python3
"""
Extract the routine names the SRM console carries in its own image.

The console keeps a table of 8-byte records:
  Offset 0-3: value: a procedure descriptor pointer for routines (the
              entry point is the quadword at descriptor + 8, OpenVMS
              calling standard), or the variable's address for data
  Offset 4-7: name pointer (a NUL-terminated string)

An earlier version of this script paired each name with the value of the
following record (name first), so every name was attached to its
neighbor's address. Checked against code: under (value, name) pairing
strlen counts bytes and memset replicates a byte; under the old pairing
"strlen" was strcpy and "memset" was bcopy.

All pointers are physical addresses. The inflated image starts at phys
0x30000 (the VMS PALcode's base), so file offset = phys - 0x30000.

The table is found by locating the string "start_secondary", finding the
one 32-bit word that points at it, and walking out in both directions
while the name pointers stay valid.

Found by Alphabox (https://github.com/artur/alphabox, docs/platforms/marvel.md,
M4) in SRM V7.3-1 at
0x3bf728; in V7.3-11 it is at file offset 0x38cd84 (4128 records).

Usage: extract_srm_symbols.py <inflated-srm.bin> > symbols.tsv
Output: name<TAB>entry<TAB>value, sorted by value. For routines, value is
the procedure descriptor and entry the code address. For data symbols
(value is not a valid procedure descriptor) entry is 0 and value is the
variable's address.
"""

import struct
import sys

LOAD_BASE = 0x30000
ANCHOR = b"start_secondary\0"


def main():
    if len(sys.argv) != 2:
        sys.exit(f"usage: {sys.argv[0]} <inflated-srm.bin>")
    data = open(sys.argv[1], 'rb').read()

    def u32(off):
        return struct.unpack_from('<I', data, off)[0]

    def u64(off):
        return struct.unpack_from('<Q', data, off)[0]

    def name_at(phys):
        off = phys - LOAD_BASE
        if not 0 <= off < len(data):
            return None
        end = data.find(b'\0', off, off + 80)
        s = data[off:end]
        if end <= off or not all(32 < c < 127 for c in s):
            return None
        return s.decode()

    anchor = data.find(ANCHOR)
    if anchor < 0:
        sys.exit("anchor string not found")
    ref = data.find(struct.pack('<I', anchor + LOAD_BASE))
    if ref < 0:
        sys.exit("no pointer to the anchor string")

    # The anchor's pointer is the name field, at offset 4 of its record.
    ref -= 4
    start = ref
    while name_at(u32(start - 8 + 4)):
        start -= 8
    end = ref
    while name_at(u32(end + 4)):
        end += 8

    code_lo, code_hi = LOAD_BASE + 0x20000, LOAD_BASE + len(data)

    def entry_of(value):
        """Code address if value is a procedure descriptor, else 0."""
        off = value - LOAD_BASE
        if value & 7 or not 0 <= off < len(data) - 16:
            return 0
        kind = u64(off) & 0xf
        entry = u64(off + 8)
        # PDSC$K_KIND_NULL / FP_STACK / FP_REGISTER
        if kind not in (8, 9, 10) or not code_lo <= entry < code_hi or entry & 3:
            return 0
        return entry

    syms = []
    for rec in range(start, end, 8):
        value = u32(rec)
        name = name_at(u32(rec + 4))
        syms.append((value, entry_of(value), name))

    print(f"# SRM console symbol table: {sys.argv[1]}")
    print(f"# file offset {start:#x}-{end:#x}, {len(syms)} records")
    print("# addresses are physical (file offset + 0x30000)")
    print("# name\tentry\tvalue (descriptor for routines, address for data)")
    for value, entry, name in sorted(syms):
        print(f"{name}\t{entry:#010x}\t{value:#010x}")


if __name__ == '__main__':
    main()
